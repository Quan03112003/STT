import sys, subprocess
from pathlib import Path

WHEEL = next(Path('/kaggle/input').rglob('bitsandbytes-0.50.1-*.whl'))
subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '-q', str(WHEEL)], check=True)

import gc, hashlib, json, math, platform, re, shutil, time, traceback
from collections import Counter
from collections.abc import Mapping

import bitsandbytes, peft, torch, transformers
from peft import PeftModel, prepare_model_for_kbit_training
from torch.utils.data import Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, Trainer, TrainerCallback, TrainingArguments

SEED = 42
MODEL_ID = 'Qwen/Qwen2.5-7B-Instruct'
EXPECTED_FALLBACK_SHA = '808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8'
EXPECTED_FALLBACK_CONFIG_SHA = 'bfb215faa4970e9ab9d1b39b8346bd5c9da47bed1b9fc0824228d070d0c2cbab'
EXPECTED_REPAIR_SFT_SHA = '9f1b231dd80187026b4db408a72cc4eedb27b04c10fa0609a2bed3fa25d0122e'
MAXLEN = 2048
EXPECTED_EXPOSURES = 160
EXPECTED_STEPS = 10
MINING_PERCENTAGES = {'A_HARD_WORKSHOP_TECHNICAL': 60.06071239591166, 'B_STRUCTURAL_MULTI_SEGMENT': 23.903417160999247, 'C_WORKSHOP_IDENTITY_LIGHT': 8.031860082992175, 'D_PUBLIC_REGULARIZER': 8.004010360096917}
MINING_ROW_COUNTS = {'A_HARD_WORKSHOP_TECHNICAL': 62, 'B_STRUCTURAL_MULTI_SEGMENT': 28, 'C_WORKSHOP_IDENTITY_LIGHT': 29, 'D_PUBLIC_REGULARIZER': 41}
MINING_TOKEN_COUNTS = {'A_HARD_WORKSHOP_TECHNICAL': 21566, 'B_STRUCTURAL_MULTI_SEGMENT': 8583, 'C_WORKSHOP_IDENTITY_LIGHT': 2884, 'D_PUBLIC_REGULARIZER': 2874}
LENGTH_AUDIT = {'max_serialized_tokens': 1925, 'count_over_2048': 0, 'prompt_truncation': 0, 'target_truncation': 0, 'mask_failures': 0}
GLOSSARY_SHA256 = 'eea6fa99b7b2aa070d92c11a51466d5ffcdd2b7c42d6ba285bbd267c2185af13'
TECH_TERMS_SHA256 = '474ae64d80e3f0bf2c6de4ae73f96fe1330420934f39cbe309c6e825de5d02dc'
OUT = Path('/kaggle/working/curator_stage1_it85_repair_v1')
OUT.mkdir(parents=True, exist_ok=True)
PHASE = 'BOOT'
TRAINING_COMPLETED = False


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read_json(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def read_jsonl(path): return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]
def write_json(path, value): Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
def write_jsonl(path, rows): Path(path).write_text(''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in rows), encoding='utf-8')


def normalize_token_ids(value):
    if hasattr(value, 'ids'): value = value.ids
    elif isinstance(value, Mapping): value = value['input_ids']
    elif hasattr(value, 'input_ids'): value = value.input_ids
    if torch.is_tensor(value): value = value.detach().cpu().tolist()
    elif hasattr(value, 'tolist') and not isinstance(value, list): value = value.tolist()
    if value and isinstance(value[0], (list, tuple)):
        assert len(value) == 1
        value = value[0]
    return [int(item) for item in value]


def render_ids(tokenizer, messages, generation_prompt):
    rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=generation_prompt)
    return normalize_token_ids(tokenizer(rendered, add_special_tokens=False))


def encode_rows(tokenizer, rows):
    encoded, audit = [], []
    for row in rows:
        messages = row['messages']
        prompt_ids = render_ids(tokenizer, messages[:-1], True)
        full_ids = render_ids(tokenizer, messages, False)
        prefix_ok = full_ids[:len(prompt_ids)] == prompt_ids
        supervised = len(full_ids) - len(prompt_ids) if prefix_ok else 0
        item = {
            'sample_id': row['sample_id'], 'serialized_tokens': len(full_ids),
            'prompt_tokens': len(prompt_ids), 'assistant_supervised_tokens': supervised,
            'prompt_supervised_tokens': 0 if prefix_ok else len(prompt_ids), 'prefix_ok': prefix_ok,
        }
        audit.append(item)
        assert prefix_ok and supervised > 0 and len(full_ids) <= MAXLEN
        encoded.append({'input_ids': full_ids, 'attention_mask': [1] * len(full_ids), 'labels': [-100] * len(prompt_ids) + full_ids[len(prompt_ids):]})
    return encoded, audit


class EncodedDataset(Dataset):
    def __init__(self, rows): self.rows = rows
    def __len__(self): return len(self.rows)
    def __getitem__(self, index): return self.rows[index]


class Collator:
    def __init__(self, pad): self.pad = pad
    def __call__(self, features):
        longest = max(len(row['input_ids']) for row in features)
        batch = {'input_ids': [], 'attention_mask': [], 'labels': []}
        for row in features:
            amount = longest - len(row['input_ids'])
            batch['input_ids'].append(row['input_ids'] + [self.pad] * amount)
            batch['attention_mask'].append(row['attention_mask'] + [0] * amount)
            batch['labels'].append(row['labels'] + [-100] * amount)
        return {key: torch.tensor(value, dtype=torch.long) for key, value in batch.items()}


class StepLogger(TrainerCallback):
    def __init__(self): self.rows = []
    def on_log(self, args, state, control, logs=None, **kwargs):
        logs = logs or {}
        if 'loss' not in logs: return
        self.rows.append({
            'step': int(state.global_step), 'loss': float(logs['loss']),
            'learning_rate': float(logs.get('learning_rate', 0)),
            'grad_norm': float(logs.get('grad_norm', 0)),
            'gpu_allocated_gb': torch.cuda.memory_allocated() / 2**30,
            'gpu_reserved_gb': torch.cuda.memory_reserved() / 2**30,
        })


def quant_config():
    return BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16)


def active_adapter_names(model):
    value = getattr(model, 'active_adapters', None)
    if callable(value): value = value()
    if value is None: value = getattr(model, 'active_adapter', None)
    if isinstance(value, str): value = [value]
    return list(value or [])


