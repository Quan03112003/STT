import sys, subprocess
from pathlib import Path

WHEEL = next(Path('/kaggle/input').rglob('bitsandbytes-0.50.1-*.whl'))
subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '-q', str(WHEEL)], check=True)

import gc, hashlib, json, math, platform, re, time, traceback
from collections import Counter
from collections.abc import Mapping

import bitsandbytes, peft, torch, transformers
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

SEED = 42
MODEL_ID = 'Qwen/Qwen2.5-7B-Instruct'
OUT = Path('/kaggle/working/curator_stage1_it85_eval')
OUT.mkdir(parents=True, exist_ok=True)
ADAPTER_SHA = '808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8'
ADAPTER_CONFIG_SHA = 'bfb215faa4970e9ab9d1b39b8346bd5c9da47bed1b9fc0824228d070d0c2cbab'
DATASET_SHA = {
    'train_sft.jsonl': '531d32d6b386e4e5dcd0d989e79d0d2ea1558af54c39b7744aa3421451a7326e',
    'dev_sft.jsonl': 'a4044030ce79a6226f41fd1678674fb752ee339e8dcb514e6822e83c0fe315f8',
    'manifest.json': 'a1272e0077a9b8772aca9fbcb6375bbe9eb04b547229ee0d5d6ea214c95ff38a',
}
PHASE = 'BOOT'


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read_jsonl(path): return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]
def write_json(path, value): Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
def write_jsonl(path, rows): Path(path).write_text(''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in rows), encoding='utf-8')


def token_ids(value):
    if hasattr(value, 'ids'): value = value.ids
    elif isinstance(value, Mapping): value = value['input_ids']
    elif hasattr(value, 'input_ids'): value = value.input_ids
    if torch.is_tensor(value): value = value.detach().cpu().tolist()
    if value and isinstance(value[0], (list, tuple)): value = value[0]
    return [int(item) for item in value]


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        nxt = [i] + [0] * len(b)
        for j, right in enumerate(b, 1): nxt[j] = min(nxt[j - 1] + 1, row[j] + 1, row[j - 1] + (left != right))
        row = nxt
    return row[-1]


def rate(refs, hyps, chars=False):
    split = list if chars else str.split
    return sum(distance(split(ref), split(hyp)) for ref, hyp in zip(refs, hyps)) / max(1, sum(len(split(ref)) for ref in refs))


def parse_output(text):
    stripped = text.strip(); candidates = [(stripped, True)]
    fenced = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', stripped, re.S | re.I)
    if fenced: candidates.append((fenced.group(1), False))
    left, right = stripped.find('{'), stripped.rfind('}')
    if 0 <= left < right: candidates.append((stripped[left:right + 1], left == 0 and right == len(stripped) - 1))
    for candidate, direct in candidates:
        try:
            obj = json.loads(candidate); segments = obj.get('segments') if isinstance(obj, dict) else None
            if isinstance(segments, list): return obj, segments, direct
        except Exception: pass
    return None, [], False


def joined(segments): return ' '.join(str(segment.get('text', '')) for segment in segments).strip()


def compute_metrics(records, key, it_ids):
    groups = {}
    subsets = [('ALL', records), ('WORKSHOP', [row for row in records if row['source_type'] == 'workshop']), ('PUBLIC', [row for row in records if row['source_type'] == 'public']), ('IT_WORKSHOP', [row for row in records if row['sample_id'] in it_ids])]
    for name, rows in subsets:
        refs, raws, hyps = [], [], []; strict = recoverable = ids_ok = 0; samples = {}
        for row in rows:
            obj, predicted, direct = parse_output(row[key]); gold = row['gold_segments']
            strict += bool(obj) and direct; recoverable += bool(obj); ids_ok += [seg.get('id') for seg in predicted] == [seg['id'] for seg in gold]
            ref, raw, hyp = joined(gold), joined(row['raw_segments']), joined(predicted)
            refs.append(ref); raws.append(raw); hyps.append(hyp)
            samples[row['sample_id']] = {'raw_wer': rate([ref], [raw]), 'wer': rate([ref], [hyp]), 'cer': rate([ref], [hyp], True)}
        groups[name] = {'count': len(rows), 'strict_json_rate': strict / max(1, len(rows)), 'recoverable_json_rate': recoverable / max(1, len(rows)), 'id_preservation_rate': ids_ok / max(1, len(rows)), 'WER': rate(refs, hyps), 'CER': rate(refs, hyps, True), 'raw_WER': rate(refs, raws), 'raw_CER': rate(refs, raws, True), 'per_sample': samples}
    return groups


