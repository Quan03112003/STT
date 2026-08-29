#!/usr/bin/env python3
"""Generate the Kaggle T4 notebook for Curator Government V1.

The training stack (4-bit NF4 + fp16 compute, LoRA r16/a32 on q,k,v,o, completion-only
masking via the prompt-prefix rule, paged_adamw_8bit, T4 assertion, offline bitsandbytes
wheel) is carried over unchanged from the IT85 checkpoint-22 and Repair V1 kernels. Only
the data, the starting adapter mode and the evaluation suite are new.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

_ap = argparse.ArgumentParser(description=__doc__)
_ap.add_argument("--experiment", default="curator_government_v1")
_ap.add_argument("--epochs", type=int, default=1)
_ap.add_argument("--learning-rate", type=float, default=1e-5)
_ap.add_argument("--selection-set", choices=("benchmark", "dev"), default="benchmark",
                 help="which frozen set drives the accept/reject decision in cell 17")
_ap.add_argument("--no-benchmark-inference", action="store_true",
                 help="never generate on the frozen Government benchmark; leakage assertions "
                      "still run because they compare IDs, not model output")
_A = _ap.parse_args()
EXPERIMENT, EPOCHS = _A.experiment, _A.epochs
LR, SELECTION_SET = _A.learning_rate, _A.selection_set
RUN_BENCH = not _A.no_benchmark_inference

REPO = Path(__file__).resolve().parents[1]
NB = REPO / f"Finetune/_archive/curator/tooling/notebooks/{EXPERIMENT}_t4.ipynb"

CELLS: list[tuple[str, str]] = []


def cell(title: str, code: str) -> None:
    code = (code.strip("\n").replace("__EXPERIMENT__", EXPERIMENT)
            .replace("__EPOCHS__", str(EPOCHS)).replace("__LR__", repr(LR))
            .replace("__SELECTION_SET__", repr(SELECTION_SET))
            .replace("__RUN_BENCH__", repr(RUN_BENCH)))
    CELLS.append((title, code))


# ------------------------------------------------------------------ 1
cell("1. Environment / imports", r'''
# === CELL 1: ENVIRONMENT / IMPORTS =========================================
# Offline: bitsandbytes comes from the attached deps dataset, Qwen from Kaggle model_sources.
import sys, subprocess
from pathlib import Path

WHEEL = next(Path('/kaggle/input').rglob('bitsandbytes-0.50.1-*.whl'))
subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '-q', str(WHEEL)], check=True)

import gc, hashlib, json, math, platform, random, re, shutil, time, traceback, unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping

import bitsandbytes, peft, torch, transformers
from peft import PeftModel, prepare_model_for_kbit_training
from torch.utils.data import Dataset
from transformers import (AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig,
                          Trainer, TrainerCallback, TrainingArguments)

SEED = 42
MODEL_ID = 'Qwen/Qwen2.5-7B-Instruct'
MAXLEN = 2048
EXPECTED_FALLBACK_SHA = '808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8'
REJECTED_REPAIR_SHA = '9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574'
GOV_MAX_NEW_TOKENS = 1280      # benchmark gold peaks at 857 assistant tokens
IT_MAX_NEW_TOKENS = 768        # identical to the IT85 evaluation, for comparability

OUT = Path('/kaggle/working/__EXPERIMENT__')
(OUT / 'adapter').mkdir(parents=True, exist_ok=True)
PHASE = 'BOOT'
TRAINING_COMPLETED = False

random.seed(SEED); torch.manual_seed(SEED); torch.cuda.manual_seed_all(SEED)

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read_json(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def read_jsonl(p): return [json.loads(l) for l in Path(p).read_text(encoding='utf-8').splitlines() if l.strip()]
def write_json(p, v): Path(p).write_text(json.dumps(v, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
def write_jsonl(p, rows): Path(p).write_text(''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows), encoding='utf-8')

assert torch.cuda.is_available()
GPU = torch.cuda.get_device_name(0)
assert 'T4' in GPU.upper(), GPU
ENV = {'Python': platform.python_version(), 'GPU': GPU,
       'VRAM_GB': torch.cuda.get_device_properties(0).total_memory / 2**30,
       'PyTorch': torch.__version__, 'CUDA': torch.version.cuda,
       'Transformers': transformers.__version__, 'PEFT': peft.__version__,
       'bitsandbytes': bitsandbytes.__version__,
       'tokenizers': __import__('tokenizers').__version__}
print(json.dumps(ENV, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 2
cell("2. Resolve Kaggle dataset paths", r'''
# === CELL 2: RESOLVE KAGGLE DATASET PATHS ==================================
# Resolved by FILENAME, not by directory layout, so the notebook runs unchanged whether
# Kaggle presents the input dataset flat or nested. Every basename in the package is unique.
PHASE = 'RESOLVE PATHS'
INPUT_ROOT = Path('/kaggle/input')

def F(name):
    hits = sorted(p for p in INPUT_ROOT.rglob(name) if p.is_file())
    assert hits, f'missing input file: {name}'
    return hits[0]

FALLBACK = next(p.parent for p in INPUT_ROOT.rglob('adapter_model.safetensors')
                if (p.parent / 'adapter_config.json').exists()
                and sha(p) == EXPECTED_FALLBACK_SHA)
MODEL_PATH = str(next(p.parent for p in INPUT_ROOT.rglob('config.json')
                      if 'qwen' in str(p).casefold() and (p.parent / 'tokenizer_config.json').exists()))
print(json.dumps({'fallback_dir': str(FALLBACK), 'model_path': MODEL_PATH,
                  'input_files': sorted(str(p.relative_to(INPUT_ROOT))
                                        for p in INPUT_ROOT.rglob('*')
                                        if p.is_file() and p.suffix in ('.json', '.jsonl'))[:40]},
                 indent=2), flush=True)
''')

# ------------------------------------------------------------------ 3
cell("3. Verify dataset hashes", r'''
# === CELL 3: VERIFY DATASET HASHES =========================================
PHASE = 'VERIFY DATA HASHES'
pkg_manifest = read_json(F('package_manifest.json'))
expected = {Path(k).name: v for k, v in pkg_manifest['sha256'].items()}
actual = {name: sha(F(name)) for name in expected}
mismatch = {k: {'expected': expected[k], 'actual': actual[k]} for k in expected if actual[k] != expected[k]}
assert not mismatch, mismatch
DATASET_HASHES = read_json(F('dataset_hashes.json'))
MIX = read_json(F('training_mix_manifest.json'))
AUDIT = read_json(F('dataset_audit.json'))
VIEWS = read_json(F('benchmark_views.json'))
PROV = read_json(F('source_provenance.json'))
assert MIX['CURATOR_GOVERNMENT_V1_DATA_READY'] and not any(MIX['hard_gates'].values())
assert not any(MIX['leakage_checks'].values())
print(f'{len(expected)} package files hash-verified; data ready = True', flush=True)
''')

# ------------------------------------------------------------------ 4
cell("4. Verify fallback adapter SHA", r'''
# === CELL 4: VERIFY FALLBACK ADAPTER SHA ===================================
PHASE = 'VERIFY FALLBACK ADAPTER'
fallback_sha = sha(FALLBACK / 'adapter_model.safetensors')
assert fallback_sha == EXPECTED_FALLBACK_SHA, {'actual': fallback_sha, 'expected': EXPECTED_FALLBACK_SHA}
assert fallback_sha != REJECTED_REPAIR_SHA, 'Repair V1 adapter must never be used'
fb_cfg = read_json(FALLBACK / 'adapter_config.json')
assert fb_cfg['peft_type'] == 'LORA' and fb_cfg['r'] == 16 and fb_cfg['lora_alpha'] == 32
assert abs(fb_cfg['lora_dropout'] - .05) < 1e-12 and fb_cfg['bias'] == 'none'
assert set(fb_cfg['target_modules']) == {'q_proj', 'k_proj', 'v_proj', 'o_proj'}
assert PROV['fallback_adapter']['adapter_model.safetensors'] == EXPECTED_FALLBACK_SHA
print(json.dumps({'fallback_adapter': str(FALLBACK), 'sha256': fallback_sha,
                  'matches_expected': True, 'is_repair_v1': False,
                  'lora': {k: fb_cfg[k] for k in ('r', 'lora_alpha', 'lora_dropout', 'bias')},
                  'target_modules': sorted(fb_cfg['target_modules'])}, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 5
cell("5. Dataset audit summary", r'''
# === CELL 5: DATASET AUDIT SUMMARY =========================================
PHASE = 'DATASET AUDIT'
train_sft = read_jsonl(F('train_sft.jsonl'))
dev_sft = read_jsonl(F('dev_government.jsonl'))
bench_sft = read_jsonl(F('government_benchmark_sft.jsonl'))
bench_canon = {r['sample_id']: r for r in read_jsonl(F('government_benchmark_canonical.jsonl'))}
dev_canon = {r['sample_id']: r for r in read_jsonl(F('dev_canonical.jsonl'))}
bench_pairs = read_jsonl(F('government_benchmark_v1.jsonl'))
legacy_dev = {r['sample_id']: r for r in read_jsonl(F('dev.jsonl'))}
legacy_dev_sft = {r['sample_id']: r for r in read_jsonl(F('dev_sft.jsonl'))}
LEGACY_EVAL_IDS = read_json(F('final_eval_ids.json'))
IT_EVAL_IDS = set(read_json(F('it_eval_ids.json')))
FALLBACK_LEGACY = {r['sample_id']: r for r in read_jsonl(F('final_outputs.jsonl'))}
RUN_BENCHMARK_INFERENCE = __RUN_BENCH__
PRIMARY_IDS = set(VIEWS['primary_example_ids'])
FULL_IDS = [r['sample_id'] for r in bench_sft]
# Benchmark rows are read ONLY so the leakage assertions below can compare IDs against
# the training set. When RUN_BENCHMARK_INFERENCE is False the model never sees them.
if not RUN_BENCHMARK_INFERENCE:
    print('BENCHMARK INFERENCE DISABLED - benchmark loaded for ID/leakage checks only')

assert len(train_sft) == MIX['TOTAL']['sft_examples']
assert [r['sample_id'] for r in read_jsonl(F('final_outputs.jsonl'))] == LEGACY_EVAL_IDS
assert set(FULL_IDS) == set(VIEWS['full_example_ids']) and PRIMARY_IDS < set(FULL_IDS)

print(json.dumps({
    'token_mix_percent': {k: v['token_percentage'] for k, v in MIX['by_source'].items()},
    'sft_examples': {k: v['sft_examples'] for k, v in MIX['by_source'].items()},
    'supervised_tokens': {k: v['supervised_assistant_tokens'] for k, v in MIX['by_source'].items()},
    'total_train_examples': len(train_sft),
    'dev_government_examples': len(dev_sft),
    'benchmark_full_examples': len(FULL_IDS), 'benchmark_primary_examples': len(PRIMARY_IDS),
    'benchmark_excluded_from_primary': sorted(set(FULL_IDS) - PRIMARY_IDS),
    'legacy_eval_samples': len(LEGACY_EVAL_IDS), 'it_focused_samples': len(IT_EVAL_IDS),
    'length_audit': MIX['length_audit'], 'hard_gates': MIX['hard_gates'],
    'segments_per_example': AUDIT['segments_per_example'],
}, ensure_ascii=False, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 6
cell("6. Load Qwen2.5-7B-Instruct (QLoRA)", r'''
# === CELL 6: LOAD BASE IN QLORA MODE =======================================
PHASE = 'LOAD BASE'
tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH)
tokenizer.pad_token = tokenizer.eos_token
tokenizer.padding_side = 'right'

def quant_config():
    return BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                              bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16)

def load_base(trainable):
    m = AutoModelForCausalLM.from_pretrained(MODEL_PATH, quantization_config=quant_config(),
                                             device_map='auto', torch_dtype=torch.float16)
    if trainable:
        m = prepare_model_for_kbit_training(m, use_gradient_checkpointing=True)
    return m

torch.cuda.reset_peak_memory_stats()
base = load_base(True)
print(f'base loaded | allocated {torch.cuda.memory_allocated()/2**30:.2f} GB', flush=True)
''')

# ------------------------------------------------------------------ 7
cell("7. Load fallback adapter as TRAINABLE", r'''
# === CELL 7: CONTINUE THE SAME LORA ========================================
# One adapter only: checkpoint-22 is loaded in place and trained further. The base is never
# merged, no fresh LoRA is initialised, and get_peft_model() is never called afterwards.
PHASE = 'LOAD FALLBACK ADAPTER (TRAINABLE)'
model = PeftModel.from_pretrained(base, str(FALLBACK), is_trainable=True)
model.config.use_cache = False
print('adapter loaded as trainable', flush=True)
''')

# ------------------------------------------------------------------ 8
cell("8. Verify exactly ONE PEFT adapter", r'''
# === CELL 8: VERIFY EXACTLY ONE PEFT ADAPTER ===============================
PHASE = 'VERIFY SINGLE ADAPTER'

def active_adapter_names(m):
    v = getattr(m, 'active_adapters', None)
    if callable(v): v = v()
    if v is None: v = getattr(m, 'active_adapter', None)
    if isinstance(v, str): v = [v]
    return list(v or [])

def validate_one_lora(m, trainable):
    configs = getattr(m, 'peft_config', {})
    active = active_adapter_names(m)
    assert len(configs) == 1, f'expected exactly one adapter, found {list(configs)}'
    assert len(active) == 1 and active[0] in configs, active
    cfg = configs[active[0]]
    assert str(cfg.peft_type).upper().endswith('LORA')
    assert cfg.r == 16 and cfg.lora_alpha == 32 and abs(cfg.lora_dropout - .05) < 1e-12
    assert set(cfg.target_modules) == {'q_proj', 'k_proj', 'v_proj', 'o_proj'} and cfg.bias == 'none'
    names = [n for n, p in m.named_parameters() if p.requires_grad]
    if trainable:
        assert names and all('lora_' in n for n in names), 'non-LoRA parameters are trainable'
    else:
        assert not names
    tr = sum(p.numel() for p in m.parameters() if p.requires_grad)
    tot = sum(p.numel() for p in m.parameters())
    info = {'base_model': MODEL_ID, 'starting_adapter': str(FALLBACK),
            'starting_adapter_sha256': EXPECTED_FALLBACK_SHA, 'active_adapters': active,
            'adapters_loaded': list(configs), 'exactly_one_lora': True,
            'trainable_parameters': tr, 'total_parameters': tot,
            'trainable_percentage': round(100 * tr / tot, 6)}
    print(json.dumps(info, indent=2), flush=True)
    return info

ADAPTER_INFO = validate_one_lora(model, True)
assert ADAPTER_INFO['trainable_parameters'] == 10092544, ADAPTER_INFO['trainable_parameters']
''')

# ------------------------------------------------------------------ 9
cell("9. Tokenization sanity check", r'''
# === CELL 9: TOKENIZATION + MASKING SANITY =================================
PHASE = 'TOKENIZATION SANITY'

def normalize_token_ids(v):
    if hasattr(v, 'ids'): v = v.ids
    elif isinstance(v, Mapping): v = v['input_ids']
    elif hasattr(v, 'input_ids'): v = v.input_ids
    if torch.is_tensor(v): v = v.detach().cpu().tolist()
    elif hasattr(v, 'tolist') and not isinstance(v, list): v = v.tolist()
    if v and isinstance(v[0], (list, tuple)):
        assert len(v) == 1
        v = v[0]
    return [int(x) for x in v]

def render_ids(messages, generation_prompt):
    rendered = tokenizer.apply_chat_template(messages, tokenize=False,
                                             add_generation_prompt=generation_prompt)
    return normalize_token_ids(tokenizer(rendered, add_special_tokens=False))

def encode_rows(rows):
    """Completion-only loss: labels are -100 across the full prompt prefix."""
    encoded, audit = [], []
    for row in rows:
        prompt_ids = render_ids(row['messages'][:-1], True)
        full_ids = render_ids(row['messages'], False)
        prefix_ok = full_ids[:len(prompt_ids)] == prompt_ids
        supervised = len(full_ids) - len(prompt_ids) if prefix_ok else 0
        audit.append({'sample_id': row['sample_id'], 'source_type': row['source_type'],
                      'serialized_tokens': len(full_ids), 'prompt_tokens': len(prompt_ids),
                      'assistant_supervised_tokens': supervised,
                      'prompt_supervised_tokens': 0 if prefix_ok else len(prompt_ids),
                      'prefix_ok': prefix_ok})
        assert prefix_ok, row['sample_id']
        assert supervised > 0, row['sample_id']
        assert len(full_ids) <= MAXLEN, (row['sample_id'], len(full_ids))
        encoded.append({'input_ids': full_ids, 'attention_mask': [1] * len(full_ids),
                        'labels': [-100] * len(prompt_ids) + full_ids[len(prompt_ids):]})
    return encoded, audit

ENCODED_TRAIN, MASKING = encode_rows(train_sft)
lengths = sorted(a['serialized_tokens'] for a in MASKING)
TOKEN_AUDIT = {
    'examples': len(MASKING), 'max_serialized_tokens': lengths[-1],
    'median': lengths[len(lengths) // 2], 'p95': lengths[int(.95 * (len(lengths) - 1))],
    'p99': lengths[int(.99 * (len(lengths) - 1))],
    'count_over_1024': sum(1 for x in lengths if x > 1024),
    'count_over_2048': sum(1 for x in lengths if x > 2048),
    'prompt_truncation': sum(1 for a in MASKING if a['serialized_tokens'] > MAXLEN),
    'target_truncation': sum(1 for a in MASKING if not a['prefix_ok'] or a['assistant_supervised_tokens'] <= 0),
    'prompt_supervised_failures': sum(1 for a in MASKING if a['prompt_supervised_tokens']),
    'supervised_tokens_by_source': dict(Counter()),
}
for a in MASKING:
    TOKEN_AUDIT['supervised_tokens_by_source'][a['source_type']] = \
        TOKEN_AUDIT['supervised_tokens_by_source'].get(a['source_type'], 0) + a['assistant_supervised_tokens']
assert TOKEN_AUDIT['target_truncation'] == 0, 'target truncation is a hard stop'
assert TOKEN_AUDIT['count_over_2048'] == 0 and TOKEN_AUDIT['prompt_supervised_failures'] == 0
write_json(OUT / 'masking_report.json', MASKING)
print(json.dumps(TOKEN_AUDIT, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 10a: shared eval machinery
cell("10. Pre-training fallback evaluation", r'''
# === CELL 10: PRE-TRAINING FALLBACK EVALUATION =============================
# The adapter weights at this point ARE checkpoint-22 - no optimizer step has run - so this
# measures the immutable fallback. Proven by the step counter and the on-disk SHA.
PHASE = 'FALLBACK EVALUATION'
assert not TRAINING_COMPLETED and sha(FALLBACK / 'adapter_model.safetensors') == EXPECTED_FALLBACK_SHA

# ---------- deterministic text tools (identical to the Stage-B/C repo implementation) -------
DIG = {'không': 0, 'một': 1, 'hai': 2, 'ba': 3, 'bốn': 4, 'năm': 5, 'sáu': 6, 'bảy': 7, 'bẩy': 7, 'chín': 9, 'tám': 8}
TENS_UNIT = {'mốt': 1, 'lăm': 5, 'nhăm': 5, 'tư': 4}
BIG = {'nghìn': 1000, 'ngàn': 1000, 'triệu': 10**6, 'tỷ': 10**9, 'tỉ': 10**9}
ZERO_FILL = {'linh', 'lẻ'}
SCALE_AFTER_NAM = set(BIG) | {'trăm'}
ROMAN_CTX = {'khóa', 'kỳ', 'thứ', 'chương', 'điều', 'phần', 'mục', 'đại', 'hội', 'nhiệm', 'quý', 'vòng', 'lần', 'cấp', 'tập', 'khoản', 'loại', 'nhóm'}
_RVAL = {'i': 1, 'v': 5, 'x': 10, 'l': 50, 'c': 100, 'd': 500, 'm': 1000}
_TOK = re.compile(r'\w+|%', re.UNICODE)

def _roman(tok):
    # Only ever called when the previous token is in ROMAN_CTX, so a single character
    # ("quý I", "cấp II") is unambiguous here.
    if not re.fullmatch(r'[ivxlcdm]{1,8}', tok): return None
    total = prev = 0
    for ch in reversed(tok):
        v = _RVAL[ch]; total = total - v if v < prev else total + v; prev = max(prev, v)
    return total or None

def _is_start(tok, prev, nxt):
    if tok.isdigit() or tok == 'mười': return True
    if tok == 'năm': return nxt in SCALE_AFTER_NAM or nxt == 'mươi' or prev in ('phẩy', 'chấm')
    return tok in DIG

def _is_cont(tok, prev, nxt):
    if tok.isdigit(): return prev in BIG or prev == 'trăm'
    if tok in ('mươi', 'trăm') or tok in BIG: return True
    if tok == 'mười': return prev in BIG or prev in ZERO_FILL or prev == 'trăm'
    if tok in ZERO_FILL: return prev == 'trăm' or prev in BIG
    if tok in TENS_UNIT: return prev in ('mươi', 'mười')
    if tok == 'năm': return nxt in SCALE_AFTER_NAM
    return tok in DIG

def _parse(tokens):
    total = seg = 0; num = None
    for t in tokens:
        if t in TENS_UNIT and num is None and seg % 100 != 0: num = TENS_UNIT[t]
        elif t in DIG or t.isdigit():
            if num is not None: return None
            num = DIG[t] if t in DIG else int(t)
        elif t == 'mười':
            if num is not None: return None
            seg += 10
        elif t == 'mươi': seg += (num or 0) * 10; num = None
        elif t == 'trăm': seg += (num or 0) * 100; num = None
        elif t in ZERO_FILL: num = None
        elif t in BIG:
            v = seg + (num or 0)
            if v == 0:
                if total == 0: return None
                total *= BIG[t]
            else: total += v * BIG[t]
            seg, num = 0, None
        elif t in TENS_UNIT: num = TENS_UNIT[t]
        else: return None
    return total + seg + (num or 0)

def numeralize(text):
    toks = _TOK.findall(text); out = []; i = 0; n = len(toks)
    while i < n:
        nxt = toks[i + 1] if i + 1 < n else None
        prev = toks[i - 1] if i else None
        if prev in ROMAN_CTX:
            rv = _roman(toks[i])
            if rv is not None: out.append(str(rv)); i += 1; continue
        if not _is_start(toks[i], prev, nxt): out.append(toks[i]); i += 1; continue
        j = i + 1
        while j < n and _is_cont(toks[j], toks[j - 1], toks[j + 1] if j + 1 < n else None): j += 1
        while j > i:
            val = _parse(toks[i:j])
            if val is not None: break
            j -= 1
        if j == i: out.append(toks[i]); i += 1
        else: out.append(str(val)); i = j
    return ' '.join(out)

def canon(text):
    t = unicodedata.normalize('NFC', text or '').casefold()
    t = re.sub(r'(?<=\d)[.](?=\d{3}\b)', '', t)
    t = re.sub(r'(?<=\d),(?=\d)', '.', t)
    t = re.sub(r'(?<=\d)\s*%', ' % ', t)
    t = t.replace('phần trăm', ' % ')
    t = re.sub(r'[^\w\s%.]', ' ', t)
    t = re.sub(r'(?<!\d)\.(?!\d)', ' ', t)
    t = numeralize(re.sub(r'\s+', ' ', t).strip())
    t = re.sub(r'(\d+)\s+(?:phẩy|chấm)\s+(\d+)', r'\1.\2', t)
    return re.sub(r'\s+', ' ', t).strip()

def norm_text(v): return re.sub(r'[^\w]+', ' ', str(v).casefold(), flags=re.UNICODE).strip()

def distance(a, b):
    row = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        nxt = [i] + [0] * len(b)
        for j, right in enumerate(b, 1):
            nxt[j] = min(nxt[j - 1] + 1, row[j] + 1, row[j - 1] + (left != right))
        row = nxt
    return row[-1]

def rate(refs, hyps, chars=False):
    split = list if chars else str.split
    return sum(distance(split(norm_text(r)), split(norm_text(h))) for r, h in zip(refs, hyps)) / \
           max(1, sum(len(split(norm_text(r))) for r in refs))

def parse_output(text):
    stripped = str(text).strip(); candidates = [(stripped, True)]
    fenced = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', stripped, re.S | re.I)
    if fenced: candidates.append((fenced.group(1), False))
    l, r = stripped.find('{'), stripped.rfind('}')
    if 0 <= l < r: candidates.append((stripped[l:r + 1], l == 0 and r == len(stripped) - 1))
    for cand, direct in candidates:
        try:
            obj = json.loads(cand); segs = obj.get('segments') if isinstance(obj, dict) else None
            if isinstance(segs, list): return obj, segs, direct
        except Exception: pass
    return None, [], False

def joined(segments): return ' '.join(str(s.get('text', '')) for s in segments).strip()

def structure_flags(predicted, gold):
    actual = [s.get('id') for s in predicted]; expected = [s['id'] for s in gold]
    return {'segment_count_match': len(predicted) == len(gold),
            'segment_id_match': sorted(map(str, actual)) == sorted(map(str, expected)),
            'segment_order_match': actual == expected}

@torch.inference_mode()
def generate(m, messages, max_new_tokens):
    rendered = tokenizer.apply_chat_template(messages[:-1], tokenize=False, add_generation_prompt=True)
    prompt = normalize_token_ids(tokenizer(rendered, add_special_tokens=False))
    tensor = torch.tensor([prompt], device=next(m.parameters()).device)
    out = m.generate(tensor, max_new_tokens=max_new_tokens, do_sample=False,
                     pad_token_id=tokenizer.eos_token_id)
    return tokenizer.decode(out[0, len(prompt):], skip_special_tokens=True).strip()

def run_government(m, key):
    records = []
    for row in bench_sft:
        canon_row = bench_canon[row['sample_id']]
        records.append({'sample_id': row['sample_id'], 'source_type': 'government',
                        'source_event_id': canon_row['source_event_id'],
                        'government_sample_ids': canon_row['government_sample_ids'],
                        'coverage_flags': canon_row['coverage_flags'],
                        'raw_segments': canon_row['input_segments'],
                        'gold_segments': canon_row['target_segments'],
                        key: generate(m, row['messages'], GOV_MAX_NEW_TOKENS)})
    return records

def run_dev(m, key):
    """Government DEV - the primary iteration signal. Never trained on."""
    records = []
    for row in dev_sft:
        c = dev_canon[row['sample_id']]
        records.append({'sample_id': row['sample_id'], 'source_type': 'government_dev',
                        'source_event_id': c['source_event_id'],
                        'government_sample_ids': c['government_sample_ids'],
                        'raw_segments': c['input_segments'], 'gold_segments': c['target_segments'],
                        key: generate(m, row['messages'], GOV_MAX_NEW_TOKENS)})
    return records


def run_legacy(m, key):
    records = []
    for sample_id in LEGACY_EVAL_IDS:
        item = legacy_dev[sample_id]
        records.append({'sample_id': sample_id, 'source_type': item['source_type'],
                        'raw_segments': item['input_segments'], 'gold_segments': item['target_segments'],
                        key: generate(m, legacy_dev_sft[sample_id]['messages'], IT_MAX_NEW_TOKENS)})
    return records

def metrics(records, key, subsets, guarded=False):
    groups = {}
    for name, rows in subsets:
        refs, raws, hyps = [], [], []
        strict = recoverable = 0
        count_ok = id_ok = order_ok = 0
        samples = {}
        for row in rows:
            obj, predicted, direct = parse_output(row[key]); gold = row['gold_segments']
            flags = structure_flags(predicted, gold)
            strict += bool(obj) and direct; recoverable += bool(obj)
            if guarded and not all(flags.values()):
                predicted = row['raw_segments']; flags = structure_flags(predicted, gold)
            count_ok += flags['segment_count_match']; id_ok += flags['segment_id_match']
            order_ok += flags['segment_order_match']
            ref, raw, hyp = joined(gold), joined(row['raw_segments']), joined(predicted)
            refs.append(ref); raws.append(raw); hyps.append(hyp)
            samples[row['sample_id']] = {'raw_wer': rate([ref], [raw]), 'wer': rate([ref], [hyp]),
                                         'cer': rate([ref], [hyp], True), **flags}
        n = max(1, len(rows))
        groups[name] = {'count': len(rows), 'WER': rate(refs, hyps), 'CER': rate(refs, hyps, True),
                        'raw_WER': rate(refs, raws), 'raw_CER': rate(refs, raws, True),
                        'strict_json_rate': strict / n, 'recoverable_json_rate': recoverable / n,
                        'segment_count_match_rate': count_ok / n, 'segment_id_match_rate': id_ok / n,
                        'segment_order_match_rate': order_ok / n,
                        'structural_correct_rate': min(count_ok, id_ok, order_ok) / n,
                        'per_sample': samples}
    return groups

def gov_subsets(records):
    return [('PRIMARY', [r for r in records if r['sample_id'] in PRIMARY_IDS]),
            ('FULL', records)]

def legacy_subsets(records):
    return [('ALL', records),
            ('WORKSHOP', [r for r in records if r['source_type'] == 'workshop']),
            ('PUBLIC', [r for r in records if r['source_type'] == 'public']),
            ('IT_WORKSHOP', [r for r in records if r['sample_id'] in IT_EVAL_IDS])]

# ---------- smoke: one forward/generation must succeed before anything trains ---------------
model.eval(); model.config.use_cache = True
_smoke_row = bench_sft[0] if RUN_BENCHMARK_INFERENCE else dev_sft[0]
smoke_text = generate(model, _smoke_row['messages'], 256)
smoke_obj, smoke_segments, _ = parse_output(smoke_text)
SMOKE = {'sample_id': _smoke_row['sample_id'], 'generated_chars': len(smoke_text),
         'json_recovered': bool(smoke_obj), 'segments_returned': len(smoke_segments)}
assert len(smoke_text) > 0, 'generation smoke failed'
print(json.dumps(SMOKE, ensure_ascii=False, indent=2), flush=True)

t0 = time.time()
if RUN_BENCHMARK_INFERENCE:
    FALLBACK_GOV_RECORDS = run_government(model, 'fallback_output')
    FALLBACK_GOV = metrics(FALLBACK_GOV_RECORDS, 'fallback_output', gov_subsets(FALLBACK_GOV_RECORDS))
    FALLBACK_GOV_GUARDED = metrics(FALLBACK_GOV_RECORDS, 'fallback_output',
                                   gov_subsets(FALLBACK_GOV_RECORDS), guarded=True)
else:
    FALLBACK_GOV_RECORDS, FALLBACK_GOV, FALLBACK_GOV_GUARDED = [], None, None
FALLBACK_DEV_RECORDS = run_dev(model, 'fallback_output')
FALLBACK_DEV = metrics(FALLBACK_DEV_RECORDS, 'fallback_output', [('DEV', FALLBACK_DEV_RECORDS)])
FALLBACK_LEGACY_RECORDS = run_legacy(model, 'fallback_output')
FALLBACK_LEG = metrics(FALLBACK_LEGACY_RECORDS, 'fallback_output', legacy_subsets(FALLBACK_LEGACY_RECORDS))
print(f'fallback evaluation done in {(time.time()-t0)/60:.1f} min', flush=True)

# Cross-check against the stored checkpoint-22 outputs from the original IT85 eval run.
stored_match = sum(FALLBACK_LEGACY[r['sample_id']]['final_output'] == r['fallback_output']
                   for r in FALLBACK_LEGACY_RECORDS)
FALLBACK_METRICS = {
    'note': 'Fallback = IT85 checkpoint-22, evaluated in-place before any optimizer step.',
    'fallback_adapter_sha256': EXPECTED_FALLBACK_SHA,
    'A0_government_dev': {k: v for k, v in FALLBACK_DEV['DEV'].items() if k != 'per_sample'},
    'A_government_benchmark_primary': ({k: v for k, v in FALLBACK_GOV['PRIMARY'].items() if k != 'per_sample'}
                                       if RUN_BENCHMARK_INFERENCE else 'NOT_EVALUATED'),
    'B_government_benchmark_full': ({k: v for k, v in FALLBACK_GOV['FULL'].items() if k != 'per_sample'}
                                    if RUN_BENCHMARK_INFERENCE else 'NOT_EVALUATED'),
    'C_legacy_it_eval': {g: {k: v for k, v in FALLBACK_LEG[g].items() if k != 'per_sample'}
                         for g in ('ALL', 'WORKSHOP', 'IT_WORKSHOP')},
    'D_public_eval': {k: v for k, v in FALLBACK_LEG['PUBLIC'].items() if k != 'per_sample'},
    'government_guarded': ({g: {k: v for k, v in FALLBACK_GOV_GUARDED[g].items() if k != 'per_sample'}
                            for g in ('PRIMARY', 'FULL')} if RUN_BENCHMARK_INFERENCE else 'NOT_EVALUATED'),
    'stored_it85_outputs_reproduced': f'{stored_match}/{len(FALLBACK_LEGACY_RECORDS)}',
    'stored_it85_metrics': read_json(F('final_metrics.json'))['ALL'] | {'per_sample': None},
    'per_sample': {'government': FALLBACK_GOV['FULL']['per_sample'] if RUN_BENCHMARK_INFERENCE else None,
                   'dev': FALLBACK_DEV['DEV']['per_sample'],
                   'legacy': FALLBACK_LEG['ALL']['per_sample']},
}
write_json(OUT / 'fallback_metrics.json', FALLBACK_METRICS)
write_jsonl(OUT / 'fallback_outputs.jsonl',
            list(FALLBACK_GOV_RECORDS) + FALLBACK_DEV_RECORDS + FALLBACK_LEGACY_RECORDS)
print(json.dumps({k: v for k, v in FALLBACK_METRICS.items() if k != 'per_sample'},
                 ensure_ascii=False, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 11
cell("11. Training", r'''
# === CELL 11: TRAINING =====================================================
PHASE = 'PRE-TRAIN GATES'
PRE_TRAIN_GATES = {
    'data_hashes_valid': True,
    'fallback_sha_valid': sha(FALLBACK / 'adapter_model.safetensors') == EXPECTED_FALLBACK_SHA,
    'zero_leakage': not any(MIX['leakage_checks'].values()) and not any(MIX['hard_gates'].values()),
    'zero_target_truncation': TOKEN_AUDIT['target_truncation'] == 0,
    'one_peft_adapter': ADAPTER_INFO['exactly_one_lora'],
    'generation_smoke_ok': SMOKE['generated_chars'] > 0,
}
failed = [k for k, v in PRE_TRAIN_GATES.items() if not v]
if failed:
    write_json(OUT / 'PRETRAIN_GATE_FAILED.json', {'failed': failed, 'gates': PRE_TRAIN_GATES})
    raise RuntimeError(f'pre-training gate failed: {failed}')
print(json.dumps(PRE_TRAIN_GATES, indent=2), flush=True)

PHASE = 'TRAIN'
class EncodedDataset(Dataset):
    def __init__(self, rows): self.rows = rows
    def __len__(self): return len(self.rows)
    def __getitem__(self, i): return self.rows[i]

class Collator:
    def __init__(self, pad): self.pad = pad
    def __call__(self, features):
        longest = max(len(f['input_ids']) for f in features)
        batch = {'input_ids': [], 'attention_mask': [], 'labels': []}
        for f in features:
            k = longest - len(f['input_ids'])
            batch['input_ids'].append(f['input_ids'] + [self.pad] * k)
            batch['attention_mask'].append(f['attention_mask'] + [0] * k)
            batch['labels'].append(f['labels'] + [-100] * k)
        return {k: torch.tensor(v, dtype=torch.long) for k, v in batch.items()}

class StepLogger(TrainerCallback):
    def __init__(self): self.rows = []
    def on_log(self, args, state, control, logs=None, **kwargs):
        logs = logs or {}
        if 'loss' not in logs: return
        self.rows.append({'step': int(state.global_step), 'loss': float(logs['loss']),
                          'learning_rate': float(logs.get('learning_rate', 0)),
                          'grad_norm': float(logs.get('grad_norm', 0)),
                          'gpu_allocated_gb': torch.cuda.memory_allocated() / 2**30,
                          'gpu_reserved_gb': torch.cuda.memory_reserved() / 2**30})

TRAIN_CONFIG = dict(per_device_train_batch_size=1, gradient_accumulation_steps=16,
                    gradient_checkpointing=True, learning_rate=__LR__, warmup_ratio=.03,
                    lr_scheduler_type='constant_with_warmup', optim='paged_adamw_8bit',
                    weight_decay=.01, max_grad_norm=1.0, num_train_epochs=__EPOCHS__, logging_steps=1,
                    report_to='none', seed=SEED, data_seed=SEED, fp16=True, bf16=False,
                    remove_unused_columns=False, save_strategy='epoch', save_total_limit=1,
                    dataloader_num_workers=0)

model.train(); model.config.use_cache = False
torch.cuda.reset_peak_memory_stats()
logger = StepLogger()
EXPECTED_STEPS = math.ceil(len(ENCODED_TRAIN) / 16) * __EPOCHS__
trainer = Trainer(model=model, args=TrainingArguments(output_dir=str(OUT / '_checkpoints'),
                                                      **TRAIN_CONFIG),
                  train_dataset=EncodedDataset(ENCODED_TRAIN),
                  data_collator=Collator(tokenizer.pad_token_id), callbacks=[logger])
started = time.time()
trainer.train()
RUNTIME = time.time() - started
LOSSES = [r['loss'] for r in logger.rows]
assert LOSSES and all(math.isfinite(v) for v in LOSSES), 'non-finite loss'
assert trainer.state.global_step == EXPECTED_STEPS, (trainer.state.global_step, EXPECTED_STEPS)
TRAINING_COMPLETED = True
PEAK_VRAM = torch.cuda.max_memory_allocated() / 2**30
write_json(OUT / 'loss_history.json', logger.rows)
print(json.dumps({'steps': trainer.state.global_step, 'expected_steps': EXPECTED_STEPS,
                  'initial_loss': LOSSES[0], 'final_loss': LOSSES[-1], 'min_loss': min(LOSSES),
                  'runtime_minutes': RUNTIME / 60, 'peak_vram_gb': PEAK_VRAM}, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 12
cell("12. Save adapter", r'''
# === CELL 12: SAVE ADAPTER =================================================
PHASE = 'SAVE ADAPTER'
ADAPTER_OUT = OUT / 'adapter'
model.save_pretrained(str(ADAPTER_OUT), safe_serialization=True)
tokenizer.save_pretrained(str(ADAPTER_OUT))
NEW_ADAPTER_SHA = sha(ADAPTER_OUT / 'adapter_model.safetensors')
assert NEW_ADAPTER_SHA != EXPECTED_FALLBACK_SHA, 'adapter unchanged - training had no effect'
assert NEW_ADAPTER_SHA != REJECTED_REPAIR_SHA
assert sha(FALLBACK / 'adapter_model.safetensors') == EXPECTED_FALLBACK_SHA, 'fallback was mutated'
TRAINING_CONFIG_JSON = {
    'base_model': MODEL_ID, 'starting_adapter': str(FALLBACK),
    'starting_adapter_sha256': EXPECTED_FALLBACK_SHA, 'new_adapter_sha256': NEW_ADAPTER_SHA,
    'repair_v1_used': False, 'second_lora_created': False, 'adapter_merged_into_base': False,
    'one_lora_only': True, 'old_optimizer_resumed': False,
    'quantization': '4-bit NF4 double quantization', 'compute_dtype': 'fp16',
    'max_seq_length': MAXLEN, 'packing': False, 'completion_only_loss': True,
    'effective_batch': 16, 'expected_steps': EXPECTED_STEPS,
    'actual_steps': int(trainer.state.global_step), 'train_examples': len(ENCODED_TRAIN),
    'supervised_assistant_tokens': sum(a['assistant_supervised_tokens'] for a in MASKING),
    'runtime_seconds': RUNTIME, 'peak_vram_gb': PEAK_VRAM,
    'adapter_info': ADAPTER_INFO, 'environment': ENV,
    **{k: (v if not callable(v) else str(v)) for k, v in TRAIN_CONFIG.items()},
}
write_json(OUT / 'training_config.json', TRAINING_CONFIG_JSON)
shutil.copy2(F('training_mix_manifest.json'), OUT / 'training_mix_manifest.json')
del trainer
gc.collect(); torch.cuda.empty_cache()
print(json.dumps({'adapter': str(ADAPTER_OUT), 'sha256': NEW_ADAPTER_SHA,
                  'fallback_intact': True}, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 13
cell("13. Post-training Government evaluation", r'''
# === CELL 13: POST-TRAINING GOVERNMENT EVALUATION ==========================
PHASE = 'GOVERNMENT EVALUATION'
model.eval(); model.config.use_cache = True
if RUN_BENCHMARK_INFERENCE:
    NEW_GOV_RECORDS = run_government(model, 'new_output')
    NEW_GOV = metrics(NEW_GOV_RECORDS, 'new_output', gov_subsets(NEW_GOV_RECORDS))
    NEW_GOV_GUARDED = metrics(NEW_GOV_RECORDS, 'new_output', gov_subsets(NEW_GOV_RECORDS), guarded=True)
else:
    NEW_GOV_RECORDS, NEW_GOV, NEW_GOV_GUARDED = [], None, None

def strip(g): return {k: v for k, v in g.items() if k != 'per_sample'}
def delta(new, old, keys=('WER', 'CER')):
    return {k: {'fallback': old[k], 'new': new[k], 'absolute': new[k] - old[k],
                'relative': (new[k] - old[k]) / old[k] if old[k] else None} for k in keys}

GOVERNMENT_METRICS = ({
    'headline_view': 'PRIMARY (excludes coverage_flag == RAW_COVERAGE_INSERTION)',
    'primary_excluded_examples': sorted(set(FULL_IDS) - PRIMARY_IDS),
    'PRIMARY': {'fallback': strip(FALLBACK_GOV['PRIMARY']), 'new': strip(NEW_GOV['PRIMARY']),
                'delta': delta(NEW_GOV['PRIMARY'], FALLBACK_GOV['PRIMARY'])},
    'FULL': {'fallback': strip(FALLBACK_GOV['FULL']), 'new': strip(NEW_GOV['FULL']),
             'delta': delta(NEW_GOV['FULL'], FALLBACK_GOV['FULL'])},
    'guarded': {'fallback': strip(FALLBACK_GOV_GUARDED['PRIMARY']),
                'new': strip(NEW_GOV_GUARDED['PRIMARY'])},
    'per_sample': {'fallback': FALLBACK_GOV['FULL']['per_sample'],
                   'new': NEW_GOV['FULL']['per_sample']},
} if RUN_BENCHMARK_INFERENCE else {
    'status': 'NOT_EVALUATED',
    'reason': 'LR probe: the frozen Government benchmark is never run (spec S1/S9/S15). '
              'No benchmark prediction was generated by this kernel.',
    'benchmark_examples_loaded_for_leakage_checks_only': len(FULL_IDS),
})
write_json(OUT / 'government_metrics.json', GOVERNMENT_METRICS)

NEW_DEV_RECORDS = run_dev(model, 'new_output')
NEW_DEV = metrics(NEW_DEV_RECORDS, 'new_output', [('DEV', NEW_DEV_RECORDS)])
GOVERNMENT_DEV_METRICS = {
    'role': 'PRIMARY iteration signal (spec S5); never trained on, never benchmark-derived',
    'examples': NEW_DEV['DEV']['count'], 'source_pairs': MIX['dev_government']['source_pairs'],
    'fallback': strip(FALLBACK_DEV['DEV']), 'new': strip(NEW_DEV['DEV']),
    'delta': delta(NEW_DEV['DEV'], FALLBACK_DEV['DEV']),
    'per_sample': {'fallback': FALLBACK_DEV['DEV']['per_sample'],
                   'new': NEW_DEV['DEV']['per_sample']},
}
write_json(OUT / 'government_dev_metrics.json', GOVERNMENT_DEV_METRICS)
write_jsonl(OUT / 'government_dev_outputs.jsonl', NEW_DEV_RECORDS)
print(json.dumps({k: v for k, v in GOVERNMENT_DEV_METRICS.items() if k != 'per_sample'},
                 ensure_ascii=False, indent=2), flush=True)
if RUN_BENCHMARK_INFERENCE:
    write_jsonl(OUT / 'government_outputs.jsonl', NEW_GOV_RECORDS)
print(json.dumps({k: v for k, v in GOVERNMENT_METRICS.items() if k != 'per_sample'},
                 ensure_ascii=False, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 14 + 15
cell("14. Legacy IT evaluation", r'''
# === CELL 14: LEGACY IT REGRESSION CHECK ===================================
# Same immutable evaluation samples that scored checkpoint-22 - not regenerated, not resampled.
PHASE = 'LEGACY IT EVALUATION'
NEW_LEGACY_RECORDS = run_legacy(model, 'new_output')
NEW_LEG = metrics(NEW_LEGACY_RECORDS, 'new_output', legacy_subsets(NEW_LEGACY_RECORDS))

fb_ps = FALLBACK_LEG['IT_WORKSHOP']['per_sample']; nw_ps = NEW_LEG['IT_WORKSHOP']['per_sample']
it_improved = sum(nw_ps[k]['wer'] < fb_ps[k]['wer'] for k in nw_ps)
it_regressed = sum(nw_ps[k]['wer'] > fb_ps[k]['wer'] for k in nw_ps)
IT_METRICS = {
    'eval_set': 'immutable IT85 held-out ids (final_eval_ids.json)',
    'samples': len(LEGACY_EVAL_IDS),
    'WORKSHOP': {'fallback': strip(FALLBACK_LEG['WORKSHOP']), 'new': strip(NEW_LEG['WORKSHOP']),
                 'delta': delta(NEW_LEG['WORKSHOP'], FALLBACK_LEG['WORKSHOP'])},
    'IT_WORKSHOP': {'fallback': strip(FALLBACK_LEG['IT_WORKSHOP']), 'new': strip(NEW_LEG['IT_WORKSHOP']),
                    'delta': delta(NEW_LEG['IT_WORKSHOP'], FALLBACK_LEG['IT_WORKSHOP'])},
    'per_sample_direction': {'improved': it_improved, 'regressed': it_regressed,
                             'unchanged': len(nw_ps) - it_improved - it_regressed},
    'per_sample': {'fallback': fb_ps, 'new': nw_ps},
}
write_json(OUT / 'it_metrics.json', IT_METRICS)
write_jsonl(OUT / 'legacy_outputs.jsonl', NEW_LEGACY_RECORDS)
print(json.dumps({k: v for k, v in IT_METRICS.items() if k != 'per_sample'}, ensure_ascii=False, indent=2), flush=True)
''')

cell("15. Public evaluation", r'''
# === CELL 15: PUBLIC REGRESSION CHECK ======================================
PHASE = 'PUBLIC EVALUATION'
PUBLIC_METRICS = {
    'eval_set': 'fixed public subset of the IT85 held-out ids (never trained on)',
    'samples': FALLBACK_LEG['PUBLIC']['count'],
    'fallback': strip(FALLBACK_LEG['PUBLIC']), 'new': strip(NEW_LEG['PUBLIC']),
    'delta': delta(NEW_LEG['PUBLIC'], FALLBACK_LEG['PUBLIC']),
    'per_sample': {'fallback': FALLBACK_LEG['PUBLIC']['per_sample'],
                   'new': NEW_LEG['PUBLIC']['per_sample']},
}
write_json(OUT / 'public_metrics.json', PUBLIC_METRICS)
print(json.dumps({k: v for k, v in PUBLIC_METRICS.items() if k != 'per_sample'}, ensure_ascii=False, indent=2), flush=True)
''')


# ------------------------------------------------------------------ 16
cell("16. Structural + content-regression audit", r'''
# === CELL 16: STRUCTURAL METRICS (HARD GATE) + HALLUCINATION AUDIT =========
PHASE = 'STRUCTURAL + CONTENT AUDIT'

DOC_CODE = re.compile(r'\b\d+\s*/\s*[A-ZĐ][\w\-]*(?:\s*-\s*[A-ZĐ]+)?\b')
CAPTOK = re.compile(r'\b[A-ZĐÂÊÔƠƯĂÁÀẢÃẠÉÈẺẼẸÍÌỈĨỊÓÒỎÕỌÚÙỦŨỤÝỲỶỸỴ]'
                    r'[\wàáảãạăâđèéẻẽẹêìíỉĩịòóỏõọôơùúủũụưỳýỷỹỵ]+')
ENTITY_LEX = ['ủy ban nhân dân', 'hội đồng nhân dân', 'ủy ban thường vụ quốc hội', 'chính phủ',
              'quốc hội', 'bộ chính trị', 'ban chấp hành trung ương', 'mặt trận tổ quốc',
              'kiểm toán nhà nước', 'tòa án nhân dân', 'viện kiểm sát nhân dân',
              'chủ tịch quốc hội', 'thủ tướng', 'phó thủ tướng', 'tổng bí thư', 'bộ trưởng',
              'chủ tịch nước', 'phó chủ tịch quốc hội', 'chánh án', 'viện trưởng',
              'nghị định', 'nghị quyết', 'thông tư', 'quyết định', 'công văn', 'tờ trình',
              'chỉ thị', 'pháp lệnh', 'chuyển đổi số', 'kinh tế số', 'xã hội số', 'công dân số',
              'chính phủ điện tử', 'chính phủ số', 'dữ liệu quốc gia', 'an ninh mạng',
              'không gian mạng', 'công nghệ thông tin', 'trí tuệ nhân tạo']

def numbers_of(text): return set(re.findall(r'\d+(?:\.\d+)?', canon(text)))
def percents_of(text): return canon(text).count('%')

def unsupported(pred, raw, gold):
    """Content in the prediction supported by NEITHER the RAW input NOR the human GOLD.

    Support is judged after Vietnamese numeral canonicalisation, so a legitimate
    "một trăm chín mươi ba" -> "193" correction is supported, while an invented figure is not.
    GOLD counts as support because a correction the human confirmed was actually spoken is a
    correct correction, not a hallucination; content in neither source is invention.
    """
    raw_c, gold_c = canon(raw), canon(gold)
    raw_toks, gold_toks = set(raw_c.split()), set(gold_c.split())
    # Surface support for ENTITIES: canon() is context-sensitive (it folds "khóa XV" to
    # "khóa 15"), so canonicalising a lone token would wrongly mark it unsupported. Numbers
    # still use canon, which is what makes "một trăm chín mươi ba" == "193".
    def surface(t):
        return set(re.findall(r'\w+', unicodedata.normalize('NFC', t or '').casefold()))
    surface_support = surface(raw) | surface(gold)
    found = {'numbers': [], 'entities': [], 'document_codes': [], 'clauses': [], 'percent': 0}
    for value in numbers_of(pred) - numbers_of(raw) - numbers_of(gold):
        found['numbers'].append(value)
    for code in set(DOC_CODE.findall(pred or '')):
        if code not in set(DOC_CODE.findall(raw or '')) | set(DOC_CODE.findall(gold or '')):
            found['document_codes'].append(code)
    raw_nums, gold_nums = numbers_of(raw), numbers_of(gold)
    for tok in set(CAPTOK.findall(pred or '')):
        low = unicodedata.normalize('NFC', tok).casefold()
        if not low or low in surface_support:
            continue
        # A Roman numeral is supported when its VALUE is present: RAW "quốc hội khóa mười lăm"
        # fully supports GOLD "Quốc hội khóa XV". Surface matching alone cannot see that.
        rv = _roman(low)
        if rv is not None and (str(rv) in raw_nums or str(rv) in gold_nums):
            continue
        found['entities'].append(tok)
    pred_c = canon(pred)
    for term in ENTITY_LEX:
        if pred_c.count(term) > max(raw_c.count(term), gold_c.count(term)):
            found['entities'].append(term)
    extra_pct = percents_of(pred) - max(percents_of(raw), percents_of(gold))
    found['percent'] = max(0, extra_pct)
    a, b = raw_c.split(), pred_c.split()
    import difflib
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag in ('insert', 'replace'):
            run = [t for t in b[j1:j2] if t not in gold_toks]
            if len(run) >= 8:
                found['clauses'].append(' '.join(b[j1:j2])[:200])
    found['entities'] = sorted(set(found['entities']))
    found['numbers'] = sorted(set(found['numbers']))
    found['document_codes'] = sorted(set(found['document_codes']))
    return found

SEVERE = {'missing_target', 'unparseable_output', 'wrong_segment_count', 'wrong_segment_ids',
          'segment_order_change', 'large_content_deletion', 'unsupported_entity_insertion',
          'unsupported_number_or_code_insertion', 'unsupported_clause_insertion'}
MAJOR = {'unsupported_content_addition', 'summarization_or_major_paraphrase',
         'sentence_or_clause_deletion'}

def audit_records(records, key, view_ids=None):
    rows, structural = [], {'segment_count_match': 0, 'segment_id_match': 0,
                            'segment_order_match': 0, 'all_three': 0, 'evaluated': 0}
    for row in records:
        if view_ids is not None and row['sample_id'] not in view_ids:
            continue
        structural['evaluated'] += 1
        obj, predicted, _ = parse_output(row[key])
        gold = row['gold_segments']; raw = row['raw_segments']
        flags = structure_flags(predicted, gold)
        for k in ('segment_count_match', 'segment_id_match', 'segment_order_match'):
            structural[k] += flags[k]
        structural['all_three'] += all(flags.values())
        reasons = []
        if not predicted: reasons.append('unparseable_output' if not obj else 'missing_target')
        if not flags['segment_count_match']: reasons.append('wrong_segment_count')
        if not flags['segment_id_match']: reasons.append('wrong_segment_ids')
        if not flags['segment_order_match']: reasons.append('segment_order_change')
        ref, hyp = joined(gold), joined(predicted)
        ratio = len(hyp) / max(1, len(ref))
        if .55 <= ratio < .8: reasons.append('sentence_or_clause_deletion')
        if ratio < .55: reasons.append('large_content_deletion')
        if ratio > 1.5: reasons.append('unsupported_content_addition')
        if .8 <= ratio <= 1.25 and rate([ref], [hyp]) > .65:
            reasons.append('summarization_or_major_paraphrase')
        pred_by_id = {str(s.get('id')): str(s.get('text', '')) for s in predicted}
        raw_by_id = {str(s['id']): s['text'] for s in raw}
        gold_by_id = {str(s['id']): s['text'] for s in gold}
        agg = {'numbers': [], 'entities': [], 'document_codes': [], 'clauses': [], 'percent': 0}
        for sid in gold_by_id:
            if sid not in pred_by_id: continue
            u = unsupported(pred_by_id[sid], raw_by_id.get(sid, ''), gold_by_id[sid])
            for k in ('numbers', 'entities', 'document_codes', 'clauses'):
                agg[k] += [{'segment_id': sid, 'value': v} for v in u[k]]
            agg['percent'] += u['percent']
        if agg['entities']: reasons.append('unsupported_entity_insertion')
        if agg['numbers'] or agg['document_codes'] or agg['percent']:
            reasons.append('unsupported_number_or_code_insertion')
        if agg['clauses']: reasons.append('unsupported_clause_insertion')
        severity = ('severe' if SEVERE & set(reasons) else
                    'major' if MAJOR & set(reasons) else 'minor' if reasons else None)
        rows.append({'sample_id': row['sample_id'], 'source_type': row['source_type'],
                     'severity': severity, 'reasons': sorted(set(reasons)),
                     'gold_hyp_char_ratio': round(ratio, 4), 'unsupported': agg,
                     'structure': flags, 'RAW': joined(raw), 'GOLD': ref, 'PREDICTION': hyp})
    n = max(1, structural['evaluated'])
    structural = {**structural, **{f'{k}_rate': structural[k] / n for k in
                                   ('segment_count_match', 'segment_id_match',
                                    'segment_order_match', 'all_three')}}
    return rows, structural

if RUN_BENCHMARK_INFERENCE:
    NEW_GOV_AUDIT, NEW_GOV_STRUCT = audit_records(NEW_GOV_RECORDS, 'new_output', PRIMARY_IDS)
    NEW_GOV_AUDIT_FULL, NEW_GOV_STRUCT_FULL = audit_records(NEW_GOV_RECORDS, 'new_output')
    FB_GOV_AUDIT, FB_GOV_STRUCT = audit_records(FALLBACK_GOV_RECORDS, 'fallback_output', PRIMARY_IDS)
else:
    NEW_GOV_AUDIT = NEW_GOV_AUDIT_FULL = FB_GOV_AUDIT = []
    _EMPTY_STRUCT = {'all_three_rate': None, 'count_rate': None, 'id_rate': None,
                     'order_rate': None, 'examples': 0, 'not_evaluated': True}
    NEW_GOV_STRUCT = NEW_GOV_STRUCT_FULL = FB_GOV_STRUCT = _EMPTY_STRUCT
NEW_LEG_AUDIT, NEW_LEG_STRUCT = audit_records(NEW_LEGACY_RECORDS, 'new_output')
NEW_DEV_AUDIT, NEW_DEV_STRUCT = audit_records(NEW_DEV_RECORDS, 'new_output')
FB_DEV_AUDIT, FB_DEV_STRUCT = audit_records(FALLBACK_DEV_RECORDS, 'fallback_output')
FB_LEG_AUDIT, FB_LEG_STRUCT = audit_records(FALLBACK_LEGACY_RECORDS, 'fallback_output')

def counts(rows): return dict(Counter(r['severity'] for r in rows if r['severity']))
def tally(rows, field): return sum(len(r['unsupported'][field]) for r in rows)

HALLUCINATION = {
    'support_definition': 'content in neither the RAW input nor the human-confirmed GOLD, '
                          'compared after Vietnamese numeral canonicalisation',
    'government_primary': {'status': 'NOT_EVALUATED'} if not RUN_BENCHMARK_INFERENCE else {
        'new': {'severe_hallucinations': sum(1 for r in NEW_GOV_AUDIT if r['severity'] == 'severe'),
                'unsupported_entity_insertions': tally(NEW_GOV_AUDIT, 'entities'),
                'unsupported_number_or_code_insertions':
                    tally(NEW_GOV_AUDIT, 'numbers') + tally(NEW_GOV_AUDIT, 'document_codes')
                    + sum(r['unsupported']['percent'] for r in NEW_GOV_AUDIT),
                'unsupported_clause_insertions': tally(NEW_GOV_AUDIT, 'clauses'),
                'by_severity': counts(NEW_GOV_AUDIT)},
        'fallback': {'severe_hallucinations': sum(1 for r in FB_GOV_AUDIT if r['severity'] == 'severe'),
                     'unsupported_entity_insertions': tally(FB_GOV_AUDIT, 'entities'),
                     'unsupported_number_or_code_insertions':
                         tally(FB_GOV_AUDIT, 'numbers') + tally(FB_GOV_AUDIT, 'document_codes')
                         + sum(r['unsupported']['percent'] for r in FB_GOV_AUDIT),
                     'unsupported_clause_insertions': tally(FB_GOV_AUDIT, 'clauses'),
                     'by_severity': counts(FB_GOV_AUDIT)},
    },
    'government_dev': {
        'new': {'severe_hallucinations': sum(1 for r in NEW_DEV_AUDIT if r['severity'] == 'severe'),
                'unsupported_entity_insertions': tally(NEW_DEV_AUDIT, 'entities'),
                'unsupported_number_or_code_insertions':
                    tally(NEW_DEV_AUDIT, 'numbers') + tally(NEW_DEV_AUDIT, 'document_codes')
                    + sum(r['unsupported']['percent'] for r in NEW_DEV_AUDIT),
                'unsupported_clause_insertions': tally(NEW_DEV_AUDIT, 'clauses'),
                'by_severity': counts(NEW_DEV_AUDIT)},
        'fallback': {'severe_hallucinations': sum(1 for r in FB_DEV_AUDIT if r['severity'] == 'severe'),
                     'unsupported_entity_insertions': tally(FB_DEV_AUDIT, 'entities'),
                     'unsupported_number_or_code_insertions':
                         tally(FB_DEV_AUDIT, 'numbers') + tally(FB_DEV_AUDIT, 'document_codes')
                         + sum(r['unsupported']['percent'] for r in FB_DEV_AUDIT),
                     'unsupported_clause_insertions': tally(FB_DEV_AUDIT, 'clauses'),
                     'by_severity': counts(FB_DEV_AUDIT)},
    },
    'government_full_by_severity': counts(NEW_GOV_AUDIT_FULL),
    'legacy_it_public': {'new': counts(NEW_LEG_AUDIT), 'fallback': counts(FB_LEG_AUDIT)},
    'strict_raw_only_diagnostic': {
        'note': 'diagnostic only, not a gate: counts corrections the human GOLD confirms as '
                'well, so it is expected to be non-zero for any useful Curator',
        'new_entity_or_number_changes_vs_raw':
            sum(1 for r in NEW_GOV_AUDIT
                if set(numbers_of(r['PREDICTION'])) - set(numbers_of(r['RAW']))
                or set(CAPTOK.findall(r['PREDICTION'])) - set(CAPTOK.findall(r['RAW']))),
    },
}
STRUCTURAL_METRICS = {
    'hard_requirement': 'model-only structural correctness == 100% on the primary held-out set',
    'government_primary': {'new': NEW_GOV_STRUCT, 'fallback': FB_GOV_STRUCT},
    'government_dev': {'new': NEW_DEV_STRUCT, 'fallback': FB_DEV_STRUCT},
    'government_full': {'new': NEW_GOV_STRUCT_FULL},
    'legacy': {'new': NEW_LEG_STRUCT, 'fallback': FB_LEG_STRUCT},
    'guarded_note': 'guarded rates in government_metrics.json simulate the production fallback '
                    'guard; model-only numbers above are never hidden by it',
    'hallucination': HALLUCINATION,
}
write_json(OUT / 'structural_metrics.json', STRUCTURAL_METRICS)
write_json(OUT / 'hallucination_metrics.json', HALLUCINATION)
write_jsonl(OUT / 'content_regressions.jsonl',
            [r for r in NEW_GOV_AUDIT_FULL + NEW_DEV_AUDIT + NEW_LEG_AUDIT if r['severity']])
print(json.dumps({'structural': {'government_primary_all_three_rate': NEW_GOV_STRUCT['all_three_rate'],
                                 'fallback_government_primary_all_three_rate': FB_GOV_STRUCT['all_three_rate'],
                                 'legacy_new_all_three_rate': NEW_LEG_STRUCT['all_three_rate'],
                                 'legacy_fallback_all_three_rate': FB_LEG_STRUCT['all_three_rate']},
                  'hallucination': HALLUCINATION}, ensure_ascii=False, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 17
cell("17. Model selection decision", r'''
# === CELL 17: MODEL SELECTION ==============================================
PHASE = 'MODEL SELECTION'
SELECTION_SET = __SELECTION_SET__

# An LR probe must not be tuned against the frozen benchmark (spec S9/S15). In 'dev' mode
# every number feeding the accept/reject decision comes from Government DEV. When the probe
# also runs with --no-benchmark-inference the benchmark is never generated on at all, so
# there is no benchmark number in this kernel to be tempted by.
if SELECTION_SET == 'dev':
    g_new, g_fb = NEW_DEV['DEV'], FALLBACK_DEV['DEV']
    h = HALLUCINATION['government_dev']['new']
    _struct_new = NEW_DEV_STRUCT
else:
    g_new, g_fb = NEW_GOV['PRIMARY'], FALLBACK_GOV['PRIMARY']
    h = HALLUCINATION['government_primary']['new']
    _struct_new = NEW_GOV_STRUCT

# The severe-hallucination gate is ABSOLUTE and per-candidate. It is deliberately NOT
# relative to the fallback: checkpoint-22 itself scores 2 severe on DEV, and grading a
# candidate on "fewer severe than the incumbent" would let a hallucinating model through
# on a technicality. severe > 0 => REJECT, for each candidate independently.
_h_fb = HALLUCINATION[('government_dev' if SELECTION_SET == 'dev' else 'government_primary')]['fallback']
SEVERE_GATE = {'rule': 'absolute: severe_hallucinations == 0 (never relative to fallback)',
               'candidate_severe': h['severe_hallucinations'],
               'fallback_severe_for_context_only': _h_fb['severe_hallucinations'],
               'candidate_passes': h['severe_hallucinations'] == 0}
assert SEVERE_GATE['rule'].startswith('absolute'), 'severe gate must never be made relative'

HARD_GATES = {
    'model_only_structural_100pct': _struct_new['all_three_rate'] == 1.0,
    'severe_hallucinations_zero': h['severe_hallucinations'] == 0,
    'unsupported_entity_insertions_zero': h['unsupported_entity_insertions'] == 0,
    'unsupported_number_or_code_insertions_zero': h['unsupported_number_or_code_insertions'] == 0,
    'unsupported_clause_insertions_zero': h['unsupported_clause_insertions'] == 0,
    'json_recoverable_100pct': g_new['recoverable_json_rate'] == 1.0,
}
QUALITY_GATES = {
    'government_primary_wer_improved': g_new['WER'] < g_fb['WER'],
    'government_primary_cer_improved': g_new['CER'] < g_fb['CER'],
    'government_better_than_raw': g_new['WER'] <= g_new['raw_WER'],
    'it_regression_acceptable':
        NEW_LEG['IT_WORKSHOP']['WER'] <= FALLBACK_LEG['IT_WORKSHOP']['WER'] + .05,
    'public_regression_acceptable':
        NEW_LEG['PUBLIC']['WER'] <= FALLBACK_LEG['PUBLIC']['WER'] + .05,
    'legacy_structure_not_worse':
        NEW_LEG_STRUCT['all_three_rate'] >= FB_LEG_STRUCT['all_three_rate'],
}
hard_failed = [k for k, v in HARD_GATES.items() if not v]
quality_failed = [k for k, v in QUALITY_GATES.items() if not v]
gov_improved = QUALITY_GATES['government_primary_wer_improved'] or QUALITY_GATES['government_primary_cer_improved']
it_badly_hurt = not QUALITY_GATES['it_regression_acceptable']
public_badly_hurt = not QUALITY_GATES['public_regression_acceptable']

why = []
if hard_failed:
    decision = 'REJECT_KEEP_FALLBACK'
    why.append(f'Hard gate(s) failed: {hard_failed}. A hallucination or a structural break is '
               'never excused by a better average WER.')
elif not gov_improved:
    decision = 'REJECT_KEEP_FALLBACK'
    why.append('Government PRIMARY showed no WER or CER improvement over the fallback.')
elif it_badly_hurt or public_badly_hurt:
    decision = 'RESEARCH_ONLY'
    why.append('Government improved but the legacy regression is too large to replace the '
               'universal fallback. Recommendation: ship this as a Curator-GOV specialised '
               'adapter and keep checkpoint-22 for IT/general traffic.')
else:
    decision = 'ACCEPT_GOVERNMENT_V1'
    why.append('Government PRIMARY improved, model-only structure is 100%, there are zero '
               'unsupported insertions, and legacy IT/public regressions stay within tolerance.')
why.append(f"Government PRIMARY WER {g_fb['WER']:.4f} -> {g_new['WER']:.4f}; "
           f"CER {g_fb['CER']:.4f} -> {g_new['CER']:.4f}")
why.append(f"IT WER {FALLBACK_LEG['IT_WORKSHOP']['WER']:.4f} -> {NEW_LEG['IT_WORKSHOP']['WER']:.4f}; "
           f"Public WER {FALLBACK_LEG['PUBLIC']['WER']:.4f} -> {NEW_LEG['PUBLIC']['WER']:.4f}")
why.append(f"Model-only structural correctness ({SELECTION_SET}): {_struct_new['all_three_rate']:.4f}")
why.append(f'Selection set: {SELECTION_SET}. '
           + ('Frozen Government benchmark was measured for the record but did NOT '
              'influence this decision (spec S9/S15).' if SELECTION_SET == 'dev' else ''))

MODEL_SELECTION = {
    'model_selection': decision,
    'selection_set': SELECTION_SET,
    'benchmark_used_for_selection': SELECTION_SET != 'dev',
    'selected_model': ('__EXPERIMENT__' if decision == 'ACCEPT_GOVERNMENT_V1'
                       else 'curator_stage1_it85_checkpoint22'),
    'fallback_retained': decision != 'ACCEPT_GOVERNMENT_V1',
    'recommendation': ('Replace the universal Curator adapter with Government V1.'
                       if decision == 'ACCEPT_GOVERNMENT_V1' else
                       'Keep checkpoint-22 as the universal fallback.'
                       + (' Deploy Government V1 only as a domain-routed Curator-GOV adapter.'
                          if decision == 'RESEARCH_ONLY' else '')),
    'hard_gates': HARD_GATES, 'hard_gates_failed': hard_failed,
    'quality_gates': QUALITY_GATES, 'quality_gates_failed': quality_failed,
    'why': why,
    'government_primary': {'fallback_WER': g_fb['WER'], 'new_WER': g_new['WER'],
                           'fallback_CER': g_fb['CER'], 'new_CER': g_new['CER'],
                           'raw_WER': g_new['raw_WER']},
    'hallucination_summary': h,
    'severe_gate': SEVERE_GATE,
    'new_adapter_sha256': NEW_ADAPTER_SHA, 'fallback_adapter_sha256': EXPECTED_FALLBACK_SHA,
}
write_json(OUT / 'model_selection.json', MODEL_SELECTION)
print(json.dumps(MODEL_SELECTION, ensure_ascii=False, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 18
cell("18. Artifact hashes", r'''
# === CELL 18: ARTIFACT HASHES ==============================================
PHASE = 'ARTIFACT HASHES'
qual = []
for r in sorted(NEW_GOV_AUDIT_FULL, key=lambda x: (x['severity'] is None, x['sample_id']))[:12]:
    fb = next((a for a in FB_GOV_AUDIT if a['sample_id'] == r['sample_id']), None)
    qual.append({'sample_id': r['sample_id'], 'severity': r['severity'], 'reasons': r['reasons'],
                 'RAW': r['RAW'], 'GOLD': r['GOLD'], 'FALLBACK': fb['PREDICTION'] if fb else None,
                 'GOVERNMENT_V1': r['PREDICTION'], 'unsupported': r['unsupported']})
write_json(OUT / 'qualitative_examples.json', qual)

ARTIFACT_HASHES = {
    'adapter/adapter_model.safetensors': NEW_ADAPTER_SHA,
    'adapter/adapter_config.json': sha(ADAPTER_OUT / 'adapter_config.json'),
    'fallback_adapter/adapter_model.safetensors': EXPECTED_FALLBACK_SHA,
    'input/train_sft.jsonl': sha(F('train_sft.jsonl')),
    'input/dev_government.jsonl': sha(F('dev_government.jsonl')),
    'input/government_benchmark_v1.jsonl': sha(F('government_benchmark_v1.jsonl')),
    'input/training_mix_manifest.json': sha(F('training_mix_manifest.json')),
    'input/dataset_hashes.json': sha(F('dataset_hashes.json')),
    'input/source_provenance.json': sha(F('source_provenance.json')),
}
for name in ('fallback_metrics.json', 'government_metrics.json', 'government_dev_metrics.json',
             'hallucination_metrics.json', 'it_metrics.json',
             'public_metrics.json', 'structural_metrics.json', 'training_config.json',
             'model_selection.json', 'loss_history.json', 'qualitative_examples.json',
             'content_regressions.jsonl'):
    ARTIFACT_HASHES[name] = sha(OUT / name)
write_json(OUT / 'artifact_hashes.json', ARTIFACT_HASHES)
print(json.dumps(ARTIFACT_HASHES, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 19
cell("19. Final report", r'''
# === CELL 19: FINAL REPORT =================================================
PHASE = 'FINAL REPORT'
FINAL = {
    'run': '__EXPERIMENT__',
    'environment': ENV,
    'dataset': {'mix_by_supervised_tokens': {k: v['token_percentage'] for k, v in MIX['by_source'].items()},
                'examples': {k: v['sft_examples'] for k, v in MIX['by_source'].items()},
                'total_train_examples': len(train_sft), 'length_audit': TOKEN_AUDIT,
                'leakage': MIX['leakage_checks'], 'hard_gates': MIX['hard_gates']},
    'training': {'base_model': MODEL_ID, 'starting_adapter_sha256': EXPECTED_FALLBACK_SHA,
                 'new_adapter_sha256': NEW_ADAPTER_SHA, 'steps': int(EXPECTED_STEPS),
                 'initial_loss': LOSSES[0], 'final_loss': LOSSES[-1], 'min_loss': min(LOSSES),
                 'runtime_minutes': RUNTIME / 60, 'peak_vram_gb': PEAK_VRAM,
                 'learning_rate': TRAIN_CONFIG['learning_rate'],
                 'epochs': TRAIN_CONFIG['num_train_epochs'],
                 'scheduler': TRAIN_CONFIG['lr_scheduler_type'], 'seed': SEED},
    'government_dev': {k: v for k, v in GOVERNMENT_DEV_METRICS.items() if k != 'per_sample'},
    'government': {k: v for k, v in GOVERNMENT_METRICS.items() if k != 'per_sample'},
    'it': {k: v for k, v in IT_METRICS.items() if k != 'per_sample'},
    'public': {k: v for k, v in PUBLIC_METRICS.items() if k != 'per_sample'},
    'structural': {k: v for k, v in STRUCTURAL_METRICS.items() if k != 'hallucination'},
    'hallucination': HALLUCINATION,
    'model_selection': MODEL_SELECTION,
    'artifact_hashes': ARTIFACT_HASHES,
    'safety': {'repair_v1_used': False, 'second_lora_created': False,
               'adapter_merged_into_base': False,
               'government_benchmark_in_train': MIX['hard_gates']['benchmark_sample_in_train'] == 0,
               'government_dev_in_train': MIX['hard_gates']['dev_sample_in_train'] == 0,
               'labels_regenerated_by_llm': False, 'secrets_in_artifacts': False,
               'frozen_benchmark_modified': False,
               'benchmark_inference_executed': RUN_BENCHMARK_INFERENCE,
               'benchmark_used_for_selection': SELECTION_SET != 'dev'},
}
write_json(OUT / 'final_report.json', FINAL)

g = GOVERNMENT_METRICS
lines = [
    '# ' + '__EXPERIMENT__'.upper(), '',
    f"Decision: {MODEL_SELECTION['model_selection']}",
    f"Selected model: {MODEL_SELECTION['selected_model']}", '',
    '# DATASET', '',
    *[f"{k}: {v['sft_examples']} examples, {v['supervised_assistant_tokens']} tokens "
      f"({v['token_percentage']}%)" for k, v in MIX['by_source'].items()],
    f"Total train examples: {len(train_sft)}",
    f"Max serialized tokens: {TOKEN_AUDIT['max_serialized_tokens']}  p95: {TOKEN_AUDIT['p95']}  "
    f">2048: {TOKEN_AUDIT['count_over_2048']}  target truncations: {TOKEN_AUDIT['target_truncation']}",
    '', '# TRAINING', '',
    f"Base: {MODEL_ID}", f"Starting adapter SHA: {EXPECTED_FALLBACK_SHA}",
    f"New adapter SHA: {NEW_ADAPTER_SHA}",
    f"Steps: {EXPECTED_STEPS}  lr: {TRAIN_CONFIG['learning_rate']}  epochs: 1  seed: {SEED}",
    f"Loss: {LOSSES[0]:.4f} -> {LOSSES[-1]:.4f} (min {min(LOSSES):.4f})",
    f"Runtime: {RUNTIME/60:.1f} min   Peak VRAM: {PEAK_VRAM:.2f} GB",
    '', '# GOVERNMENT DEV (primary iteration signal)', '',
    f"FALLBACK  WER {GOVERNMENT_DEV_METRICS['fallback']['WER']:.4f}  "
    f"CER {GOVERNMENT_DEV_METRICS['fallback']['CER']:.4f}  "
    f"structure {GOVERNMENT_DEV_METRICS['fallback']['structural_correct_rate']:.4f}",
    f"NEW       WER {GOVERNMENT_DEV_METRICS['new']['WER']:.4f}  "
    f"CER {GOVERNMENT_DEV_METRICS['new']['CER']:.4f}  "
    f"structure {GOVERNMENT_DEV_METRICS['new']['structural_correct_rate']:.4f}",
    f"RAW       WER {GOVERNMENT_DEV_METRICS['new']['raw_WER']:.4f}",
    f"Delta WER {GOVERNMENT_DEV_METRICS['delta']['WER']['absolute']:+.4f}",
    f"DEV severe hallucinations: {HALLUCINATION['government_dev']['new']['severe_hallucinations']}",
    *(['', '# GOVERNMENT BENCHMARK', '', 'NOT EVALUATED - the frozen benchmark is never run '
       'during an LR probe. No benchmark prediction was generated.']
      if not RUN_BENCHMARK_INFERENCE else [
        '', '# GOVERNMENT BENCHMARK (PRIMARY = headline)', '',
        f"FALLBACK  WER {g['PRIMARY']['fallback']['WER']:.4f}  CER {g['PRIMARY']['fallback']['CER']:.4f}  "
        f"structure {g['PRIMARY']['fallback']['structural_correct_rate']:.4f}",
        f"NEW       WER {g['PRIMARY']['new']['WER']:.4f}  CER {g['PRIMARY']['new']['CER']:.4f}  "
        f"structure {g['PRIMARY']['new']['structural_correct_rate']:.4f}",
        f"RAW       WER {g['PRIMARY']['new']['raw_WER']:.4f}",
        f"Delta WER {g['PRIMARY']['delta']['WER']['absolute']:+.4f} "
        f"({(g['PRIMARY']['delta']['WER']['relative'] or 0)*100:+.2f}%)",
        '', '# GOVERNMENT BENCHMARK (FULL)', '',
        f"FALLBACK  WER {g['FULL']['fallback']['WER']:.4f}  CER {g['FULL']['fallback']['CER']:.4f}",
        f"NEW       WER {g['FULL']['new']['WER']:.4f}  CER {g['FULL']['new']['CER']:.4f}"]),
    '', '# LEGACY IT', '',
    f"FALLBACK  WER {IT_METRICS['IT_WORKSHOP']['fallback']['WER']:.4f}  "
    f"CER {IT_METRICS['IT_WORKSHOP']['fallback']['CER']:.4f}",
    f"NEW       WER {IT_METRICS['IT_WORKSHOP']['new']['WER']:.4f}  "
    f"CER {IT_METRICS['IT_WORKSHOP']['new']['CER']:.4f}",
    f"Samples improved/unchanged/regressed: {IT_METRICS['per_sample_direction']}",
    '', '# PUBLIC', '',
    f"FALLBACK  WER {PUBLIC_METRICS['fallback']['WER']:.4f}  CER {PUBLIC_METRICS['fallback']['CER']:.4f}",
    f"NEW       WER {PUBLIC_METRICS['new']['WER']:.4f}  CER {PUBLIC_METRICS['new']['CER']:.4f}",
    '', '# HARD GATES', '',
    *[f"{k}: {str(v).lower()}" for k, v in HARD_GATES.items()],
    '', f"# HALLUCINATION ({SELECTION_SET}, model-only)", '',
    f"severe_hallucinations: {h['severe_hallucinations']}",
    f"unsupported_entity_insertions: {h['unsupported_entity_insertions']}",
    f"unsupported_number_or_code_insertions: {h['unsupported_number_or_code_insertions']}",
    f"unsupported_clause_insertions: {h['unsupported_clause_insertions']}",
    '', '# WHY', '', *MODEL_SELECTION['why'],
    '', '# SAFETY', '',
    'Repair V1 used: false', 'Second LoRA created: false', 'Adapter merged into base: false',
    'Government benchmark in train: false', 'Government dev in train: false',
    'Frozen benchmark modified: false', 'Secrets persisted: false',
    '', f"{'__EXPERIMENT__'.upper()}_DECISION = {MODEL_SELECTION['model_selection']}",
]
(OUT / 'final_report.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
print('\n'.join(lines), flush=True)
''')

# ------------------------------------------------------------------ write the notebook
nb = {
    "cells": [{"cell_type": "code", "execution_count": None, "metadata": {"_kg_hide-output": False},
               "outputs": [], "source": (f"# {title}\n" + code).splitlines(keepends=True)}
              for title, code in CELLS],
    "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "version": "3.11"},
        "accelerator": "GPU",
    },
    "nbformat": 4, "nbformat_minor": 5,
}
NB.parent.mkdir(parents=True, exist_ok=True)
NB.write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(f"wrote {NB} with {len(CELLS)} cells")