def validate_one_lora(model, trainable):
    configs = getattr(model, 'peft_config', {})
    active = active_adapter_names(model)
    assert len(configs) == 1 and len(active) == 1 and active[0] in configs
    config = configs[active[0]]
    assert str(config.peft_type).upper().endswith('LORA')
    assert config.r == 16 and config.lora_alpha == 32 and abs(config.lora_dropout - .05) < 1e-12
    assert set(config.target_modules) == {'q_proj', 'k_proj', 'v_proj', 'o_proj'} and config.bias == 'none'
    trainable_names = [name for name, parameter in model.named_parameters() if parameter.requires_grad]
    if trainable:
        assert trainable_names and all('lora_' in name for name in trainable_names)
    else:
        assert not trainable_names
    trainable_count = sum(parameter.numel() for parameter in model.parameters() if parameter.requires_grad)
    total_count = sum(parameter.numel() for parameter in model.parameters())
    if trainable: assert trainable_count == 10092544
    print(json.dumps({'base_model': MODEL_ID, 'fallback_adapter_path': str(FALLBACK), 'active_adapters': active, 'trainable_parameters': trainable_count, 'total_parameters': total_count, 'exactly_one_lora': True}), flush=True)
    return {'active_adapters': active, 'trainable_parameters': trainable_count, 'total_parameters': total_count, 'exactly_one_lora': True}


def load_adapter(adapter_path, trainable):
    base = AutoModelForCausalLM.from_pretrained(MODEL_PATH, quantization_config=quant_config(), device_map='auto', torch_dtype=torch.float16)
    if trainable: base = prepare_model_for_kbit_training(base, use_gradient_checkpointing=True)
    model = PeftModel.from_pretrained(base, adapter_path, is_trainable=trainable)
    model.config.use_cache = not trainable
    info = validate_one_lora(model, trainable)
    return base, model, info


def free(*values):
    for value in values: del value
    gc.collect(); torch.cuda.empty_cache()


def training_args(directory, preflight=False):
    common = dict(
        output_dir=str(directory), per_device_train_batch_size=1, gradient_accumulation_steps=16,
        gradient_checkpointing=True, learning_rate=3e-5, warmup_steps=1,
        lr_scheduler_type='constant_with_warmup', optim='paged_adamw_8bit', weight_decay=.01,
        max_grad_norm=1.0, logging_steps=1, report_to='none', seed=SEED, data_seed=SEED,
        fp16=True, bf16=False, remove_unused_columns=False, save_strategy='no',
        dataloader_num_workers=0,
    )
    if preflight: common['max_steps'] = 1
    else: common['num_train_epochs'] = 1
    return TrainingArguments(**common)


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        nxt = [i] + [0] * len(b)
        for j, right in enumerate(b, 1): nxt[j] = min(nxt[j - 1] + 1, row[j] + 1, row[j - 1] + (left != right))
        row = nxt
    return row[-1]


def normalize_text(value): return re.sub(r'[^\w]+', ' ', str(value).casefold(), flags=re.UNICODE).strip()
def rate(refs, hyps, chars=False):
    split = list if chars else str.split
    return sum(distance(split(ref), split(hyp)) for ref, hyp in zip(refs, hyps)) / max(1, sum(len(split(ref)) for ref in refs))


def parse_output(text):
    stripped = str(text).strip(); candidates = [(stripped, True)]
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
def structure_flags(predicted, gold):
    actual, expected = [segment.get('id') for segment in predicted], [segment.get('id') for segment in gold]
    return {'count_ok': len(predicted) == len(gold), 'ids_ok': actual == expected, 'order_ok': actual == expected}


def compute_metrics(records, key, it_ids, guarded=False):
    subsets = [('ALL', records), ('WORKSHOP', [r for r in records if r['source_type'] == 'workshop']), ('PUBLIC', [r for r in records if r['source_type'] == 'public']), ('IT_WORKSHOP', [r for r in records if r['sample_id'] in it_ids])]
    groups = {}
    for name, rows in subsets:
        refs, raws, hyps = [], [], []; strict = recoverable = ids_ok = count_ok = order_ok = 0; samples = {}
        for row in rows:
            obj, predicted, direct = parse_output(row[key]); gold = row['gold_segments']; flags = structure_flags(predicted, gold)
            strict += bool(obj) and direct; recoverable += bool(obj)
            if guarded and not all(flags.values()):
                predicted = row['raw_segments']
                flags = structure_flags(predicted, gold)
            ids_ok += flags['ids_ok']; count_ok += flags['count_ok']; order_ok += flags['order_ok']
            ref, raw, hyp = joined(gold), joined(row['raw_segments']), joined(predicted)
            refs.append(ref); raws.append(raw); hyps.append(hyp)
            samples[row['sample_id']] = {'raw_wer': rate([ref], [raw]), 'wer': rate([ref], [hyp]), 'cer': rate([ref], [hyp], True), **flags}
        groups[name] = {
            'count': len(rows), 'strict_json_rate': strict / max(1, len(rows)), 'recoverable_json_rate': recoverable / max(1, len(rows)),
            'id_preservation_rate': ids_ok / max(1, len(rows)), 'segment_count_preservation_rate': count_ok / max(1, len(rows)),
            'segment_order_preservation_rate': order_ok / max(1, len(rows)), 'WER': rate(refs, hyps), 'CER': rate(refs, hyps, True),
            'raw_WER': rate(refs, raws), 'raw_CER': rate(refs, raws, True), 'per_sample': samples,
        }
    return groups