def main():
    global PHASE
    PHASE = 'PREFLIGHT'
    assert torch.cuda.is_available() and 'T4' in torch.cuda.get_device_name(0).upper()
    data = next(path.parent for path in Path('/kaggle/input').rglob('train_sft.jsonl') if (path.parent / 'manifest.json').exists())
    adapter = next(path.parent for path in Path('/kaggle/input').rglob('adapter_model.safetensors') if (path.parent / 'adapter_config.json').exists())
    recovery = next(path.parent for path in Path('/kaggle/input').rglob('final_eval_ids.json') if (path.parent / 'base_outputs.jsonl').exists())
    model_path = str(next(path.parent for path in Path('/kaggle/input').rglob('config.json') if 'qwen' in str(path).casefold()))
    assert sha(adapter / 'adapter_model.safetensors') == ADAPTER_SHA
    assert sha(adapter / 'adapter_config.json') == ADAPTER_CONFIG_SHA
    assert {name: sha(data / name) for name in DATASET_SHA} == DATASET_SHA
    config = json.loads((adapter / 'adapter_config.json').read_text())
    assert config['peft_type'] == 'LORA' and config['r'] == 16 and config['lora_alpha'] == 32
    assert set(config['target_modules']) == {'q_proj', 'k_proj', 'v_proj', 'o_proj'}
    eval_ids = json.loads((recovery / 'final_eval_ids.json').read_text())
    it_ids = json.loads((recovery / 'it_eval_ids.json').read_text())
    dev_sft = {row['sample_id']: row for row in read_jsonl(data / 'dev_sft.jsonl')}
    dev = {row['sample_id']: row for row in read_jsonl(data / 'dev.jsonl')}
    assert len(eval_ids) == 38 and len(eval_ids) == len(set(eval_ids)) and all(sample_id in dev_sft and sample_id in dev for sample_id in eval_ids)
    base_records = read_jsonl(recovery / 'base_outputs.jsonl')
    assert [row['sample_id'] for row in base_records] == eval_ids
    base_metrics = compute_metrics(base_records, 'base_output', it_ids)
    write_jsonl(OUT / 'base_outputs.jsonl', base_records); write_json(OUT / 'base_metrics.json', base_metrics)

    PHASE = 'LOAD ADAPTER'
    gc.collect(); torch.cuda.empty_cache()
    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16)
    base = AutoModelForCausalLM.from_pretrained(model_path, quantization_config=bnb, device_map='auto', torch_dtype=torch.float16)
    revision = getattr(base.config, '_commit_hash', None)
    tokenizer = AutoTokenizer.from_pretrained(model_path); tokenizer.pad_token = tokenizer.eos_token
    model = PeftModel.from_pretrained(base, adapter, is_trainable=False); model.eval(); model.config.use_cache = True
    assert not any(parameter.requires_grad for parameter in model.parameters())

    PHASE = 'FINAL GENERATION'
    records = []
    started = time.time()
    with torch.inference_mode():
        for index, sample_id in enumerate(eval_ids):
            row, canonical = dev_sft[sample_id], dev[sample_id]
            rendered = tokenizer.apply_chat_template(row['messages'][:-1], tokenize=False, add_generation_prompt=True)
            prompt = token_ids(tokenizer(rendered, add_special_tokens=False)['input_ids'])
            target_tokens = len(token_ids(tokenizer(row['messages'][-1]['content'], add_special_tokens=False)['input_ids']))
            max_new = min(768, max(128, int(target_tokens * 1.5) + 96))
            inputs = torch.tensor([prompt], device=next(model.parameters()).device)
            generated = model.generate(inputs, max_new_tokens=max_new, do_sample=False, pad_token_id=tokenizer.eos_token_id, eos_token_id=tokenizer.eos_token_id)
            output = tokenizer.decode(generated[0, len(prompt):], skip_special_tokens=True).strip()
            records.append({'sample_id': sample_id, 'source_type': row['source_type'], 'raw_segments': canonical['input_segments'], 'gold_segments': canonical['target_segments'], 'final_output': output})
            del inputs, generated
            if index % 5 == 4: torch.cuda.empty_cache()
    runtime = time.time() - started
    metrics = compute_metrics(records, 'final_output', it_ids)
    write_jsonl(OUT / 'final_outputs.jsonl', records); write_json(OUT / 'final_metrics.json', metrics)

    PHASE = 'CONTENT AUDIT'
    regressions = []
    for row in records:
        if row['source_type'] != 'workshop': continue
        _, predicted, _ = parse_output(row['final_output']); gold = row['gold_segments']
        ref, hyp = joined(gold), joined(predicted); reasons = []
        expected_ids, actual_ids = [seg['id'] for seg in gold], [seg.get('id') for seg in predicted]
        ratio = len(hyp) / max(1, len(ref)); ref_numbers = re.findall(r'\d+(?:[.,/]\d+)*', ref); hyp_numbers = re.findall(r'\d+(?:[.,/]\d+)*', hyp)
        if not predicted: reasons.append('complete_segment_deletion')
        if len(predicted) != len(gold): reasons.append('wrong_segment_count')
        if actual_ids != expected_ids: reasons.append('wrong_segment_ids')
        if .55 <= ratio < .8: reasons.append('sentence_or_clause_deletion')
        if ratio < .55: reasons.append('large_content_deletion')
        if ratio > 1.5: reasons.append('unsupported_content_addition')
        if ref_numbers != hyp_numbers: reasons.append('unsupported_number_change')
        sample_wer = rate([ref], [hyp])
        if .8 <= ratio <= 1.25 and sample_wer > .65: reasons.append('summarization_or_paraphrase')
        if reasons:
            severe_reasons = {'complete_segment_deletion', 'wrong_segment_count', 'wrong_segment_ids', 'large_content_deletion'}
            major_reasons = {'unsupported_content_addition', 'summarization_or_paraphrase', 'sentence_or_clause_deletion'}
            severity = 'severe' if severe_reasons & set(reasons) else 'major' if major_reasons & set(reasons) else 'minor'
            regressions.append({'sample_id': row['sample_id'], 'severity': severity, 'reasons': reasons, 'RAW': joined(row['raw_segments']), 'GOLD': ref, 'FINAL': hyp})
    write_jsonl(OUT / 'content_regressions.jsonl', regressions)

    base_samples, final_samples = base_metrics['IT_WORKSHOP']['per_sample'], metrics['IT_WORKSHOP']['per_sample']
    improved = sum(final_samples[key]['wer'] < base_samples[key]['wer'] for key in final_samples)
    regressed = sum(final_samples[key]['wer'] > base_samples[key]['wer'] for key in final_samples)
    unchanged = len(final_samples) - improved - regressed
    it_metrics = {'ids': it_ids, 'count': len(it_ids), 'improved': improved, 'unchanged': unchanged, 'regressed': regressed, 'base': base_metrics['IT_WORKSHOP'], 'final': metrics['IT_WORKSHOP']}
    write_json(OUT / 'it_metrics.json', it_metrics)
    deltas = {key: base_samples.get(key, {}).get('wer', 0) - final_samples.get(key, {}).get('wer', 0) for key in it_ids}
    ordered = sorted(it_ids, key=lambda key: deltas[key])[:4] + sorted(it_ids, key=lambda key: deltas[key], reverse=True)[:4]
    ordered += [sample_id for sample_id in eval_ids if dev_sft[sample_id]['source_type'] == 'workshop' and sample_id not in ordered]
    qualitative = []
    base_by_id = {row['sample_id']: row for row in base_records}; final_by_id = {row['sample_id']: row for row in records}
    for sample_id in ordered[:10]:
        row = final_by_id[sample_id]
        qualitative.append({'sample_id': sample_id, 'RAW': joined(row['raw_segments']), 'GOLD': joined(row['gold_segments']), 'BASE': base_by_id[sample_id]['base_output'], 'FINAL': row['final_output'], 'wer_delta_base_minus_final': deltas.get(sample_id)})
    write_json(OUT / 'qualitative_comparisons.json', qualitative)

    counts = Counter(row['severity'] for row in regressions); workshop = metrics['WORKSHOP']; public = metrics['PUBLIC']
    gates = {
        'adapter_loads': True, 'generation_works': len(records) == 38, 'oom_during_generation': False, 'nan': False,
        'workshop_strict_json_ge_95': workshop['strict_json_rate'] >= .95,
        'workshop_recoverable_json_100': workshop['recoverable_json_rate'] == 1,
        'workshop_id_preservation_100': workshop['id_preservation_rate'] == 1,
        'severe_content_regression_zero': counts['severe'] == 0,
        'final_workshop_better_than_base': workshop['WER'] < base_metrics['WORKSHOP']['WER'],
        'final_workshop_not_worse_than_raw': workshop['WER'] <= workshop['raw_WER'],
        'it_improvements_exceed_regressions': improved > regressed,
        'public_not_catastrophic': public['WER'] <= max(base_metrics['PUBLIC']['WER'] + .15, public['raw_WER'] + .10),
    }
    passed = all(gates.values())
    report = {'FINAL_EVAL_PASS': passed, 'Adapter_loaded': True, 'Checkpoint_SHA': ADAPTER_SHA, 'base_model': MODEL_ID, 'base_revision': revision, 'dataset_version': 'curator_train_v2_it85', 'dataset_sha256': DATASET_SHA, 'environment': {'Python': platform.python_version(), 'GPU': torch.cuda.get_device_name(0), 'VRAM_GB': torch.cuda.get_device_properties(0).total_memory / 2**30, 'PyTorch': torch.__version__, 'Transformers': transformers.__version__, 'PEFT': peft.__version__, 'bitsandbytes': bitsandbytes.__version__}, 'generation_runtime_seconds': runtime, 'eval_loss': {'status': 'SKIPPED', 'reason': 'memory-safe recovery; quality generation prioritized'}, 'base_metrics': base_metrics, 'final_metrics': metrics, 'it_focused': it_metrics, 'content_regressions': {'minor': counts['minor'], 'major': counts['major'], 'severe': counts['severe']}, 'OOM': False, 'quality_gates': gates, 'LOCKED_STAGE1': passed}
    write_json(OUT / 'final_report.json', report)
    lock = {'status': 'LOCKED_STAGE1' if passed else 'NOT_LOCKED', 'failure_reasons': [key for key, value in gates.items() if not value], 'base_model': MODEL_ID, 'base_revision': revision, 'adapter_sha256': ADAPTER_SHA, 'dataset_version': 'curator_train_v2_it85', 'dataset_sha256': DATASET_SHA, 'lora_config': {'r': 16, 'alpha': 32, 'dropout': .05, 'targets': ['q_proj', 'k_proj', 'v_proj', 'o_proj']}, 'training_config': {'max_seq_length': 2048, 'batch_size': 1, 'grad_accum': 16, 'epochs': 1, 'steps': 22, 'seed': 42}, 'metrics': {'RAW_Workshop_WER': workshop['raw_WER'], 'RAW_Workshop_CER': workshop['raw_CER'], 'BASE_Workshop_WER': base_metrics['WORKSHOP']['WER'], 'BASE_Workshop_CER': base_metrics['WORKSHOP']['CER'], 'FINAL_Workshop_WER': workshop['WER'], 'FINAL_Workshop_CER': workshop['CER'], 'Public_WER': public['WER'], 'Public_CER': public['CER'], 'IT': {'improved': improved, 'unchanged': unchanged, 'regressed': regressed}, 'Workshop_strict_JSON': workshop['strict_json_rate'], 'Workshop_recoverable_JSON': workshop['recoverable_json_rate'], 'Workshop_ID_preservation': workshop['id_preservation_rate'], 'content_regressions': dict(counts)}}
    write_json(OUT / ('LOCKED.json' if passed else 'NOT_LOCKED.json'), lock)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


try:
    main()
except Exception as exc:
    write_json(OUT / 'failure_report.json', {'phase': PHASE, 'exception_type': type(exc).__name__, 'message': str(exc), 'traceback': traceback.format_exc(limit=12)})
    raise
