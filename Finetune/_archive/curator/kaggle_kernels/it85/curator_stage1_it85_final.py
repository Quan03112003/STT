import sys, subprocess
from pathlib import Path

WHEEL = next(Path('/kaggle/input').rglob('bitsandbytes-0.50.1-*.whl'))
subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '-q', str(WHEEL)], check=True)

import gc, hashlib, importlib.metadata as md, json, math, os, platform, random, re, time, traceback
from collections import Counter
from collections.abc import Mapping

import bitsandbytes, peft, tokenizers, torch, transformers
from datasets import Dataset
from peft import LoraConfig, PeftModel, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, Trainer, TrainerCallback, TrainingArguments

SEED = 42
MODEL_ID = 'Qwen/Qwen2.5-7B-Instruct'
MAXLEN = 2048
OUT = Path('/kaggle/working/curator_stage1_it85_final')
OUT.mkdir(parents=True, exist_ok=True)
EXPECTED = {
    'train_sft.jsonl': '531d32d6b386e4e5dcd0d989e79d0d2ea1558af54c39b7744aa3421451a7326e',
    'dev_sft.jsonl': 'a4044030ce79a6226f41fd1678674fb752ee339e8dcb514e6822e83c0fe315f8',
    'manifest.json': 'a1272e0077a9b8772aca9fbcb6375bbe9eb04b547229ee0d5d6ea214c95ff38a',
}
FAILED_PHASE = 'BOOT'


def phase(number, name):
    global FAILED_PHASE
    FAILED_PHASE = name
    print(f'[{number}/9] {name}', flush=True)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def write_jsonl(path, rows):
    Path(path).write_text(''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in rows), encoding='utf-8')


def normalize_token_ids(value):
    if hasattr(value, 'ids'):
        value = value.ids
    elif isinstance(value, Mapping):
        value = value['input_ids']
    elif hasattr(value, 'input_ids'):
        value = value.input_ids
    if torch.is_tensor(value):
        value = value.detach().cpu().tolist()
    if value and isinstance(value[0], (list, tuple)):
        value = value[0]
    return [int(item) for item in value]


def edit_distance(a, b):
    row = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        nxt = [i] + [0] * len(b)
        for j, right in enumerate(b, 1):
            nxt[j] = min(nxt[j - 1] + 1, row[j] + 1, row[j - 1] + (left != right))
        row = nxt
    return row[-1]


def error_rate(refs, hyps, chars=False):
    split = list if chars else str.split
    return sum(edit_distance(split(ref), split(hyp)) for ref, hyp in zip(refs, hyps)) / max(1, sum(len(split(ref)) for ref in refs))


def recover_json(text):
    text = text.strip()
    candidates = [text]
    fenced = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.S | re.I)
    if fenced:
        candidates.append(fenced.group(1))
    left, right = text.find('{'), text.rfind('}')
    if 0 <= left < right:
        candidates.append(text[left:right + 1])
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
            segments = obj.get('segments') if isinstance(obj, dict) else None
            if isinstance(segments, list):
                return obj, segments, candidate == text
        except Exception:
            pass
    return None, [], False


def segment_text(segments):
    return ' '.join(str(segment.get('text', '')) for segment in segments).strip()


class StepLog(TrainerCallback):
    def __init__(self):
        self.rows = []

    def on_log(self, args, state, control, logs=None, **kwargs):
        if logs:
            self.rows.append({'step': state.global_step, **logs, 'gpu_allocated_gb': torch.cuda.memory_allocated() / 2**30, 'gpu_reserved_gb': torch.cuda.memory_reserved() / 2**30})