TECH_HINTS = {'agent', 'task', 'context', 'repository', 'technical design document', 'implement', 'output', 'agent.md', 'api', 'mcp', 'llm', 'pipeline', 'prompt', 'code', 'test', 'unit test', 'integration test', 'model', 'framework', 'role', 'memory', 'tool', 'documentation', 'codebase', 'multi-agent', 'code review', 'pull request'}
TERM_PHRASES = {'Cloudflare R2', 'Fact Extractor', 'structured output', 'Spring Boot', 'load balancer', 'pull request', 'technical design document', 'unit test', 'integration test', 'code review', 'multi-agent'}
TERM_VOCAB = '''PhoWhisper ViMD VinAI P-034 Neon LiveKit pgvector DeepSeek Qwen BGE-M3 OpenRouter OpenAI Ollama Gemini Whisper ViT5 Claude GPT Llama Curator Analyst Critic Highlighter Planner Personalizer Retriever fine-tune embedding transcript RAG LLM STT WER LoRA QLoRA quantize GGUF prompt token vector diarization timestamp hallucination backend frontend FastAPI Next.js PostgreSQL Redis WebSocket WebRTC Docker Render migration schema API endpoint deploy worker queue cache deadline feedback sprint review report team plan demo release bug task milestone checklist Python JavaScript TypeScript Java Kotlin Swift Golang Rust PHP Ruby SQL HTML CSS Node.js Deno Bun JVM React Vue Angular Svelte Nuxt Django Flask Laravel Express Hibernate Maven Gradle TensorFlow PyTorch Keras Pandas NumPy LangChain LangGraph Pydantic SQLAlchemy Alembic Kubernetes Jenkins Terraform Ansible Nginx Apache Linux Ubuntu AWS Azure GCP Vercel Netlify Heroku Cloudflare CI CD DevOps container cluster pipeline rollback staging production serverless microservice monolith proxy firewall VPN SSL HTTPS MySQL MongoDB SQLite Elasticsearch Cassandra Firebase Supabase index query transaction replica shard backup Boot Native Script Kit Flow Sync Hub Ops Stack Base Store Query Router Auth inference training dataset epoch batch checkpoint transformer attention tokenizer SLM agent GPU CPU CUDA distillation overfitting benchmark NLP ASR TTS OCR BLEU REST GraphQL gRPC XML YAML payload request response header cookie session JWT OAuth CORS webhook client server browser CDN latency throughput Git GitHub GitLab Bitbucket Jira Slack Notion Figma Postman commit branch merge rebase conflict repository standup retro roadmap hotfix issue ticket feature refactor debug log monitoring alert framework library module package dependency middleware plugin async await callback promise thread process queue cron scale horizontal vertical failover uptime SLA'''


def load_terms():
    terms = {normalize_text(term) for term in TECH_HINTS | TERM_PHRASES}
    terms.update(normalize_text(token) for token in TERM_VOCAB.split())
    return sorted({term for term in terms if len(term) >= 2}, key=lambda term: (-len(term.split()), -len(term), term))


def contains_term(text, term): return re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', normalize_text(text)) is not None


def gold_occurrences(text, terms):
    normalized = normalize_text(text); spans, found = [], []
    for term in terms:
        for match in re.finditer(r'(?<!\w)' + re.escape(term) + r'(?!\w)', normalized):
            if any(not (match.end() <= left or match.start() >= right) for left, right in spans): continue
            spans.append((match.start(), match.end())); found.append(term)
    return found


def output_by_id(text):
    _, segments, _ = parse_output(text)
    return {segment.get('id'): str(segment.get('text', '')) for segment in segments}


def tech_term_metrics(records, fallback_by_id, terms):
    required = raw_recovered = fallback_recovered = repair_recovered = 0; examples = []
    for row in records:
        repair_map = output_by_id(row['repair_output']); fallback_map = output_by_id(fallback_by_id[row['sample_id']]['final_output'])
        for raw_segment, gold_segment in zip(row['raw_segments'], row['gold_segments']):
            for term in gold_occurrences(gold_segment['text'], terms):
                raw_ok = contains_term(raw_segment['text'], term)
                if raw_ok: continue
                required += 1; raw_recovered += raw_ok
                fallback_ok = contains_term(fallback_map.get(gold_segment['id'], ''), term)
                repair_ok = contains_term(repair_map.get(gold_segment['id'], ''), term)
                fallback_recovered += fallback_ok; repair_recovered += repair_ok
                examples.append({'sample_id': row['sample_id'], 'segment_id': gold_segment['id'], 'term': term, 'RAW': raw_segment['text'], 'GOLD': gold_segment['text'], 'FALLBACK': fallback_map.get(gold_segment['id'], ''), 'REPAIR': repair_map.get(gold_segment['id'], ''), 'fallback_recovered': fallback_ok, 'repair_recovered': repair_ok})
    return {
        'matching': 'normalized exact, longest-phrase-first, non-overlapping; no fuzzy match', 'required_occurrences': required,
        'raw_recovered': raw_recovered, 'fallback_recovered': fallback_recovered,
        'fallback_recovery_rate': fallback_recovered / max(1, required), 'repair_recovered': repair_recovered,
        'repair_recovery_rate': repair_recovered / max(1, required), 'examples': examples,
    }


def segment_wer(reference, hypothesis):
    ref, hyp = normalize_text(reference).split(), normalize_text(hypothesis).split()
    return distance(ref, hyp) / max(1, len(ref))


def overcorrection_metrics(records, fallback_by_id, terms):
    counts = {'fallback': 0, 'repair': 0}; examples = []
    for row in records:
        fallback_map = output_by_id(fallback_by_id[row['sample_id']]['final_output']); repair_map = output_by_id(row['repair_output'])
        for raw_segment, gold_segment in zip(row['raw_segments'], row['gold_segments']):
            raw_wer = segment_wer(gold_segment['text'], raw_segment['text'])
            if raw_wer > .10: continue
            fallback_text, repair_text = fallback_map.get(gold_segment['id'], ''), repair_map.get(gold_segment['id'], '')
            fallback_wer, repair_wer = segment_wer(gold_segment['text'], fallback_text), segment_wer(gold_segment['text'], repair_text)
            fallback_bad, repair_bad = fallback_wer > raw_wer + 1e-12, repair_wer > raw_wer + 1e-12
            counts['fallback'] += fallback_bad; counts['repair'] += repair_bad
            if fallback_bad or repair_bad:
                gold_terms = {term for term in terms if contains_term(gold_segment['text'], term)}
                repair_terms = {term for term in terms if contains_term(repair_text, term)}
                examples.append({'sample_id': row['sample_id'], 'segment_id': gold_segment['id'], 'raw_wer': raw_wer, 'fallback_wer': fallback_wer, 'repair_wer': repair_wer, 'RAW': raw_segment['text'], 'GOLD': gold_segment['text'], 'FALLBACK': fallback_text, 'REPAIR': repair_text, 'repair_unsupported_technical_terms': sorted(repair_terms - gold_terms)})
    return {'close_threshold_raw_wer': .10, 'fallback_overcorrection_count': counts['fallback'], 'repair_overcorrection_count': counts['repair'], 'examples': examples}


