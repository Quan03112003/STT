#!/usr/bin/env python3
"""Push the Government-BenchmarkV1 router INFERENCE kernel. No training happens here.

Loads the V2.3 LoRA + heads from the completed training kernel's output
(`kernel_sources`), scores the frozen 77, and emits need_curator probabilities.
"""
from __future__ import annotations
import json, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "Finetune/_shared/kaggle_packages/risk_assessor_govbench_input"
KERNEL = ROOT / "Finetune/RiskAssessor/notebooks/kaggle_govbench_kernel"


def owner() -> str:
    r = subprocess.run(["kaggle", "config", "view"], capture_output=True, text=True)
    m = re.search(r"^-?\s*username:\s*(\S+)\s*$", r.stdout or "", re.M)
    if not m:
        raise SystemExit("STOP: cannot resolve Kaggle username")
    return m.group(1)


OWNER = owner()
DATA_SLUG = f"{OWNER}/risk-assessor-govbench-77"
TRAIN_KERNEL = f"{OWNER}/risk-assessor-qwen3b-v23"
KERNEL_SLUG = f"{OWNER}/risk-assessor-v23-govbench"
DEPS_SLUG = f"{OWNER}/curator-smoke-deps"
MODEL_SOURCE = "qwen-lm/qwen2.5/transformers/3b-instruct/1"

CODE = '''
# Risk Assessor V2.3 -> Government BenchmarkV1 (77) router inference. INFERENCE ONLY.
import glob, json, os, subprocess, sys
from pathlib import Path
INPUT, WORK = Path('/kaggle/input'), Path('/kaggle/working')

whls = sorted(glob.glob(str(INPUT / '**' / 'bitsandbytes-*.whl'), recursive=True))
for w in reversed(whls):
    if subprocess.run([sys.executable,'-m','pip','install','--no-index','-q',w]).returncode == 0:
        print('installed', Path(w).name); break

import torch, bitsandbytes
from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig
from peft import PeftModel
print('torch', torch.__version__, 'bnb', bitsandbytes.__version__)

def find(name):
    hits = [p for p in INPUT.rglob(name) if p.is_file()]
    if not hits: raise SystemExit(f'STOP: {name} not found')
    return hits[0]

rows_p = find('gov_benchmark_77.jsonl')
sys.path.insert(0, str(find('risk_assessor_model.py').parent))
from risk_assessor_model import RiskAssessor, TARGETS, build_prompt

rows = [json.loads(l) for l in open(rows_p, encoding='utf-8')]
print('rows:', len(rows))

# LoRA + heads come from the completed TRAINING kernel's output
adapter = find('adapter_model.safetensors').parent
heads_pt = find('heads.pt')
print('adapter:', adapter, '\\nheads:', heads_pt)

cfgs = [p for p in INPUT.rglob('config.json')
        if 'qwen' in str(p).lower() and (p.parent/'model.safetensors.index.json').exists()]
BASE = cfgs[0].parent
print('base:', BASE)

tok = AutoTokenizer.from_pretrained(str(BASE))
if tok.pad_token is None: tok.pad_token = tok.eos_token
bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                         bnb_4bit_compute_dtype=torch.float16,
                         bnb_4bit_use_double_quant=True)
back = AutoModelForCausalLM.from_pretrained(str(BASE), quantization_config=bnb,
                                            device_map={'': 0}, torch_dtype=torch.float16)
back = PeftModel.from_pretrained(back, str(adapter))
model = RiskAssessor(back, back.config.hidden_size).cuda().eval()
sd = torch.load(str(heads_pt), map_location='cpu')
missing = model.heads.load_state_dict(
    {k.replace('heads.',''): v for k, v in sd.items()} if any(k.startswith('heads.') for k in sd) else sd,
    strict=False)
print('head load:', missing)
model.heads.float()

out = []
with torch.no_grad():
    for i in range(0, len(rows), 8):
        b = rows[i:i+8]
        enc = tok([build_prompt(r) for r in b], return_tensors='pt', padding=True,
                  truncation=True, max_length=384).to('cuda')
        lg = model(enc['input_ids'], enc['attention_mask'])
        for name in ('need_curator','needs_correction'):
            pass
        p_nc = torch.softmax(lg['need_curator'].float(), -1)[:, TARGETS['need_curator'].index('YES')]
        p_ncorr = torch.softmax(lg['needs_correction'].float(), -1)[:, TARGETS['needs_correction'].index('YES')]
        for j, r in enumerate(b):
            out.append({'record_id': r['record_id'],
                        'need_curator_prob': round(float(p_nc[j]), 6),
                        'needs_correction_prob': round(float(p_ncorr[j]), 6)})
        if i % 40 == 0: print('scored', i + len(b))

with open(WORK/'govbench_need_curator_probs.jsonl','w',encoding='utf-8') as f:
    for r in out: f.write(json.dumps(r, ensure_ascii=False)+'\\n')
print('WROTE', len(out), 'rows')
print('prob stats: min %.4f max %.4f mean %.4f' % (
    min(r['need_curator_prob'] for r in out), max(r['need_curator_prob'] for r in out),
    sum(r['need_curator_prob'] for r in out)/len(out)))
'''


def main() -> int:
    push = "--no-push" not in sys.argv
    (PKG / "dataset-metadata.json").write_text(json.dumps({
        "title": "Risk Assessor GovBench 77", "id": DATA_SLUG,
        "licenses": [{"name": "CC-BY-4.0"}], "isPrivate": True}, indent=2) + "\n")
    KERNEL.mkdir(parents=True, exist_ok=True)
    nb = {"cells": [{"cell_type": "code", "execution_count": None, "metadata": {},
                     "outputs": [], "source": CODE.strip().splitlines(keepends=True)}],
          "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python",
                                      "name": "python3"},
                       "language_info": {"name": "python", "version": "3.11"}},
          "nbformat": 4, "nbformat_minor": 5}
    (KERNEL / "govbench_infer.ipynb").write_text(json.dumps(nb, ensure_ascii=False, indent=1))
    (KERNEL / "kernel-metadata.json").write_text(json.dumps({
        "id": KERNEL_SLUG, "title": "Risk Assessor V23 GovBench",
        "code_file": "govbench_infer.ipynb", "language": "python", "kernel_type": "notebook",
        "is_private": True, "enable_gpu": True, "enable_internet": False,
        "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [DATA_SLUG, DEPS_SLUG], "model_sources": [MODEL_SOURCE],
        "kernel_sources": [TRAIN_KERNEL], "competition_sources": []}, indent=2) + "\n")
    print("owner:", OWNER, "\ndataset:", DATA_SLUG, "\nkernel:", KERNEL_SLUG)
    if not push:
        return 0
    listed = subprocess.run(["kaggle", "datasets", "list", "-m", "-s",
                             DATA_SLUG.split("/")[1]], capture_output=True, text=True)
    cmd = (["kaggle", "datasets", "version", "-p", str(PKG), "-m", "govbench 77", "-r", "zip"]
           if DATA_SLUG in (listed.stdout or "") else
           ["kaggle", "datasets", "create", "-p", str(PKG), "-r", "zip"])
    r = subprocess.run(cmd, capture_output=True, text=True)
    print((r.stdout or r.stderr).strip()[:500])
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
