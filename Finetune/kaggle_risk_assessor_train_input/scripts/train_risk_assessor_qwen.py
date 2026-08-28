#!/usr/bin/env python3
"""Train the Qwen2.5-3B-Instruct multi-task Risk Assessor on frozen dataset V2.1.

Runs unchanged on a Kaggle T4 (4-bit QLoRA) and on CPU with a tiny model for smoke tests.

    python scripts/train_risk_assessor_qwen.py --smoke --base-model <tiny> --no-4bit
    python scripts/train_risk_assessor_qwen.py --data-dir /kaggle/input/... --epochs 3

The dev set is scored every epoch, and `need_curator` gets a full precision/recall sweep
because the routing benchmark needs an operating point, not an argmax.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.utils.data import DataLoader, Dataset

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from risk_assessor_model import (  # noqa: E402
    IGNORE, TARGETS, LossConfig, RiskAssessor, build_prompt, class_weights_from,
    encode_labels, load_jsonl,
)


def set_seed(s: int) -> None:
    random.seed(s), np.random.seed(s), torch.manual_seed(s)
    torch.cuda.manual_seed_all(s)


class RiskDataset(Dataset):
    def __init__(self, rows, tok, max_len):
        self.rows, self.tok, self.max_len = rows, tok, max_len

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        r = self.rows[i]
        enc = self.tok(build_prompt(r), truncation=True, max_length=self.max_len)
        return {"input_ids": enc["input_ids"], "labels": encode_labels(r)}


def collate(batch, pad_id):
    n = max(len(b["input_ids"]) for b in batch)
    ids, mask = [], []
    for b in batch:
        k = n - len(b["input_ids"])
        # RIGHT padding: the model reads the last attended position, so pads must trail.
        ids.append(b["input_ids"] + [pad_id] * k)
        mask.append([1] * len(b["input_ids"]) + [0] * k)
    out = {"input_ids": torch.tensor(ids), "attention_mask": torch.tensor(mask)}
    out["labels"] = {t: torch.tensor([b["labels"][t] for b in batch]) for t in TARGETS}
    return out


# --------------------------------------------------------------------------- metrics


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def head_metrics(name, logits, labels):
    classes = TARGETS[name]
    keep = labels != IGNORE
    if keep.sum() == 0:
        return None
    y, pred = labels[keep], logits[keep].argmax(-1)
    acc = float((y == pred).float().mean())
    per, f1s = {}, []
    for ci, cname in enumerate(classes):
        tp = int(((pred == ci) & (y == ci)).sum())
        fp = int(((pred == ci) & (y != ci)).sum())
        fn = int(((pred != ci) & (y == ci)).sum())
        p, r, f = prf(tp, fp, fn)
        per[cname] = {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f, 4),
                      "support": int((y == ci).sum())}
        f1s.append(f)
    return {"n": int(keep.sum()), "accuracy": round(acc, 4),
            "macro_f1": round(sum(f1s) / len(f1s), 4), "per_class": per}


def threshold_sweep(probs, labels):
    """Precision/recall for `need_curator` across every operating point.

    Routing is a decision with asymmetric cost - a wrong YES buys a wasted API call, a wrong
    NO leaves a broken transcript - so the benchmark needs the whole curve, not argmax.
    """
    keep = labels != IGNORE
    if keep.sum() == 0:
        return None
    p1, y = probs[keep][:, 1].numpy(), (labels[keep] == 1).numpy().astype(int)
    rows = []
    for t in [i / 20 for i in range(1, 20)]:
        pred = (p1 >= t).astype(int)
        tp = int(((pred == 1) & (y == 1)).sum())
        fp = int(((pred == 1) & (y == 0)).sum())
        fn = int(((pred == 0) & (y == 1)).sum())
        pr, rc, f1 = prf(tp, fp, fn)
        rows.append({"threshold": round(t, 3), "precision": round(pr, 4),
                     "recall": round(rc, 4), "f1": round(f1, 4),
                     "routed_fraction": round(float(pred.mean()), 4), "tp": tp, "fp": fp, "fn": fn})
    order = np.argsort(-p1)
    ys = y[order]
    tps = np.cumsum(ys)
    precs = tps / np.arange(1, len(ys) + 1)
    ap = float((precs * ys).sum() / max(1, ys.sum()))
    best = max(rows, key=lambda r: r["f1"])
    return {"average_precision": round(ap, 4), "positive_rate": round(float(y.mean()), 4),
            "best_f1_point": best, "curve": rows}


@torch.no_grad()
def evaluate(model, loader, device):
    model.eval()
    L = {t: [] for t in TARGETS}
    Y = {t: [] for t in TARGETS}
    for b in loader:
        ids, mask = b["input_ids"].to(device), b["attention_mask"].to(device)
        out = model(ids, mask)
        for t in TARGETS:
            L[t].append(out[t].detach().float().cpu())
            Y[t].append(b["labels"][t])
    res = {}
    for t in TARGETS:
        lg, y = torch.cat(L[t]), torch.cat(Y[t])
        m = head_metrics(t, lg, y)
        if m:
            res[t] = m
        if t == "need_curator":
            sweep = threshold_sweep(torch.softmax(lg, -1), y)
            if sweep:
                res[t]["threshold_sweep"] = sweep
    model.train()
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", default="Finetune/curator_finetune/data/risk_assessor_v2_1")
    ap.add_argument("--base-model", default="/kaggle/input/qwen2.5/transformers/3b-instruct/1")
    ap.add_argument("--out-dir", default="risk_assessor_qwen3b")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch-size", type=int, default=2)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--head-lr", type=float, default=1e-3)
    ap.add_argument("--max-len", type=int, default=384)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--seed", type=int, default=20260828)
    ap.add_argument("--no-4bit", action="store_true")
    ap.add_argument("--smoke", action="store_true", help="tiny subset, one epoch")
    ap.add_argument("--predict-out", default=None,
                    help="write dev need_curator probabilities for the routing benchmark")
    ap.add_argument("--accepted-only", action="store_true", default=True)
    ap.add_argument("--include-review", dest="accepted_only", action="store_false")
    a = ap.parse_args()

    os.environ.setdefault("PYTORCH_ALLOC_CONF", "expandable_segments:True")
    set_seed(a.seed)
    d = Path(a.data_dir)
    train_rows = load_jsonl(d / "train.jsonl")
    dev_rows = load_jsonl(d / "dev.jsonl")
    if a.accepted_only:
        # REVIEW records are the ones whose labels are disputed. Training on them teaches the
        # disputes; they stay available for analysis via --include-review.
        train_rows = [r for r in train_rows if r["label_status"] == "ACCEPTED"]
        dev_rows = [r for r in dev_rows if r["label_status"] == "ACCEPTED"]
    if a.smoke:
        ws = [r for r in train_rows if r["dataset"] == "workshop"][:24]
        sy = [r for r in train_rows if r["dataset"] == "synthetic_number"][:24]
        train_rows, dev_rows, a.epochs = ws + sy, dev_rows[:16], 1

    print(f"train {len(train_rows)}  dev {len(dev_rows)}", flush=True)

    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(a.base_model, trust_remote_code=True)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token

    kw: dict[str, Any] = {"trust_remote_code": True}
    if not a.no_4bit:
        from transformers import BitsAndBytesConfig
        kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.float16, bnb_4bit_use_double_quant=True)
        kw["dtype"] = torch.float16
        kw["device_map"] = {"": 0}
    base = AutoModelForCausalLM.from_pretrained(a.base_model, **kw)
    base.config.use_cache = False

    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    if not a.no_4bit:
        base = prepare_model_for_kbit_training(base, use_gradient_checkpointing=True)
        # Non-reentrant checkpointing plus explicit input grads: with a frozen quantised
        # base the checkpointed blocks receive inputs that do not require grad, and the
        # reentrant implementation then skips recomputation and saves nothing.
        base.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        base.enable_input_require_grads()
    base = get_peft_model(base, LoraConfig(
        r=a.lora_r, lora_alpha=a.lora_r * 2, lora_dropout=0.05, bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"]))

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = RiskAssessor(base, base.config.hidden_size)
    model.heads.to(device)
    if a.no_4bit:
        model.to(device)

    cw = class_weights_from(train_rows)
    loss_cfg = LossConfig(
        weights={"asr_risk": 1.0, "technical_risk": 1.0, "number_risk": 1.0,
                 "abnormal_risk": 1.0, "needs_correction": 1.5, "need_curator": 2.0},
        class_weights=cw)
    print("class weights:", {k: [round(float(x), 3) for x in v] for k, v in cw.items()}, flush=True)

    dl = DataLoader(RiskDataset(train_rows, tok, a.max_len), batch_size=a.batch_size,
                    shuffle=True, collate_fn=lambda b: collate(b, tok.pad_token_id))
    dev_dl = DataLoader(RiskDataset(dev_rows, tok, a.max_len), batch_size=a.batch_size * 2,
                        shuffle=False, collate_fn=lambda b: collate(b, tok.pad_token_id))

    lora_params = [p for n, p in model.backbone.named_parameters() if p.requires_grad]
    opt = torch.optim.AdamW(
        [{"params": lora_params, "lr": a.lr},
         {"params": model.heads.parameters(), "lr": a.head_lr}], weight_decay=0.01)
    steps = max(1, math.ceil(len(dl) / a.grad_accum) * a.epochs)
    sched = torch.optim.lr_scheduler.OneCycleLR(
        opt, max_lr=[a.lr, a.head_lr], total_steps=steps, pct_start=0.1)
    print(f"trainable LoRA tensors {len(lora_params)}, optimiser steps {steps}", flush=True)

    # `from_pretrained` hands back a model in EVAL mode, and HF applies gradient
    # checkpointing only under `self.gradient_checkpointing and self.training`. Without this
    # line checkpointing silently does nothing and a 3B backbone OOMs a 16 GB T4 - which is
    # exactly how the first Kaggle run died, with no warning anywhere.
    model.train()
    if not a.no_4bit:
        assert model.backbone.get_decoder().gradient_checkpointing, \
            "gradient checkpointing is off; this will not fit on a T4"

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    history = []
    t0 = time.perf_counter()
    for ep in range(1, a.epochs + 1):
        run, seen = 0.0, 0
        for i, b in enumerate(dl):
            ids, mask = b["input_ids"].to(device), b["attention_mask"].to(device)
            labels = {t: v.to(device) for t, v in b["labels"].items()}
            logits = model(ids, mask)
            loss, parts = loss_cfg.compute(logits, labels)
            (loss / a.grad_accum).backward()
            if (i + 1) % a.grad_accum == 0 or i + 1 == len(dl):
                torch.nn.utils.clip_grad_norm_(
                    [p for p in lora_params] + list(model.heads.parameters()), 1.0)
                opt.step()
                if sched.last_epoch < steps - 1:
                    sched.step()
                opt.zero_grad(set_to_none=True)
            run += float(loss.detach()); seen += 1
            if seen % 50 == 0:
                print(f"  ep{ep} {seen}/{len(dl)} loss {run/seen:.4f} "
                      f"{ {k: round(v,3) for k,v in parts.items()} }", flush=True)
        metrics = evaluate(model, dev_dl, device)
        history.append({"epoch": ep, "train_loss": round(run / max(1, seen), 4),
                        "dev": metrics})
        nc = metrics.get("need_curator", {})
        print(f"[epoch {ep}] loss {run/max(1,seen):.4f}  "
              f"need_curator acc {nc.get('accuracy')} macroF1 {nc.get('macro_f1')} "
              f"AP {nc.get('threshold_sweep', {}).get('average_precision')}", flush=True)
        (out / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")

    if a.predict_out:
        # The routing benchmark needs a probability per dev segment, including the REVIEW
        # records that training skipped: production routes every segment, not just the
        # ones whose labels were clean.
        all_dev = load_jsonl(d / "dev.jsonl")
        pdl = DataLoader(RiskDataset(all_dev, tok, a.max_len), batch_size=a.batch_size * 2,
                         shuffle=False, collate_fn=lambda b: collate(b, tok.pad_token_id))
        model.eval()
        probs = []
        with torch.no_grad():
            for b in pdl:
                o = model(b["input_ids"].to(device), b["attention_mask"].to(device))
                probs.append(torch.softmax(o["need_curator"].float().cpu(), -1)[:, 1])
        probs = torch.cat(probs)
        with open(a.predict_out, "w", encoding="utf-8") as fh:
            for r, pr in zip(all_dev, probs):
                fh.write(json.dumps({"record_id": r["record_id"],
                                     "need_curator_prob": round(float(pr), 6),
                                     "dataset": r["dataset"],
                                     "label": r["labels"]["need_curator"]}) + "\n")
        print(f"wrote {len(all_dev)} dev predictions to {a.predict_out}", flush=True)
        model.train()

    model.backbone.save_pretrained(out / "lora")
    torch.save(model.heads.state_dict(), out / "heads.pt")
    tok.save_pretrained(out / "tokenizer")
    (out / "train_config.json").write_text(json.dumps({
        "base_model": a.base_model, "epochs": a.epochs, "batch_size": a.batch_size,
        "grad_accum": a.grad_accum, "lr": a.lr, "head_lr": a.head_lr, "lora_r": a.lora_r,
        "max_len": a.max_len, "seed": a.seed, "four_bit": not a.no_4bit,
        "accepted_only": a.accepted_only, "targets": {k: v for k, v in TARGETS.items()},
        "loss_weights": loss_cfg.weights,
        "train_records": len(train_rows), "dev_records": len(dev_rows),
        "wall_seconds": round(time.perf_counter() - t0, 1),
    }, indent=2), encoding="utf-8")
    (out / "dev_metrics.json").write_text(
        json.dumps(history[-1]["dev"], ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved to", out, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