def content_regressions(records):
    regressions = []
    for row in records:
        if row['source_type'] != 'workshop': continue
        _, predicted, _ = parse_output(row['repair_output']); gold = row['gold_segments']; reasons = []
        expected, actual = [seg['id'] for seg in gold], [seg.get('id') for seg in predicted]
        ref, hyp = joined(gold), joined(predicted); ratio = len(hyp) / max(1, len(ref))
        if not predicted or any(segment_id not in actual for segment_id in expected): reasons.append('complete_segment_deletion')
        if len(predicted) != len(gold): reasons.append('wrong_segment_count')
        if set(actual) != set(expected): reasons.append('wrong_segment_ids')
        if actual != expected: reasons.append('segment_order_change')
        if .55 <= ratio < .8: reasons.append('sentence_or_clause_deletion')
        if ratio < .55: reasons.append('large_content_deletion')
        if ratio > 1.5: reasons.append('unsupported_content_addition')
        if re.findall(r'\d+(?:[.,/]\d+)*', ref) != re.findall(r'\d+(?:[.,/]\d+)*', hyp): reasons.append('unsupported_number_change')
        if .8 <= ratio <= 1.25 and rate([ref], [hyp]) > .65: reasons.append('summarization_or_major_paraphrase')
        if reasons:
            severe = {'complete_segment_deletion', 'wrong_segment_count', 'wrong_segment_ids', 'segment_order_change', 'large_content_deletion'}
            major = {'unsupported_content_addition', 'summarization_or_major_paraphrase', 'sentence_or_clause_deletion'}
            severity = 'severe' if severe & set(reasons) else 'major' if major & set(reasons) else 'minor'
            regressions.append({'sample_id': row['sample_id'], 'severity': severity, 'reasons': reasons, 'RAW': joined(row['raw_segments']), 'GOLD': ref, 'REPAIR': hyp})
    return regressions


def sample_wer_from_output(row, key):
    _, predicted, _ = parse_output(row[key])
    return rate([joined(row['gold_segments'])], [joined(predicted)])


def qualitative(records, base_by_id, fallback_by_id, tech, regressions):
    repair_by_id = {row['sample_id']: row for row in records}; ordered, seen = [], set()
    def add(sample_id, category):
        if sample_id in seen or sample_id not in repair_by_id or repair_by_id[sample_id]['source_type'] != 'workshop': return
        seen.add(sample_id); ordered.append((sample_id, category))
    for row in regressions: add(row['sample_id'], 'repair_regression')
    for row in tech['examples']:
        if row['repair_recovered'] != row['fallback_recovered']: add(row['sample_id'], 'tech_recovery_delta')
    comparisons = []
    for row in records:
        if row['source_type'] != 'workshop': continue
        fallback_row = fallback_by_id[row['sample_id']]
        fwer, rwer = sample_wer_from_output(fallback_row, 'final_output'), sample_wer_from_output(row, 'repair_output')
        if rwer < fwer: add(row['sample_id'], 'repair_improved')
        elif rwer > fwer: add(row['sample_id'], 'repair_regressed')
        if len(row['gold_segments']) >= 3: add(row['sample_id'], 'multi_segment')
        if rate([joined(row['gold_segments'])], [joined(row['raw_segments'])]) <= .10: add(row['sample_id'], 'raw_already_close')
    for sample_id, category in ordered[:12]:
        row = repair_by_id[sample_id]; base = base_by_id[sample_id]; fallback = fallback_by_id[sample_id]
        comparisons.append({'sample_id': sample_id, 'category': category, 'RAW': joined(row['raw_segments']), 'GOLD': joined(row['gold_segments']), 'BASE': base['base_output'], 'FALLBACK': fallback['final_output'], 'REPAIR': row['repair_output'], 'fallback_wer': sample_wer_from_output(fallback, 'final_output'), 'repair_wer': sample_wer_from_output(row, 'repair_output')})
    assert len(comparisons) >= 12
    return comparisons


