#!/usr/bin/env python3
"""Emit the offline Kaggle T4 notebook that generates checkpoint-22 candidates.

GENERATION ONLY. No optimizer, no Trainer, no gradient - the notebook asserts this at the
end by checking that the adapter file on disk is still byte-identical to checkpoint-22.

One pass produces ONE candidate per segment, using the production contextual block as the
prompt. Thresholds are NOT simulated here: routing is a pure function of (confidence,
candidate, guard, RAW), so the host can replay every threshold offline from this single
cached generation instead of paying for a GPU pass per threshold.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CELLS: list[dict] = []


def cell(title: str, code: str) -> None:
    body = code.strip("\n").replace("__EXPERIMENT__", EXPERIMENT).replace("__SPLIT__", SPLIT)
    body = body.replace("__SLUG__", SLUG).replace("__MAXNEW__", str(MAX_NEW))
    CELLS.append({"cell_type": "code", "execution_count": None, "metadata": {"title": title},
                  "outputs": [], "source": [l + "\n" for l in body.split("\n")]})


_ap = argparse.ArgumentParser(description=__doc__)
_ap.add_argument("--split", choices=("dev", "final"), required=True)
_ap.add_argument("--max-new-tokens", type=int, default=1280)
_A = _ap.parse_args()
SPLIT = _A.split
MAX_NEW = _A.max_new_tokens
EXPERIMENT = f"curator_router_{SPLIT}"
SLUG = f"curator-router-{SPLIT}-input"

# ------------------------------------------------------------------ 1
cell("1. Environment", r'''
# === CELL 1: ENVIRONMENT ===================================================
# Fully offline: bitsandbytes from the attached deps dataset, Qwen from model_sources.
import sys, subprocess
from pathlib import Path

WHEEL = next(Path('/kaggle/input').rglob('bitsandbytes-0.50.1-*.whl'))
subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '-q', str(WHEEL)], check=True)

import hashlib, json, platform, random, time
import bitsandbytes, peft, torch, transformers
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

SEED = 42
MODEL_ID = 'Qwen/Qwen2.5-7B-Instruct'
EXPECTED_FALLBACK_SHA = '808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8'
FORBIDDEN_SHA = {
    '9efed74e8376493bf48eb53cba2d376ffa0528c955e9f46cfae31f43ef402574': 'Repair V1',
    '16e1cd989f8383d93e0503b5ada11904d176bd14b87d8dcceb4a0ab89545747b': 'Government V1',
    '76d473d459b478887e4bb40be164d70d483aa30ae5d13fe0ae4e932344fde7ef': 'Government V2',
    'fe0d08806bec9737699cf8e1cf8b62823e1555b887fd33c6cfbf2a07ec5104da': 'LR probe 3e-5',
    '7e3c293e96582728d3f7656be5fef91451894816294a69fc182f3e470459bd2d': 'LR probe 1e-4',
    '27efca4d6a41246f3977f9c3efe8455c01ed7453001e1bb79063aa48c88b7f79': 'old Qwen adapter',
}
MAX_NEW_TOKENS = __MAXNEW__
SPLIT = '__SPLIT__'
OUT = Path('/kaggle/working/__EXPERIMENT__'); OUT.mkdir(parents=True, exist_ok=True)

random.seed(SEED); torch.manual_seed(SEED); torch.cuda.manual_seed_all(SEED)

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read_json(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def read_jsonl(p): return [json.loads(l) for l in Path(p).read_text(encoding='utf-8').splitlines() if l.strip()]
def write_json(p, v): Path(p).write_text(json.dumps(v, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
def write_jsonl(p, rows): Path(p).write_text(''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows), encoding='utf-8')

assert torch.cuda.is_available()
GPU = torch.cuda.get_device_name(0); assert 'T4' in GPU.upper(), GPU
ENV = {'Python': platform.python_version(), 'GPU': GPU,
       'VRAM_GB': round(torch.cuda.get_device_properties(0).total_memory / 2**30, 2),
       'PyTorch': torch.__version__, 'Transformers': transformers.__version__,
       'PEFT': peft.__version__, 'bitsandbytes': bitsandbytes.__version__}
print(json.dumps(ENV, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 2
cell("2. Resolve inputs and verify every hash", r'''
# === CELL 2: INPUT INTEGRITY ===============================================
# Resolved by FILENAME, not directory layout, so the notebook runs unchanged whether Kaggle
# presents the dataset flat or nested. Every basename in the package is unique.
INPUT_ROOT = Path('/kaggle/input')

def F(name):
    hits = sorted(p for p in INPUT_ROOT.rglob(name) if p.is_file())
    assert hits, f'missing input file: {name}'
    return hits[0]

ROOT = F('package_manifest.json').parent
MANIFEST = read_json(F('package_manifest.json'))
assert MANIFEST['split'] == SPLIT, (MANIFEST['split'], SPLIT)

bad = [rel for rel, want in MANIFEST['sha256'].items() if sha(ROOT / rel) != want]
assert not bad, f'hash mismatch: {bad}'

# The package must be exactly one split. A benchmark file appearing inside the DEV package
# would mean threshold calibration could see held-out data, so this is checked, not assumed.
names = sorted(p.name for p in (ROOT / 'data').iterdir())
EXPECTED_NAMES = {'dev': ['canonical_with_confidence.jsonl', 'prompts_sft.jsonl'],
                  'final': ['canonical_with_confidence.jsonl', 'prompts_sft.jsonl',
                            'workshop_canonical_with_confidence.jsonl',
                            'workshop_prompts_sft.jsonl']}[SPLIT]
assert names == EXPECTED_NAMES, names

PROMPTS = read_jsonl(ROOT / 'data/prompts_sft.jsonl')
CANON = read_jsonl(ROOT / 'data/canonical_with_confidence.jsonl')
# Workshop rides along on the final pass only; it is a DIAGNOSTIC transfer check against the
# already-frozen threshold, never an input to it.
W_PROMPTS = read_jsonl(ROOT / 'data/workshop_prompts_sft.jsonl') if SPLIT == 'final' else []
W_CANON = read_jsonl(ROOT / 'data/workshop_canonical_with_confidence.jsonl') if SPLIT == 'final' else []
assert len(W_PROMPTS) == len(W_CANON)
assert len(PROMPTS) == len(CANON) == MANIFEST['blocks']
assert [r['sample_id'] for r in PROMPTS] == [r['sample_id'] for r in CANON]
N_SEG = sum(len(r['segments']) for r in CANON)
assert N_SEG == MANIFEST['segments']
print(json.dumps({'split': SPLIT, 'blocks': len(CANON), 'segments': N_SEG,
                  'sources': MANIFEST['sources'], 'files_verified': len(MANIFEST['sha256'])},
                 ensure_ascii=False, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 3
cell("3. Verify adapter identity BEFORE loading it", r'''
# === CELL 3: ADAPTER IDENTITY (FAIL FAST) ==================================
FALLBACK = next(p.parent for p in INPUT_ROOT.rglob('adapter_model.safetensors')
                if (p.parent / 'adapter_config.json').exists())
ADAPTER_SHA = sha(FALLBACK / 'adapter_model.safetensors')
assert ADAPTER_SHA not in FORBIDDEN_SHA, f'refused adapter: {FORBIDDEN_SHA.get(ADAPTER_SHA)}'
assert ADAPTER_SHA == EXPECTED_FALLBACK_SHA, ADAPTER_SHA

ACFG = read_json(FALLBACK / 'adapter_config.json')
assert ACFG['peft_type'] == 'LORA' and ACFG['r'] == 16 and ACFG['lora_alpha'] == 32
assert ACFG['lora_dropout'] == 0.05
assert sorted(ACFG['target_modules']) == ['k_proj', 'o_proj', 'q_proj', 'v_proj']
# checkpoint-22 was itself trained on Kaggle, so this records the Kaggle model directory
# (".../qwen2.5/transformers/7b-instruct/1") rather than the hub id. Match on the model
# identity inside the path, not on an exact suffix.
_bm = ACFG['base_model_name_or_path'].casefold()
assert 'qwen2.5' in _bm and '7b-instruct' in _bm, ACFG['base_model_name_or_path']
print(json.dumps({'adapter_sha256': ADAPTER_SHA, 'lora': ACFG['r'], 'alpha': ACFG['lora_alpha'],
                  'targets': sorted(ACFG['target_modules'])}, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 4
cell("4. Load Qwen2.5-7B-Instruct + checkpoint-22 (inference only)", r'''
# === CELL 4: MODEL =========================================================
MODEL_PATH = str(next(p.parent for p in INPUT_ROOT.rglob('config.json')
                      if 'qwen' in str(p).casefold() and (p.parent / 'tokenizer_config.json').exists()))
tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH)
tokenizer.padding_side = 'left'
if tokenizer.pad_token_id is None:
    tokenizer.pad_token = tokenizer.eos_token

base = AutoModelForCausalLM.from_pretrained(
    MODEL_PATH, device_map='auto', torch_dtype=torch.float16,
    quantization_config=BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.float16))

# is_trainable defaults to False and NOTHING here makes it trainable. The adapter is also
# never merged into the base: a merge would make "which adapter is serving" unverifiable.
model = PeftModel.from_pretrained(base, str(FALLBACK)).eval()
model.config.use_cache = True

adapters = list(model.peft_config)
assert adapters == ['default'], f'expected exactly ONE adapter, got {adapters}'
n_lora = sum(1 for n, _ in model.named_parameters() if 'lora_' in n)
n_train = sum(p.numel() for p in model.parameters() if p.requires_grad)
assert n_lora > 0
assert n_train == 0, f'{n_train} trainable params - this notebook must not be able to train'
print(json.dumps({'adapters': adapters, 'lora_tensors': n_lora,
                  'trainable_params': n_train, 'merged': False}, indent=2), flush=True)
''')

# ------------------------------------------------------------------ 5
cell("5. Generation", r'''
# === CELL 5: GENERATE ONE CANDIDATE PER BLOCK ==============================
GEN_CONFIG = {'do_sample': False, 'num_beams': 1, 'max_new_tokens': MAX_NEW_TOKENS,
              'temperature': None, 'top_p': None}

@torch.inference_mode()
def generate(messages):
    # messages[:-1] drops the gold assistant turn: the model must never see the answer.
    rendered = tokenizer.apply_chat_template(messages[:-1], tokenize=False, add_generation_prompt=True)
    enc = tokenizer([rendered], return_tensors='pt').to(model.device)
    n_in = int(enc['input_ids'].shape[1])
    t0 = time.perf_counter()
    out = model.generate(**enc, do_sample=False, num_beams=1, max_new_tokens=MAX_NEW_TOKENS,
                         pad_token_id=tokenizer.pad_token_id)
    ms = int((time.perf_counter() - t0) * 1000)
    text = tokenizer.batch_decode(out[:, n_in:], skip_special_tokens=True)[0].strip()
    return text, n_in, int(out.shape[1]) - n_in, ms

PROMPT_HASH = hashlib.sha256(
    json.dumps([p['messages'][:-1] for p in PROMPTS], ensure_ascii=False, sort_keys=True)
    .encode('utf-8')).hexdigest()

def run_all(prompts, canon, label):
    out = []
    for i, (p, c) in enumerate(zip(prompts, canon), 1):
        assert p['sample_id'] == c['sample_id']
        text, n_in, n_out, ms = generate(p['messages'])
        out.append({'sample_id': p['sample_id'], 'source_id': c['source_id'],
                    'block_id': c['block_id'], 'qwen_output': text,
                    'prompt_tokens': n_in, 'generated_tokens': n_out, 'latency_ms': ms,
                    'segments': c['segments'], 'gold': c['gold']})
        print(f'[{label} {i}/{len(prompts)}] {p["sample_id"]} in={n_in} out={n_out} {ms}ms', flush=True)
    return out

t_start = time.perf_counter()
rows = run_all(PROMPTS, CANON, 'gov')
w_rows = run_all(W_PROMPTS, W_CANON, 'workshop') if W_PROMPTS else []
TOTAL_S = round(time.perf_counter() - t_start, 2)
write_jsonl(OUT / 'qwen_candidates.jsonl', rows)
if w_rows:
    write_jsonl(OUT / 'workshop_qwen_candidates.jsonl', w_rows)
print(json.dumps({'blocks': len(rows), 'total_seconds': TOTAL_S,
                  'workshop_blocks': len(w_rows),
                  'mean_latency_ms': round(sum(r['latency_ms'] for r in rows) / len(rows)),
                  'over_train_window': sum(1 for r in rows if r['prompt_tokens'] > 2048)},
                 indent=2), flush=True)
''')

# ------------------------------------------------------------------ 6
cell("6. Provenance and no-training proof", r'''
# === CELL 6: PROVENANCE ====================================================
# The adapter must be byte-identical to what was loaded. If any gradient had touched it this
# would be the place it shows up, so it is asserted rather than assumed.
assert sha(FALLBACK / 'adapter_model.safetensors') == EXPECTED_FALLBACK_SHA
CAND_SHA = sha(OUT / 'qwen_candidates.jsonl')

PROVENANCE = {
    'experiment': '__EXPERIMENT__', 'split': SPLIT,
    'base_model': MODEL_ID, 'model_path': MODEL_PATH, 'adapter': 'IT85 checkpoint-22',
    'adapter_sha256': ADAPTER_SHA, 'adapter_unchanged_after_run': True,
    'training_performed': False, 'trainable_params': n_train,
    'adapters_loaded': adapters, 'adapter_merged_into_base': False,
    'generation_config': GEN_CONFIG, 'prompt_hash_sha256': PROMPT_HASH,
    'prompt_contract': 'IT85 SFT system + "=== CÁC ĐOẠN CẦN SỬA ===" user block',
    'candidates_sha256': CAND_SHA, 'blocks': len(PROMPTS), 'segments': N_SEG,
    'workshop_candidates_sha256': sha(OUT / 'workshop_qwen_candidates.jsonl') if w_rows else None,
    'workshop_blocks': len(w_rows),
    'workshop_role': 'DIAGNOSTIC ONLY - threshold was frozen from Government DEV beforehand',
    'sources': MANIFEST['sources'], 'input_package': MANIFEST['package'],
    'input_package_files_verified': len(MANIFEST['sha256']),
    'total_generation_seconds': TOTAL_S, 'environment': ENV, 'seed': SEED,
}
write_json(OUT / 'provenance.json', PROVENANCE)
print(json.dumps(PROVENANCE, ensure_ascii=False, indent=2), flush=True)
print('\nDONE - generation only, nothing trained, nothing deployed.', flush=True)
''')

nb = {"cells": CELLS, "metadata": {"kernelspec": {"display_name": "Python 3",
      "language": "python", "name": "python3"}, "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 5}
out_nb = REPO / f"Finetune/_archive/curator/tooling/notebooks/{EXPERIMENT}_t4.ipynb"
out_nb.parent.mkdir(parents=True, exist_ok=True)
out_nb.write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

kdir = REPO / f"Finetune/_archive/curator/kaggle_kernels/{EXPERIMENT}"
kdir.mkdir(parents=True, exist_ok=True)
(kdir / out_nb.name).write_text(out_nb.read_text(encoding="utf-8"), encoding="utf-8")
(kdir / "kernel-metadata.json").write_text(json.dumps({
    "id": f"khiemkk/{EXPERIMENT.replace('_', '-')}",
    "title": EXPERIMENT.replace("_", " ").title(),
    "code_file": out_nb.name, "language": "python", "kernel_type": "notebook",
    "is_private": True, "enable_gpu": True, "enable_internet": False,
    "machine_shape": "NvidiaTeslaT4",
    "dataset_sources": [f"khiemkk/{SLUG}", "khiemkk/curator-smoke-deps"],
    "model_sources": ["qwen-lm/qwen2.5/transformers/7b-instruct/1"],
    "kernel_sources": [], "competition_sources": []}, indent=2) + "\n", encoding="utf-8")

import ast
for c in CELLS:
    ast.parse("".join(c["source"]))
print(json.dumps({"notebook": str(out_nb.relative_to(REPO)), "cells": len(CELLS),
                  "kernel_dir": str(kdir.relative_to(REPO)), "all_cells_compile": True},
                 indent=2))