def run():
    random.seed(SEED); torch.manual_seed(SEED); torch.cuda.manual_seed_all(SEED)
    phase(1, 'DATASET')
    data = next(path.parent for path in Path('/kaggle/input').rglob('train_sft.jsonl') if (path.parent / 'manifest.json').exists())
    model_path = str(next(path.parent for path in Path('/kaggle/input').rglob('config.json') if 'qwen' in str(path).casefold()))
    actual = {name: sha(data / name) for name in EXPECTED}
    assert actual == EXPECTED, {'actual': actual, 'expected': EXPECTED}
    train_sft, dev_sft = read_jsonl(data / 'train_sft.jsonl'), read_jsonl(data / 'dev_sft.jsonl')
    train_canonical, dev_canonical = read_jsonl(data / 'train.jsonl'), read_jsonl(data / 'dev.jsonl')
    canonical = {row['sample_id']: row for row in dev_canonical}
    manifest = json.loads((data / 'manifest.json').read_text())
    assert manifest['CURATOR_STAGE1_DATA_READY'] and not any(manifest['hard_fail_counts'].values())

    phase(2, 'PREFLIGHT')
    assert torch.cuda.is_available()
    gpu = torch.cuda.get_device_name(0); props = torch.cuda.get_device_properties(0)
    assert 'T4' in gpu.upper(), gpu
    dtype = torch.float16
    env = {'Python': platform.python_version(), 'GPU': gpu, 'VRAM_GB': props.total_memory / 2**30, 'CUDA': torch.version.cuda, 'PyTorch': torch.__version__, 'Transformers': transformers.__version__, 'tokenizers': tokenizers.__version__, 'PEFT': peft.__version__, 'TRL': md.version('trl') if any(dist.metadata.get('Name', '').lower() == 'trl' for dist in md.distributions()) else 'not installed/not used', 'bitsandbytes': bitsandbytes.__version__, 'compute_dtype': 'float16'}
    print(json.dumps(env, indent=2), flush=True)
    tokenizer = AutoTokenizer.from_pretrained(model_path)
    tokenizer.pad_token = tokenizer.eos_token; tokenizer.padding_side = 'right'

    def encode(row):
        rendered = tokenizer.apply_chat_template(row['messages'], tokenize=False, add_generation_prompt=False)
        target = row['messages'][-1]['content']; start = rendered.rfind(target); end = start + len(target)
        assert start >= 0 and target
        encoded = tokenizer(rendered, add_special_tokens=False, return_offsets_mapping=True)
        input_ids = normalize_token_ids(encoded['input_ids'])
        labels = [token if right > start and left < end else -100 for token, (left, right) in zip(input_ids, encoded['offset_mapping'])]
        assert len(input_ids) <= MAXLEN and any(token != -100 for token in labels)
        first = next(index for index, token in enumerate(labels) if token != -100)
        assert all(token == -100 for token in labels[:first])
        return {'input_ids': input_ids, 'attention_mask': [1] * len(input_ids), 'labels': labels, 'sample_id': row['sample_id'], 'source_type': row['source_type']}

    encoded_train = [encode(row) for row in train_sft]
    encoded_dev = [encode(row) for row in dev_sft]
    all_encoded = encoded_train + encoded_dev
    over_1024 = [row for row in all_encoded if len(row['input_ids']) > 1024]
    longest = max(all_encoded, key=lambda row: len(row['input_ids']))
    random_10 = sorted(all_encoded, key=lambda row: hashlib.sha256(f'{SEED}:mask:{row["sample_id"]}'.encode()).hexdigest())[:10]
    checks = {row['sample_id']: row for row in random_10 + over_1024 + [longest]}
    mask_report = [{'sample_id': row['sample_id'], 'total_tokens': len(row['input_ids']), 'supervised_tokens': sum(token != -100 for token in row['labels']), 'prompt_supervised_tokens': sum(token != -100 for token in row['labels'][:next(i for i, token in enumerate(row['labels']) if token != -100)])} for row in checks.values()]
    assert len(over_1024) == 13 and len(longest['input_ids']) <= MAXLEN and all(row['prompt_supervised_tokens'] == 0 and row['supervised_tokens'] > 0 for row in mask_report)
    write_json(OUT / 'masking_report.json', mask_report)

    def stable(source, count):
        return sorted([row for row in dev_sft if row['source_type'] == source], key=lambda row: hashlib.sha256(f'{SEED}:eval:{row["sample_id"]}'.encode()).hexdigest())[:count]

    eval_rows = stable('workshop', 999) + stable('public', 20)
    eval_ids = [row['sample_id'] for row in eval_rows]
    assert sum(row['source_type'] == 'workshop' for row in eval_rows) == 18 and sum(row['source_type'] == 'public' for row in eval_rows) == 20
    write_json(OUT / 'final_eval_ids.json', eval_ids)
    it_terms = re.compile(r'\b(?:agent|AI|LLM|API|MCP|context|repository|technical|design|document|task|implement|output|pipeline|prompt|model|test|code|memory)\b', re.I)
    it_ids = [row['sample_id'] for row in eval_rows if row['source_type'] == 'workshop' and it_terms.search(' '.join(seg['text'] for seg in canonical[row['sample_id']]['target_segments']))]
    write_json(OUT / 'it_eval_ids.json', it_ids)

    def collate(items):
        width = max(len(item['input_ids']) for item in items)
        return {key: torch.tensor([item[key] + ([tokenizer.pad_token_id] if key == 'input_ids' else [0] if key == 'attention_mask' else [-100]) * (width - len(item[key])) for item in items]) for key in ('input_ids', 'attention_mask', 'labels')}

    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=dtype)
    lora = LoraConfig(r=16, lora_alpha=32, lora_dropout=.05, target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj'], bias='none', task_type='CAUSAL_LM')

    def load_base():
        model = AutoModelForCausalLM.from_pretrained(model_path, quantization_config=bnb, device_map='auto', torch_dtype=dtype)
        model.config.use_cache = False
        return model

    @torch.inference_mode()
    def generate(model, row):
        rendered = tokenizer.apply_chat_template(row['messages'][:-1], tokenize=False, add_generation_prompt=True)
        prompt = normalize_token_ids(tokenizer(rendered, add_special_tokens=False)['input_ids'])
        tensor = torch.tensor([prompt], device=next(model.parameters()).device)
        output = model.generate(tensor, max_new_tokens=768, do_sample=False, pad_token_id=tokenizer.eos_token_id)
        return tokenizer.decode(output[0, len(prompt):], skip_special_tokens=True).strip()

    def outputs_for(model, key):
        records = []
        model.eval()
        for row in eval_rows:
            item = canonical[row['sample_id']]
            records.append({'sample_id': row['sample_id'], 'source_type': row['source_type'], 'raw_segments': item['input_segments'], 'gold_segments': item['target_segments'], key: generate(model, row)})
        return records

    def metrics(records, key):
        groups = {}
        for group, subset in [('ALL', records), ('WORKSHOP', [x for x in records if x['source_type'] == 'workshop']), ('PUBLIC', [x for x in records if x['source_type'] == 'public']), ('IT_WORKSHOP', [x for x in records if x['sample_id'] in it_ids])]:
            refs, raws, hyps = [], [], []; strict = recoverable = ids_ok = 0
            per_sample = {}
            for item in subset:
                obj, predicted, direct = recover_json(item[key]); gold = item['gold_segments']
                strict += bool(obj) and direct; recoverable += bool(obj)
                ids_ok += [seg.get('id') for seg in predicted] == [seg['id'] for seg in gold]
                ref, raw, hyp = segment_text(gold), segment_text(item['raw_segments']), segment_text(predicted)
                refs.append(ref); raws.append(raw); hyps.append(hyp)
                per_sample[item['sample_id']] = {'raw_wer': error_rate([ref], [raw]), 'wer': error_rate([ref], [hyp])}
            groups[group] = {'count': len(subset), 'strict_json_rate': strict / max(1, len(subset)), 'recoverable_json_rate': recoverable / max(1, len(subset)), 'id_preservation_rate': ids_ok / max(1, len(subset)), 'WER': error_rate(refs, hyps), 'CER': error_rate(refs, hyps, True), 'raw_WER': error_rate(refs, raws), 'raw_CER': error_rate(refs, raws, True), 'per_sample': per_sample}
        return groups

    phase(3, 'BASELINE')
    base = load_base(); base_revision = getattr(base.config, '_commit_hash', None)
    base_records = outputs_for(base, 'base_output'); base_metrics = metrics(base_records, 'base_output')
    write_jsonl(OUT / 'base_outputs.jsonl', base_records); write_json(OUT / 'base_metrics.json', base_metrics)

    def prepare(base_model):
        prepared = prepare_model_for_kbit_training(base_model, use_gradient_checkpointing=True)
        return peft.get_peft_model(prepared, lora)

    def args(directory, **extra):
        common = dict(output_dir=str(directory), per_device_train_batch_size=1, gradient_accumulation_steps=16, gradient_checkpointing=True, learning_rate=1e-4, warmup_ratio=.03, lr_scheduler_type='cosine', optim='paged_adamw_8bit', weight_decay=.01, max_grad_norm=1.0, logging_steps=1, report_to='none', seed=SEED, data_seed=SEED, fp16=True, bf16=False, remove_unused_columns=False, save_total_limit=1)
        common.update(extra)
        return TrainingArguments(**common)

    dataset = Dataset.from_list([{key: value for key, value in row.items() if key in ('input_ids', 'attention_mask', 'labels')} for row in encoded_train])
    phase(4, 'SMOKE TRAIN')
    smoke_model = prepare(base); smoke_log = StepLog()
    smoke_trainer = Trainer(model=smoke_model, args=args(OUT / 'smoke_checkpoints', max_steps=10, save_strategy='no'), train_dataset=dataset, data_collator=collate, callbacks=[smoke_log])
    smoke_start = time.time(); smoke_result = smoke_trainer.train(); smoke_runtime = time.time() - smoke_start
    assert smoke_trainer.state.global_step == 10
    smoke_adapter = OUT / 'smoke_adapter'; smoke_model.save_pretrained(smoke_adapter, safe_serialization=True); tokenizer.save_pretrained(smoke_adapter)
    smoke_records = outputs_for(smoke_model, 'smoke_output'); smoke_metrics = metrics(smoke_records, 'smoke_output')
    write_jsonl(OUT / 'smoke_outputs.jsonl', smoke_records); write_json(OUT / 'smoke_metrics.json', smoke_metrics); write_json(OUT / 'smoke_loss_history.json', smoke_log.rows)

    phase(5, 'SMOKE GATE')
    smoke_losses = [row['loss'] for row in smoke_log.rows if 'loss' in row]
    smoke_reasons = []
    if not smoke_losses or not all(math.isfinite(value) for value in smoke_losses): smoke_reasons.append('missing_or_nonfinite_loss')
    if smoke_metrics['WORKSHOP']['WER'] > base_metrics['WORKSHOP']['WER'] + .25: smoke_reasons.append('catastrophic_workshop_wer_degradation')
    if smoke_metrics['WORKSHOP']['recoverable_json_rate'] < .8: smoke_reasons.append('generation_or_json_collapse')
    if smoke_metrics['WORKSHOP']['id_preservation_rate'] < .8: smoke_reasons.append('segment_id_collapse')
    smoke_gate = {'SMOKE_PASS': not smoke_reasons, 'reasons': smoke_reasons, 'steps': 10, 'runtime_seconds': smoke_runtime, 'initial_loss': smoke_losses[0] if smoke_losses else None, 'final_loss': smoke_losses[-1] if smoke_losses else None, 'min_loss': min(smoke_losses) if smoke_losses else None}
    write_json(OUT / 'smoke_gate.json', smoke_gate)
    if smoke_reasons:
        write_json(OUT / 'NOT_LOCKED.json', {'status': 'NOT_LOCKED', 'phase': 'SMOKE', 'reasons': smoke_reasons})
        raise RuntimeError(f'Smoke gate failed: {smoke_reasons}')

    phase(6, 'RESET MODEL')
    del smoke_trainer, smoke_model, base
    gc.collect(); torch.cuda.empty_cache(); before_reload = torch.cuda.memory_allocated() / 2**30
    fresh_base = load_base(); full_model = prepare(fresh_base)

    phase(7, 'FULL TRAIN')
    full_log = StepLog(); expected_steps = math.ceil(len(encoded_train) / 16)
    full_trainer = Trainer(model=full_model, args=args(OUT / 'full_checkpoints', num_train_epochs=1, save_strategy='epoch'), train_dataset=dataset, eval_dataset=Dataset.from_list([{key: value for key, value in row.items() if key in ('input_ids', 'attention_mask', 'labels')} for row in encoded_dev]), data_collator=collate, callbacks=[full_log])
    full_start = time.time(); full_result = full_trainer.train(); full_runtime = time.time() - full_start
    assert full_trainer.state.global_step == expected_steps, (full_trainer.state.global_step, expected_steps)
    eval_result = full_trainer.evaluate()
    adapter = OUT / 'artifacts/curator_stage1_it85_final_candidate'; adapter.mkdir(parents=True, exist_ok=True)
    full_model.save_pretrained(adapter, safe_serialization=True); tokenizer.save_pretrained(adapter); full_trainer.state.save_to_json(str(adapter / 'trainer_state.json'))

    phase(8, 'FINAL EVAL')
    del full_trainer, full_model, fresh_base
    gc.collect(); torch.cuda.empty_cache()
    reload_base = load_base(); final_model = PeftModel.from_pretrained(reload_base, adapter); final_model.eval()
    full_records = outputs_for(final_model, 'full_output'); full_metrics = metrics(full_records, 'full_output')
    write_jsonl(OUT / 'full_outputs.jsonl', full_records); write_json(OUT / 'full_metrics.json', full_metrics); write_json(OUT / 'full_loss_history.json', full_log.rows)

    regressions = []
    base_by_id = {row['sample_id']: row for row in base_records}; smoke_by_id = {row['sample_id']: row for row in smoke_records}
    for row in full_records:
        if row['source_type'] != 'workshop': continue
        _, predicted, _ = recover_json(row['full_output']); expected_ids = [seg['id'] for seg in row['gold_segments']]; predicted_ids = [seg.get('id') for seg in predicted]
        ref, hyp = segment_text(row['gold_segments']), segment_text(predicted)
        reasons = []
        if not predicted: reasons.append('missing_target')
        if predicted_ids != expected_ids: reasons.append('wrong_id_or_segment_count')
        if len(hyp) < .55 * max(1, len(ref)): reasons.append('large_content_deletion')
        if len(hyp) > 1.6 * max(1, len(ref)): reasons.append('large_unsupported_insertion')
        ref_numbers = re.findall(r'\d+(?:[.,/]\d+)*', ref); hyp_numbers = re.findall(r'\d+(?:[.,/]\d+)*', hyp)
        if ref_numbers != hyp_numbers: reasons.append('number_change_review')
        if reasons:
            severity = 'severe' if any(reason in reasons for reason in ('missing_target', 'wrong_id_or_segment_count', 'large_content_deletion', 'large_unsupported_insertion')) else 'minor'
            regressions.append({'sample_id': row['sample_id'], 'severity': severity, 'reasons': reasons, 'gold': ref, 'full': hyp})
    write_jsonl(OUT / 'content_regressions.jsonl', regressions)
    it_base = base_metrics['IT_WORKSHOP']['per_sample']; it_full = full_metrics['IT_WORKSHOP']['per_sample']
    improved = sum(it_full[key]['wer'] < it_base[key]['wer'] for key in it_full); regressed = sum(it_full[key]['wer'] > it_base[key]['wer'] for key in it_full); unchanged = len(it_full) - improved - regressed
    qualitative = []
    for sample_id in [row['sample_id'] for row in full_records if row['source_type'] == 'workshop'][:10]:
        final = next(row for row in full_records if row['sample_id'] == sample_id)
        qualitative.append({'sample_id': sample_id, 'RAW': segment_text(final['raw_segments']), 'GOLD': segment_text(final['gold_segments']), 'BASE': base_by_id[sample_id]['base_output'], 'SMOKE': smoke_by_id[sample_id]['smoke_output'], 'FULL': final['full_output']})
    write_json(OUT / 'qualitative_it_examples.json', qualitative)

    phase(9, 'SAVE')
    full_losses = [row['loss'] for row in full_log.rows if 'loss' in row]
    severe = sum(row['severity'] == 'severe' for row in regressions)
    gates = {
        'technical': bool(full_losses) and all(math.isfinite(value) for value in full_losses),
        'strict_json_workshop': full_metrics['WORKSHOP']['strict_json_rate'] >= .95,
        'recoverable_json_workshop': full_metrics['WORKSHOP']['recoverable_json_rate'] == 1,
        'segment_id_preservation': full_metrics['WORKSHOP']['id_preservation_rate'] == 1,
        'workshop_better_than_base': full_metrics['WORKSHOP']['WER'] < base_metrics['WORKSHOP']['WER'],
        'workshop_not_worse_than_raw': full_metrics['WORKSHOP']['WER'] <= full_metrics['WORKSHOP']['raw_WER'],
        'it_improvements_exceed_regressions': improved > regressed,
        'severe_content_regression_zero': severe == 0,
    }
    training_config = {'base_model': MODEL_ID, 'base_revision': base_revision, 'dataset_version': 'curator_train_v2_it85', 'max_seq_length': MAXLEN, 'quantization': '4-bit NF4 double quantization', 'compute_dtype': 'fp16', 'lora': {'r': 16, 'alpha': 32, 'dropout': .05, 'targets': ['q_proj', 'k_proj', 'v_proj', 'o_proj']}, 'batch_size': 1, 'gradient_accumulation_steps': 16, 'effective_batch': 16, 'learning_rate': 1e-4, 'epochs': 1, 'expected_steps': expected_steps, 'actual_steps': expected_steps, 'seed': SEED, 'assistant_only_loss': True, 'packing': False}
    write_json(adapter / 'training_config.json', training_config); write_json(adapter / 'dataset_hashes.json', actual)
    report = {'CURATOR_STAGE1_IT85_FINAL': 'PASS' if all(gates.values()) else 'FAIL', 'LOCKED_STAGE1': all(gates.values()), 'FULL_TRAINING_STARTED': True, 'environment': env, 'dataset_hashes': actual, 'dataset_manifest': manifest, 'masking': {'checked': len(mask_report), 'failures': 0, 'over_1024': len(over_1024), 'over_2048': 0, 'max_tokens': len(longest['input_ids'])}, 'smoke_gate': smoke_gate, 'full_training': {'steps': expected_steps, 'epochs': 1, 'initial_loss': full_losses[0], 'final_loss': full_losses[-1], 'min_loss': min(full_losses), 'eval_loss': eval_result.get('eval_loss'), 'runtime_seconds': full_runtime, 'peak_vram_gb': torch.cuda.max_memory_allocated() / 2**30, 'memory_after_smoke_unload_gb': before_reload}, 'base_metrics': base_metrics, 'smoke_metrics': smoke_metrics, 'full_metrics': full_metrics, 'it_focused': {'ids': it_ids, 'improved': improved, 'unchanged': unchanged, 'regressed': regressed}, 'content_regressions': dict(Counter(row['severity'] for row in regressions)), 'quality_gates': gates}
    write_json(OUT / 'final_report.json', report); write_json(adapter / 'final_report.json', report)
    lock_payload = {'status': 'LOCKED_STAGE1' if all(gates.values()) else 'NOT_LOCKED', 'quality_gates': gates, 'base_model': MODEL_ID, 'base_revision': base_revision, 'dataset_version': 'curator_train_v2_it85', 'dataset_sha256': actual, 'adapter_sha256': sha(adapter / 'adapter_model.safetensors'), 'metrics': {'RAW_workshop_WER': full_metrics['WORKSHOP']['raw_WER'], 'BASE_workshop_WER': base_metrics['WORKSHOP']['WER'], 'FULL_workshop_WER': full_metrics['WORKSHOP']['WER'], 'RAW_workshop_CER': full_metrics['WORKSHOP']['raw_CER'], 'BASE_workshop_CER': base_metrics['WORKSHOP']['CER'], 'FULL_workshop_CER': full_metrics['WORKSHOP']['CER'], 'public': full_metrics['PUBLIC'], 'it_focused': {'improved': improved, 'unchanged': unchanged, 'regressed': regressed}}, 'seed': SEED}
    lock_name = 'LOCKED.json' if all(gates.values()) else 'NOT_LOCKED.json'; write_json(OUT / lock_name, lock_payload); write_json(adapter / lock_name, lock_payload)
    hashes = {str(path.relative_to(OUT)): sha(path) for path in [adapter / 'adapter_model.safetensors', adapter / 'adapter_config.json', adapter / 'training_config.json', OUT / 'final_report.json', OUT / lock_name]}
    write_json(OUT / 'sha256.json', hashes)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


try:
    run()
except Exception as exc:
    failure = {'FAILED_PHASE': FAILED_PHASE, 'exception_type': type(exc).__name__, 'message': str(exc), 'traceback': traceback.format_exc(limit=12)}
    write_json(OUT / 'failure_report.json', failure)
    print(json.dumps(failure, ensure_ascii=False, indent=2), flush=True)
    raise