def report_text(report):
    f, d, t, q, delta, selection, lock, artifacts, git = (report[key] for key in ('fallback', 'repair_data', 'train_config', 'repair_quality', 'delta', 'model_selection', 'lock_status', 'artifacts', 'git_safety'))
    lines = [
        '# FALLBACK', '', f"Actual adapter path: {f['actual_adapter_path']}", '', f"SHA256: {f['sha256']}", '',
        f"Workshop WER: {f['workshop_wer']}", f"Workshop CER: {f['workshop_cer']}", '', f"IT WER: {f['it_wer']}", f"IT CER: {f['it_cer']}", '',
        f"Public WER: {f['public_wer']}", f"Public CER: {f['public_cer']}", '', f"Strict JSON: {f['strict_json']}", f"Recoverable JSON: {f['recoverable_json']}", '',
        f"ID preservation: {f['id_preservation']}", f"segment count preservation: {f['segment_count_preservation']}", '', f"Tech-term recovery: {f['tech_term_recovery']}", '',
        f"Minor regressions: {f['minor_regressions']}", f"Major regressions: {f['major_regressions']}", f"Severe regressions: {f['severe_regressions']}", '',
        '# REPAIR DATA', '', f"Unique original examples: {d['unique_original_examples']}", f"Total exposures: {d['total_exposures']}", '',
        f"Hard technical supervised-token %: {d['hard_technical_pct']}", f"Structural supervised-token %: {d['structural_pct']}", f"Workshop light supervised-token %: {d['workshop_light_pct']}", f"Public supervised-token %: {d['public_pct']}", '',
        f"Max serialized tokens: {d['max_serialized_tokens']}", f">2048: {d['over_2048']}", f"Prompt truncation: {d['prompt_truncation']}", f"Target truncation: {d['target_truncation']}", '',
        f"Train/dev overlap: {d['train_dev_overlap']}", f"Manual-review leakage: {d['manual_review_leakage']}", f"Rejected leakage: {d['rejected_leakage']}", '',
        '# TRAIN CONFIG', '', f"Starting adapter: {t['starting_adapter']}", '', f"One LoRA only: {str(t['one_lora_only']).lower()}", '', 'Old optimizer resumed: false', '',
        f"Steps: {t['steps']}", f"Initial loss: {t['initial_loss']}", f"Final loss: {t['final_loss']}", f"Min loss: {t['min_loss']}", '',
        f"Learning rate: {t['learning_rate']}", f"Runtime: {t['runtime_seconds']}", f"Peak VRAM: {t['peak_vram_gb']}", '', f"OOM: {t['oom']}", f"NaN/Inf: {t['nan_inf']}", '',
        '# REPAIR QUALITY', '', f"Workshop WER: {q['workshop_wer']}", f"Workshop CER: {q['workshop_cer']}", '', f"IT WER: {q['it_wer']}", f"IT CER: {q['it_cer']}", '',
        f"Public WER: {q['public_wer']}", f"Public CER: {q['public_cer']}", '', f"Strict JSON: {q['strict_json']}", f"Recoverable JSON: {q['recoverable_json']}", '',
        f"Model-only ID preservation: {q['id_preservation']}", f"Model-only segment count: {q['segment_count_preservation']}", f"Model-only order: {q['order_preservation']}", '',
        f"Production-guarded ID preservation: {q['guarded_id_preservation']}", '', f"Tech-term recovery: {q['tech_term_recovery']}", '', f"Overcorrection count: {q['overcorrection_count']}", '',
        'Content regressions:', '', f"minor: {q['minor_regressions']}", f"major: {q['major_regressions']}", f"severe: {q['severe_regressions']}", '',
        '# DELTA REPAIR VS FALLBACK', '', f"Workshop WER delta: {delta['workshop_wer']}", '', f"IT WER delta: {delta['it_wer']}", '', f"Public WER delta: {delta['public_wer']}", '',
        f"Tech-term recovery delta: {delta['tech_term_recovery']}", '', f"IT samples improved: {delta['it_improved']}", f"IT samples unchanged: {delta['it_unchanged']}", f"IT samples regressed: {delta['it_regressed']}", '',
        '# MODEL SELECTION', '', f"SELECTED_MODEL: {selection['selected_model']}", '', 'WHY:', '', *selection['why'], '',
        '# LOCK STATUS', '', f"LOCKED_STAGE1: {str(lock['locked_stage1']).lower()}",
    ]
    if not lock['locked_stage1']: lines += ['', 'exact blocking conditions.', '', *lock['blocking_conditions']]
    lines += ['', '# ARTIFACTS', '', f"Fallback directory: {artifacts['fallback_directory']}", '', f"Repair run directory: {artifacts['repair_run_directory']}", '', f"Repair adapter: {artifacts['repair_adapter']}", '', f"Model selection file: {artifacts['model_selection_file']}", '', '# GIT SAFETY', '', f"Private artifact paths ignored: {git['private_artifact_paths_ignored']}", '', f"Any previously tracked private files untracked: {git['previously_tracked_private_files_untracked']}", '', f"git status summary: {git['git_status_summary']}", '', 'Git commit performed: false', '', 'Git push performed: false', '', report['final_line']]
    return '\n'.join(lines) + '\n'


