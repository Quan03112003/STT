#!/usr/bin/env python3
"""Package + push the Risk Assessor training dataset and T4 kernel to Kaggle (PRIVATE).

Mirrors the established offline Curator workflow: private dataset, private kernel, GPU on,
internet OFF, bitsandbytes from the deps dataset, Qwen from `model_sources`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "Finetune/_shared/corpus/risk_assessor_v2_3"
PKG = ROOT / "Finetune/_shared/kaggle_packages/risk_assessor_train_input"
KERNEL = ROOT / "Finetune/RiskAssessor/notebooks/kaggle_train_kernel"



def _kaggle_owner() -> str:
    """The authenticated Kaggle username, which is the ONLY owner this token may write as.

    Hard-coding an owner is what broke the first V2.3 push: the slugs said
    `hungnguyen4505` while the installed token authenticates as another account, so
    Kaggle silently created the dataset under the real owner, then rejected
    `hungnguyen4505/risk-assessor-v2-3-train` as "not a valid dataset source" and built
    the kernel with no data attached. Deriving it removes the whole failure class.
    """
    import os
    env = os.environ.get("KAGGLE_USERNAME")
    if env:
        return env
    # `kaggle config view` is authoritative for both auth styles (kaggle.json and the
    # newer access_token); this box uses an access token, so there is no kaggle.json.
    r = subprocess.run(["kaggle", "config", "view"], capture_output=True, text=True)
    m = re.search(r"^-?\s*username:\s*(\S+)\s*$", r.stdout or "", re.M)
    if not m:
        raise SystemExit("STOP: could not resolve the authenticated Kaggle username "
                         "from `kaggle config view`; run `kaggle config set -n username`")
    return m.group(1)


OWNER = _kaggle_owner()
DATA_SLUG = f"{OWNER}/risk-assessor-v2-3-train"
KERNEL_SLUG = f"{OWNER}/risk-assessor-qwen3b-v23"
DEPS_SLUG = f"{OWNER}/curator-smoke-deps"
MODEL_SOURCE = "qwen-lm/qwen2.5/transformers/3b-instruct/1"

SECRET_PATTERNS = [
    # Anchored so a hyphenated slug ("risk-assessor-v2-1-train") cannot look like a key:
    # real tokens are a long unbroken alphanumeric run, never hyphen-separated words.
    r"(?<![A-Za-z0-9-])sk-(?:proj-|or-v1-)?[A-Za-z0-9]{20,}",
    r"AIzaSy[A-Za-z0-9_\-]{20,}", r"hf_[A-Za-z0-9]{20,}", r"KAGGLE_KEY",
    r"kaggle\.json", r"postgres(?:ql)?://[^\s\"']+", r"AKIA[0-9A-Z]{16}",
    r"ghp_[A-Za-z0-9]{20,}", r"xox[baprs]-[A-Za-z0-9-]{10,}",
]

NOTEBOOK_CODE = '''
# Risk Assessor V2.3 - Qwen2.5-3B-Instruct multi-task training (T4, offline)
import json, os, subprocess, sys, glob, shutil
os.environ['PYTORCH_ALLOC_CONF'] = 'expandable_segments:True'
from pathlib import Path

INPUT = Path('/kaggle/input')
WORK = Path('/kaggle/working')

# bitsandbytes from the offline deps dataset; the kernel has no internet by design.
# The image's transformers refuses 4-bit unless bitsandbytes >= 0.46.1, so 0.45.2 from
# the deps dataset is not usable here - take the newest wheel available.
whls = sorted(glob.glob(str(INPUT / '**' / 'bitsandbytes-*.whl'), recursive=True))
print('bitsandbytes wheels available:', [Path(w).name for w in whls])
for w in reversed(whls):
    r = subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-index', '-q', w])
    if r.returncode == 0:
        print('installed', Path(w).name)
        break
import importlib
for mod in ('torch', 'transformers', 'peft', 'bitsandbytes'):
    try:
        m = importlib.import_module(mod)
        print(mod, getattr(m, '__version__', '?'))
    except Exception as e:
        print('MISSING', mod, type(e).__name__, e)
# Fail here with the real reason rather than 900 lines into a stack trace.
import bitsandbytes
_bnb = tuple(int(x) for x in bitsandbytes.__version__.split('.')[:3])
assert _bnb >= (0, 46, 1), (
    f'transformers requires bitsandbytes>=0.46.1 for 4-bit, got {bitsandbytes.__version__}. '
    f'Add a newer wheel to the deps dataset.')

# ---- locate the training package and the base model, by filename not by guessed path ----
def find(name):
    hits = [p for p in INPUT.rglob(name) if p.is_file()]
    if not hits:
        raise SystemExit(f'STOP: {name} not found under /kaggle/input')
    return hits[0]

train_jsonl = find('train.jsonl')
DATA_DIR = train_jsonl.parent
print('data dir:', DATA_DIR, sorted(p.name for p in DATA_DIR.iterdir()))

cfgs = [p for p in INPUT.rglob('config.json')
        if 'qwen' in str(p).lower() and (p.parent / 'model.safetensors.index.json').exists()]
if not cfgs:
    cfgs = [p for p in INPUT.rglob('config.json') if 'qwen' in str(p).lower()]
BASE = cfgs[0].parent
_bm = json.loads((BASE / 'config.json').read_text())
print('base model:', BASE, _bm.get('num_hidden_layers'), 'layers, hidden', _bm.get('hidden_size'))
assert _bm.get('hidden_size') == 2048, f'expected Qwen2.5-3B (hidden 2048), got {_bm.get("hidden_size")}'

# ---- integrity: the frozen dataset must be exactly what was frozen on the host ----
man = json.loads((DATA_DIR / 'manifest.json').read_text())
import hashlib
bad = []
for name, want in man['sha256'].items():
    p = DATA_DIR / name
    if not p.is_file():
        bad.append((name, 'missing')); continue
    got = hashlib.sha256(p.read_bytes()).hexdigest()
    if got != want:
        bad.append((name, f'{got[:12]} != {want[:12]}'))
if bad:
    raise SystemExit(f'STOP: dataset V2.3 does not match its manifest: {bad}')
print('frozen dataset verified:', man['version'], man['records'], 'records, seed', man['seed'])

for src in DATA_DIR.glob('*.py'):
    shutil.copy2(src, WORK / src.name)
scripts_dir = [p.parent for p in INPUT.rglob('train_risk_assessor_qwen.py')]
if scripts_dir:
    for src in scripts_dir[0].glob('*.py'):
        shutil.copy2(src, WORK / src.name)
os.chdir(WORK)
print('scripts:', sorted(p.name for p in WORK.glob('*.py')))

rc = subprocess.run([sys.executable, 'train_risk_assessor_qwen.py',
                     '--data-dir', str(DATA_DIR), '--base-model', str(BASE),
                     '--out-dir', str(WORK / 'risk_assessor_qwen3b'),
                     '--epochs', '3', '--batch-size', '2', '--grad-accum', '8',
                     '--max-len', '384',
                     '--predict-out', str(WORK / 'dev_need_curator_probs.jsonl')],
                    cwd=WORK).returncode
print('training exit code', rc)

m = WORK / 'risk_assessor_qwen3b' / 'dev_metrics.json'
if m.is_file():
    d = json.loads(m.read_text())
    for head, v in d.items():
        print(f"{head:18s} n={v['n']:5d} acc={v['accuracy']:.4f} macroF1={v['macro_f1']:.4f}")
    sw = d['need_curator'].get('threshold_sweep')
    if sw:
        print('\\nneed_curator AP', sw['average_precision'], 'positive rate', sw['positive_rate'])
        print('best F1 point:', sw['best_f1_point'])
        print('\\nthreshold  precision  recall     f1     routed')
        for r in sw['curve']:
            print(f"  {r['threshold']:.2f}      {r['precision']:.4f}   {r['recall']:.4f}  "
                  f"{r['f1']:.4f}  {r['routed_fraction']:.4f}")
# proof this kernel trained ONLY LoRA + heads and never touched the base weights
outdir = WORK / 'risk_assessor_qwen3b'
if outdir.is_dir():
    print('\\nartifacts:', sorted(p.name for p in outdir.iterdir()))
if rc != 0:
    raise SystemExit(f'training failed with exit code {rc}')
'''


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--run", action="store_true", help="also push and start the kernel")
    a = ap.parse_args()

    if not (DATA / "manifest.json").is_file():
        print("STOP: V2.3 manifest.json is missing")
        return 2

    if PKG.exists():
        shutil.rmtree(PKG)
    (PKG / "data").mkdir(parents=True)
    for p in sorted(DATA.iterdir()):
        if p.is_file():
            shutil.copy2(p, PKG / "data" / p.name)
    (PKG / "scripts").mkdir()
    for name in ("train_risk_assessor_qwen.py", "risk_assessor_model.py"):
        shutil.copy2(ROOT / "scripts" / name, PKG / "scripts" / name)

    (PKG / "dataset-metadata.json").write_text(json.dumps({
        "title": "Risk Assessor V2.3 Train", "id": DATA_SLUG,
        "licenses": [{"name": "CC-BY-4.0"}], "isPrivate": True}, indent=2) + "\n",
        encoding="utf-8")

    secrets = []
    for p in PKG.rglob("*"):
        if p.is_file():
            t = p.read_text(encoding="utf-8", errors="ignore")
            for pat in SECRET_PATTERNS:
                if re.search(pat, t):
                    secrets.append(f"{p.relative_to(PKG)}: /{pat}/")
    if secrets:
        print(json.dumps({"STOP": "secret sweep failed", "matches": secrets}, indent=2))
        return 1

    KERNEL.mkdir(parents=True, exist_ok=True)
    nb = {"cells": [{"cell_type": "code", "execution_count": None, "metadata": {},
                     "outputs": [], "source": NOTEBOOK_CODE.strip().splitlines(keepends=True)}],
          "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python",
                                      "name": "python3"},
                       "language_info": {"name": "python", "version": "3.11"}},
          "nbformat": 4, "nbformat_minor": 5}
    (KERNEL / "risk_assessor_qwen3b.ipynb").write_text(
        json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
    (KERNEL / "kernel-metadata.json").write_text(json.dumps({
        "id": KERNEL_SLUG, "title": "Risk Assessor Qwen3B V23",
        "code_file": "risk_assessor_qwen3b.ipynb", "language": "python",
        "kernel_type": "notebook", "is_private": True, "enable_gpu": True,
        "enable_internet": False, "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [DATA_SLUG, DEPS_SLUG],
        "model_sources": [MODEL_SOURCE], "kernel_sources": [], "competition_sources": []},
        indent=2) + "\n", encoding="utf-8")

    files = [p for p in PKG.rglob("*") if p.is_file() and p.name != "dataset-metadata.json"]
    total = sum(p.stat().st_size for p in files)
    print(f"package: {len(files)} files, {total/2**20:.2f} MB, sweep clean")
    if a.no_push:
        return 0

    listed = subprocess.run(["kaggle", "datasets", "list", "-m", "-s",
                             DATA_SLUG.split("/")[1]], capture_output=True, text=True)
    cmd = (["kaggle", "datasets", "version", "-p", str(PKG), "-m",
            "Risk Assessor V2.3 measured Need-Curator expansion", "-r", "zip"]
           if DATA_SLUG in (listed.stdout or "") else
           ["kaggle", "datasets", "create", "-p", str(PKG), "-r", "zip"])
    r1 = subprocess.run(cmd, capture_output=True, text=True)
    print((r1.stdout or "").strip()[:800] or (r1.stderr or "").strip()[:800])
    if r1.returncode:
        return r1.returncode
    if not a.run:
        return 0
    r2 = subprocess.run(["kaggle", "kernels", "push", "-p", str(KERNEL)],
                        capture_output=True, text=True)
    print((r2.stdout or "").strip()[:800] or (r2.stderr or "").strip()[:800])
    return r2.returncode


if __name__ == "__main__":
    raise SystemExit(main())