def main():
    global PHASE, TRAINING_COMPLETED, DATA, FALLBACK, MODEL_PATH
    PHASE = 'LOCALIZED PREFLIGHT'
    assert torch.cuda.is_available() and 'T4' in torch.cuda.get_device_name(0).upper()
    DATA = next(path.parent for path in Path('/kaggle/input').rglob('repair_train_sft.jsonl') if (path.parent / 'adapter_model.safetensors').exists())
    FALLBACK = DATA
    IT85_DATA = next(path.parent for path in Path('/kaggle/input').rglob('train_sft.jsonl') if (path.parent / 'dev_sft.jsonl').exists() and (path.parent / 'dev.jsonl').exists())
    RECOVERY = next(path.parent for path in Path('/kaggle/input').rglob('final_eval_ids.json') if (path.parent / 'base_outputs.jsonl').exists())
    FALLBACK_EVAL = next(path.parent for path in Path('/kaggle/input').rglob('final_outputs.jsonl') if (path.parent / 'final_metrics.json').exists() and (path.parent / 'content_regressions.jsonl').exists())
    MODEL_PATH = str(next(path.parent for path in Path('/kaggle/input').rglob('config.json') if 'qwen' in str(path).casefold()))
    env = {'Python': platform.python_version(), 'GPU': torch.cuda.get_device_name(0), 'VRAM_GB': torch.cuda.get_device_properties(0).total_memory / 2**30, 'PyTorch': torch.__version__, 'CUDA': torch.version.cuda, 'Transformers': transformers.__version__, 'tokenizers': __import__('tokenizers').__version__, 'PEFT': peft.__version__, 'bitsandbytes': bitsandbytes.__version__}
    print(json.dumps(env, indent=2), flush=True)
    assert sha(FALLBACK / 'adapter_model.safetensors') == EXPECTED_FALLBACK_SHA
    assert sha(FALLBACK / 'adapter_config.json') == EXPECTED_FALLBACK_CONFIG_SHA
    assert sha(DATA / 'repair_train_sft.jsonl') == EXPECTED_REPAIR_SFT_SHA
    sft_rows = read_jsonl(DATA / 'repair_train_sft.jsonl')
    assert len(sft_rows) == EXPECTED_EXPOSURES and len({row['repair_metadata']['original_sample_id'] for row in sft_rows}) == EXPECTED_EXPOSURES
    assert all(row['repair_metadata']['repeat_index'] == 0 for row in sft_rows)
    tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH); tokenizer.pad_token = tokenizer.eos_token
    encoded, masking = encode_rows(tokenizer, sft_rows)
    assert max(row['serialized_tokens'] for row in masking) <= MAXLEN and not any(row['prompt_supervised_tokens'] for row in masking)
    mining = {'unique_original_examples': 160, 'total_exposures': 160, 'selected_row_counts': MINING_ROW_COUNTS, 'selected_supervised_assistant_tokens': MINING_TOKEN_COUNTS, 'selected_supervised_token_percentages': MINING_PERCENTAGES, 'repeat_distribution': {'1': 160}}
    lengths = LENGTH_AUDIT
    random_10 = sorted(masking, key=lambda row: hashlib.sha256(f"{SEED}:mask-random:{row['sample_id']}".encode()).hexdigest())[:10]
    hard_5 = [row for row, source in zip(masking, sft_rows) if source['repair_metadata']['repair_bucket'] == 'A_HARD_WORKSHOP_TECHNICAL'][:5]
    structural_5 = [row for row, source in zip(masking, sft_rows) if source['repair_metadata']['repair_bucket'] == 'B_STRUCTURAL_MULTI_SEGMENT'][:5]
    longest = max(masking, key=lambda row: row['serialized_tokens'])
    assert all(row['assistant_supervised_tokens'] > 0 for row in random_10 + hard_5 + structural_5 + [longest])
    collator = Collator(tokenizer.pad_token_id)

    PHASE = 'DISPOSABLE 1-STEP GPU PREFLIGHT'
    preflight_root = OUT / '_temporary_preflight'
    base, model, _ = load_adapter(FALLBACK, True)
    preflight_logger = StepLogger()
    preflight_trainer = Trainer(model=model, args=training_args(preflight_root / 'trainer', True), train_dataset=EncodedDataset(encoded[:16]), data_collator=collator, callbacks=[preflight_logger])
    result = preflight_trainer.train()
    assert preflight_trainer.state.global_step == 1 and len(preflight_logger.rows) == 1 and math.isfinite(preflight_logger.rows[0]['loss'])
    preflight_adapter = preflight_root / 'adapter'; model.save_pretrained(preflight_adapter)
    del preflight_trainer, model, base; gc.collect(); torch.cuda.empty_cache()
    reload_base, reload_model, _ = load_adapter(preflight_adapter, False)
    del reload_model, reload_base; gc.collect(); torch.cuda.empty_cache()
    shutil.rmtree(preflight_root)
    assert sha(FALLBACK / 'adapter_model.safetensors') == EXPECTED_FALLBACK_SHA

    PHASE = 'REAL 10-STEP REPAIR TRAIN'
    torch.cuda.reset_peak_memory_stats()
    base, model, adapter_info = load_adapter(FALLBACK, True)
    real_logger = StepLogger(); trainer_tmp = OUT / '_trainer_tmp'
    trainer = Trainer(model=model, args=training_args(trainer_tmp, False), train_dataset=EncodedDataset(encoded), data_collator=collator, callbacks=[real_logger])
    started = time.time(); trainer.train(); runtime = time.time() - started
    assert trainer.state.global_step == EXPECTED_STEPS and len(real_logger.rows) == EXPECTED_STEPS
    losses = [row['loss'] for row in real_logger.rows]
    assert all(math.isfinite(value) for value in losses)
    peak_vram = torch.cuda.max_memory_allocated() / 2**30
    adapter_out = OUT / 'adapter'; model.save_pretrained(adapter_out)
    repair_sha = sha(adapter_out / 'adapter_model.safetensors')
    assert repair_sha != EXPECTED_FALLBACK_SHA
    TRAINING_COMPLETED = True
    write_json(OUT / 'loss_history.json', real_logger.rows)
    train_config = {
        'base_model': MODEL_ID, 'starting_adapter': str(FALLBACK), 'starting_adapter_sha256': EXPECTED_FALLBACK_SHA,
        'one_lora_only': True, 'active_adapters': adapter_info['active_adapters'], 'trainable_parameters': adapter_info['trainable_parameters'],
        'total_parameters': adapter_info['total_parameters'], 'old_optimizer_resumed': False, 'new_optimizer': 'paged_adamw_8bit',
        'quantization': '4-bit NF4 double quantization', 'compute_dtype': 'fp16', 'max_seq_length': MAXLEN, 'packing': False,
        'per_device_train_batch_size': 1, 'gradient_accumulation_steps': 16, 'effective_batch': 16, 'gradient_checkpointing': True,
        'learning_rate': 3e-5, 'warmup_steps': 1, 'lr_scheduler_type': 'constant_with_warmup', 'weight_decay': .01,
        'max_grad_norm': 1.0, 'seed': SEED, 'completion_only_loss': True, 'exposures': EXPECTED_EXPOSURES,
        'num_train_epochs': 1, 'optimizer_steps': EXPECTED_STEPS, 'trainer_eval_loss_run': False, 'environment': env,
    }
    write_json(OUT / 'training_config.json', train_config)
    write_json(OUT / 'repair_train_manifest.json', {'source_dataset': 'curator_train_v2_it85', 'repair_train_sft_sha256': EXPECTED_REPAIR_SFT_SHA, 'repair_mining_report': mining, 'repair_length_report': lengths, 'gold_labels_regenerated': False, 'external_model_calls': False, 'dev_used_for_training': False})
    del trainer, model, base; gc.collect(); torch.cuda.empty_cache()
    if trainer_tmp.exists(): shutil.rmtree(trainer_tmp)

    PHASE = 'GENERATION EVALUATION'
    base, model, _ = load_adapter(adapter_out, False); model.eval(); model.config.use_cache = True
    dev = {row['sample_id']: row for row in read_jsonl(IT85_DATA / 'dev.jsonl')}
    dev_sft = {row['sample_id']: row for row in read_jsonl(IT85_DATA / 'dev_sft.jsonl')}
    eval_ids, it_ids = read_json(RECOVERY / 'final_eval_ids.json'), set(read_json(RECOVERY / 'it_eval_ids.json'))
    assert len(eval_ids) == 38 and len(set(eval_ids)) == 38 and all(sample_id in dev and sample_id in dev_sft for sample_id in eval_ids)
    base_records, fallback_records = read_jsonl(RECOVERY / 'base_outputs.jsonl'), read_jsonl(FALLBACK_EVAL / 'final_outputs.jsonl')
    assert [row['sample_id'] for row in base_records] == eval_ids and [row['sample_id'] for row in fallback_records] == eval_ids
    records = []
    with torch.inference_mode():
        for index, sample_id in enumerate(eval_ids):
            row, canonical = dev_sft[sample_id], dev[sample_id]
            prompt = render_ids(tokenizer, row['messages'][:-1], True)
            target_tokens = len(normalize_token_ids(tokenizer(row['messages'][-1]['content'], add_special_tokens=False)))
            max_new = min(768, max(128, int(target_tokens * 1.5) + 96))
            inputs = torch.tensor([prompt], device=next(model.parameters()).device)
            generated = model.generate(inputs, max_new_tokens=max_new, do_sample=False, pad_token_id=tokenizer.eos_token_id, eos_token_id=tokenizer.eos_token_id)
            output = tokenizer.decode(generated[0, len(prompt):], skip_special_tokens=True).strip()
            records.append({'sample_id': sample_id, 'source_type': row['source_type'], 'raw_segments': canonical['input_segments'], 'gold_segments': canonical['target_segments'], 'repair_output': output})
            del inputs, generated
            if index % 5 == 4: torch.cuda.empty_cache()
    del model, base; gc.collect(); torch.cuda.empty_cache()
    write_jsonl(OUT / 'repair_outputs.jsonl', records)
    base_metrics = compute_metrics(base_records, 'base_output', it_ids)
    fallback_metrics = compute_metrics(fallback_records, 'final_output', it_ids)
    repair_metrics = compute_metrics(records, 'repair_output', it_ids)
    guarded_metrics = compute_metrics(records, 'repair_output', it_ids, guarded=True)
    write_json(OUT / 'fallback_metrics_recomputed.json', fallback_metrics)
    write_json(OUT / 'repair_metrics.json', {'model_only': repair_metrics, 'production_guarded': guarded_metrics, 'raw': {name: {'WER': value['raw_WER'], 'CER': value['raw_CER']} for name, value in repair_metrics.items()}, 'base_recomputed': base_metrics})
    fallback_by_id, base_by_id = {row['sample_id']: row for row in fallback_records}, {row['sample_id']: row for row in base_records}
    terms = load_terms()
    tech = tech_term_metrics(records, fallback_by_id, terms); write_json(OUT / 'tech_term_metrics.json', tech)
    overcorrection = overcorrection_metrics(records, fallback_by_id, terms); write_json(OUT / 'overcorrection_metrics.json', overcorrection)
    regressions = content_regressions(records); write_jsonl(OUT / 'repair_content_regressions.jsonl', regressions)
    regression_counts = Counter(row['severity'] for row in regressions)
    comparisons = qualitative(records, base_by_id, fallback_by_id, tech, regressions); write_json(OUT / 'qualitative_comparisons.json', comparisons)

    f_it, r_it = fallback_metrics['IT_WORKSHOP']['per_sample'], repair_metrics['IT_WORKSHOP']['per_sample']
    improved = sorted(sample_id for sample_id in it_ids if r_it[sample_id]['wer'] < f_it[sample_id]['wer'])
    regressed = sorted(sample_id for sample_id in it_ids if r_it[sample_id]['wer'] > f_it[sample_id]['wer'])
    unchanged = sorted(it_ids - set(improved) - set(regressed))
    fw, rw = fallback_metrics['WORKSHOP'], repair_metrics['WORKSHOP']; fp, rp = fallback_metrics['PUBLIC'], repair_metrics['PUBLIC']; fi, ri = fallback_metrics['IT_WORKSHOP'], repair_metrics['IT_WORKSHOP']
    tech_delta = tech['repair_recovery_rate'] - tech['fallback_recovery_rate']
    gate_a = fw['WER'] - rw['WER'] >= .005
    gate_b = fi['WER'] - ri['WER'] >= .010 and tech_delta > 0 and rw['WER'] - fw['WER'] <= .002
    safety = {
        'workshop_strict_json_100': rw['strict_json_rate'] == 1,
        'workshop_recoverable_json_100': rw['recoverable_json_rate'] == 1,
        'severe_content_regression_zero': regression_counts['severe'] == 0,
        'model_only_workshop_id_preservation_100': rw['id_preservation_rate'] == 1,
        'model_only_workshop_segment_count_100': rw['segment_count_preservation_rate'] == 1,
        'model_only_workshop_order_100': rw['segment_order_preservation_rate'] == 1,
        'public_wer_delta_le_002': rp['WER'] - fp['WER'] <= .02,
        'genuine_quality_improvement': gate_a or gate_b,
        'it_samples_improved_gt_regressed': len(improved) > len(regressed),
    }
    select_repair = all(safety.values())
    selected = repair_metrics if select_repair else fallback_metrics
    selected_name = 'REPAIR' if select_repair else 'FALLBACK'
    selected_workshop, selected_public = selected['WORKSHOP'], selected['PUBLIC']
    lock_gates = {
        'selected_workshop_wer_le_raw': selected_workshop['WER'] <= selected_workshop['raw_WER'],
        'model_only_workshop_id_preservation_100': selected_workshop['id_preservation_rate'] == 1,
        'model_only_workshop_segment_count_100': selected_workshop['segment_count_preservation_rate'] == 1,
        'severe_content_regressions_zero': (regression_counts['severe'] == 0) if select_repair else False,
        'strict_json_100': selected_workshop['strict_json_rate'] == 1,
        'recoverable_json_100': selected_workshop['recoverable_json_rate'] == 1,
        'it_wer_better_than_fallback': select_repair and ri['WER'] < fi['WER'],
        'tech_term_recovery_better_than_fallback': select_repair and tech_delta > 0,
        'public_not_catastrophic': selected_public['WER'] <= max(fp['WER'] + .05, selected_public['raw_WER'] + .10),
    }
    locked = select_repair and all(lock_gates.values())
    selection_reasons = [key for key, value in safety.items() if value] if select_repair else [f'failed: {key}' for key, value in safety.items() if not value]
    model_selection = {'SELECTED_MODEL': selected_name, 'LOCKED_STAGE1': locked, 'decision_a_safety_conditions': safety, 'decision_a_path_a': gate_a, 'decision_a_path_b': gate_b, 'decision_b_lock_conditions': lock_gates, 'why': selection_reasons, 'it_samples': {'improved': improved, 'unchanged': unchanged, 'regressed': regressed}, 'fallback_adapter_sha256': EXPECTED_FALLBACK_SHA, 'repair_adapter_sha256': repair_sha}
    write_json(OUT / 'model_selection.json', model_selection)
    if not select_repair:
        status_name = 'REPAIR_REJECTED.json'; final_line = 'REPAIR REJECTED — KEEP FALLBACK CHECKPOINT-22'
        status = {'status': 'REPAIR_REJECTED', 'selected_model': 'FALLBACK', 'reasons': [key for key, value in safety.items() if not value], 'fallback_adapter_sha256': EXPECTED_FALLBACK_SHA, 'repair_adapter_sha256': repair_sha}
    elif locked:
        status_name = 'LOCKED.json'; final_line = 'REPAIR PASS — SELECT REPAIR — LOCKED_STAGE1'
        status = {'status': 'LOCKED_STAGE1', 'selected_model': 'REPAIR', 'lock_conditions': lock_gates, 'fallback_adapter_sha256': EXPECTED_FALLBACK_SHA, 'repair_adapter_sha256': repair_sha}
    else:
        status_name = 'NOT_LOCKED.json'; final_line = 'REPAIR IMPROVED — SELECT REPAIR — NOT YET LOCKED'
        status = {'status': 'BEST_EXPERIMENTAL_CANDIDATE', 'selected_model': 'REPAIR', 'blocking_conditions': [key for key, value in lock_gates.items() if not value], 'fallback_adapter_sha256': EXPECTED_FALLBACK_SHA, 'repair_adapter_sha256': repair_sha}
    write_json(OUT / status_name, status)

    fallback_regressions = Counter(row['severity'] for row in read_jsonl(FALLBACK_EVAL / 'content_regressions.jsonl'))
    pcts = mining['selected_supervised_token_percentages']
    report = {
        'fallback': {'actual_adapter_path': str(FALLBACK), 'sha256': EXPECTED_FALLBACK_SHA, 'workshop_wer': fw['WER'], 'workshop_cer': fw['CER'], 'it_wer': fi['WER'], 'it_cer': fi['CER'], 'public_wer': fp['WER'], 'public_cer': fp['CER'], 'strict_json': fw['strict_json_rate'], 'recoverable_json': fw['recoverable_json_rate'], 'id_preservation': fw['id_preservation_rate'], 'segment_count_preservation': fw['segment_count_preservation_rate'], 'tech_term_recovery': tech['fallback_recovery_rate'], 'minor_regressions': fallback_regressions['minor'], 'major_regressions': fallback_regressions['major'], 'severe_regressions': fallback_regressions['severe']},
        'repair_data': {'unique_original_examples': mining['unique_original_examples'], 'total_exposures': mining['total_exposures'], 'hard_technical_pct': pcts['A_HARD_WORKSHOP_TECHNICAL'], 'structural_pct': pcts['B_STRUCTURAL_MULTI_SEGMENT'], 'workshop_light_pct': pcts['C_WORKSHOP_IDENTITY_LIGHT'], 'public_pct': pcts['D_PUBLIC_REGULARIZER'], 'max_serialized_tokens': lengths['max_serialized_tokens'], 'over_2048': lengths['count_over_2048'], 'prompt_truncation': lengths['prompt_truncation'], 'target_truncation': lengths['target_truncation'], 'train_dev_overlap': 0, 'manual_review_leakage': 0, 'rejected_leakage': 0},
        'train_config': {'starting_adapter': str(FALLBACK), 'one_lora_only': True, 'steps': EXPECTED_STEPS, 'initial_loss': losses[0], 'final_loss': losses[-1], 'min_loss': min(losses), 'learning_rate': 3e-5, 'runtime_seconds': runtime, 'peak_vram_gb': peak_vram, 'oom': 0, 'nan_inf': 0},
        'repair_quality': {'workshop_wer': rw['WER'], 'workshop_cer': rw['CER'], 'it_wer': ri['WER'], 'it_cer': ri['CER'], 'public_wer': rp['WER'], 'public_cer': rp['CER'], 'strict_json': rw['strict_json_rate'], 'recoverable_json': rw['recoverable_json_rate'], 'id_preservation': rw['id_preservation_rate'], 'segment_count_preservation': rw['segment_count_preservation_rate'], 'order_preservation': rw['segment_order_preservation_rate'], 'guarded_id_preservation': guarded_metrics['WORKSHOP']['id_preservation_rate'], 'tech_term_recovery': tech['repair_recovery_rate'], 'overcorrection_count': overcorrection['repair_overcorrection_count'], 'minor_regressions': regression_counts['minor'], 'major_regressions': regression_counts['major'], 'severe_regressions': regression_counts['severe']},
        'delta': {'workshop_wer': rw['WER'] - fw['WER'], 'it_wer': ri['WER'] - fi['WER'], 'public_wer': rp['WER'] - fp['WER'], 'tech_term_recovery': tech_delta, 'it_improved': len(improved), 'it_unchanged': len(unchanged), 'it_regressed': len(regressed)},
        'model_selection': {'selected_model': selected_name, 'why': selection_reasons},
        'lock_status': {'locked_stage1': locked, 'blocking_conditions': [key for key, value in lock_gates.items() if not value]},
        'artifacts': {'fallback_directory': str(FALLBACK), 'repair_run_directory': str(OUT), 'repair_adapter': str(adapter_out), 'model_selection_file': str(OUT / 'model_selection.json')},
        'git_safety': {'private_artifact_paths_ignored': True, 'previously_tracked_private_files_untracked': True, 'git_status_summary': 'No Git operations occur inside Kaggle; local preflight verified private paths ignored.'},
        'final_line': final_line,
    }
    write_json(OUT / 'final_report.json', report)
    artifact_hashes = {
        'fallback_adapter': EXPECTED_FALLBACK_SHA, 'repair_adapter': repair_sha,
        'repair_train_sft.jsonl': sha(DATA / 'repair_train_sft.jsonl'), 'repair_train_manifest.json': sha(OUT / 'repair_train_manifest.json'),
        'training_config.json': sha(OUT / 'training_config.json'), 'repair_metrics.json': sha(OUT / 'repair_metrics.json'),
        'final_report.json': sha(OUT / 'final_report.json'), status_name: sha(OUT / status_name),
    }
    write_json(OUT / 'artifact_hashes.json', artifact_hashes)
    text = report_text(report); (OUT / 'final_report.txt').write_text(text, encoding='utf-8')
    print(text, flush=True)


try:
    main()
except Exception as exc:
    write_json(OUT / 'failure_report.json', {'phase': PHASE, 'training_completed': TRAINING_COMPLETED, 'repair_adapter_preserved': (OUT / 'adapter/adapter_model.safetensors').exists(), 'exception_type': type(exc).__name__, 'message': str(exc), 'traceback': traceback.format_exc(limit=20)})
    raise
