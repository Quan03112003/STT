#!/usr/bin/env python3
"""Qwen2.5-3B-Instruct multi-task Risk Assessor: backbone + LoRA + six classification heads.

WHY HEADS AND NOT GENERATED JSON
--------------------------------
Two requirements decide this. (1) `need_curator` is unsupervised on the 8000 synthetic rows
and must be masked out of the loss - trivial with a per-head loss, awkward when the label is
a token span inside generated JSON. (2) The routing benchmark needs a tunable operating
point, which means a calibrated probability per segment, not a sampled word.

WHAT THE MODEL SEES
-------------------
Exactly what production has at routing time: PhoWhisper RAW, its neighbours, and the ASR
confidence when available. It never sees GOLD or the DeepSeek output - those exist only in
the labels. Feeding either would build a model that cannot run in production.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import torch
import torch.nn as nn

TARGETS: dict[str, list[str]] = {
    "asr_risk": ["LOW", "MEDIUM", "HIGH"],
    "technical_risk": ["LOW", "MEDIUM", "HIGH"],
    "number_risk": ["LOW", "MEDIUM", "HIGH"],
    "abnormal_risk": ["LOW", "MEDIUM", "HIGH"],
    "needs_correction": ["NO", "YES"],
    "need_curator": ["NO", "YES"],
}
IGNORE = -100


def build_prompt(rec: dict[str, Any]) -> str:
    """Production-shaped input. GOLD and the DeepSeek output are deliberately absent."""
    conf = rec.get("confidence")
    return (
        "Đánh giá rủi ro của đoạn transcript tiếng Việt do PhoWhisper tạo ra.\n"
        f"Độ tin cậy ASR: {'không có' if conf is None else f'{float(conf):.3f}'}\n"
        f"Đoạn trước: {(rec.get('prev_raw') or '(không có)')[:300]}\n"
        f"Đoạn sau: {(rec.get('next_raw') or '(không có)')[:300]}\n"
        f"ĐOẠN CẦN ĐÁNH GIÁ:\n{rec['text_raw']}"
    )


def encode_labels(rec: dict[str, Any]) -> dict[str, int]:
    """Label ids, with IGNORE wherever this record does not supervise that target."""
    trainable = set(rec.get("trainable_targets") or list(TARGETS))
    out = {}
    for name, classes in TARGETS.items():
        v = rec["labels"].get(name)
        out[name] = classes.index(v) if (name in trainable and v in classes) else IGNORE
    return out


class RiskAssessor(nn.Module):
    """Causal backbone + one linear head per target, read off the last real token."""

    def __init__(self, backbone, hidden_size: int, dropout: float = 0.1):
        super().__init__()
        self.backbone = backbone
        # `backbone.model` is NOT the transformer trunk once PEFT has wrapped the causal LM -
        # it resolves to the LM and returns CausalLMOutputWithPast, which has no
        # last_hidden_state. `get_decoder()` is the stable API across plain, PEFT-wrapped and
        # quantised models; running the trunk directly also skips the lm_head projection,
        # which for a 152k vocab is a large matmul this model never uses.
        self._trunk = backbone.get_decoder() if hasattr(backbone, "get_decoder") else None
        self.dropout = nn.Dropout(dropout)
        # fp32 heads on top of a 4-bit backbone: the heads are tiny and quantising them
        # would throw away exactly the precision the routing threshold is read from.
        self.heads = nn.ModuleDict({
            name: nn.Linear(hidden_size, len(classes), dtype=torch.float32)
            for name, classes in TARGETS.items()})

    def forward(self, input_ids, attention_mask):
        if self._trunk is not None:
            h = self._trunk(input_ids=input_ids, attention_mask=attention_mask
                            ).last_hidden_state
        else:
            h = self.backbone(input_ids=input_ids, attention_mask=attention_mask,
                              output_hidden_states=True).hidden_states[-1]
        # Left/right padding safe: take the last position that is actually attended to.
        idx = attention_mask.sum(dim=1) - 1
        pooled = h[torch.arange(h.size(0), device=h.device), idx]
        pooled = self.dropout(pooled).float()
        return {name: head(pooled) for name, head in self.heads.items()}


@dataclass
class LossConfig:
    """Per-target weights. Synthetic-heavy targets are not down-weighted here; imbalance is
    handled by class weights instead, so the weight stays a statement about task priority."""

    weights: dict[str, float]
    class_weights: dict[str, torch.Tensor] | None = None

    def compute(self, logits: dict[str, torch.Tensor], labels: dict[str, torch.Tensor]):
        total = torch.zeros((), device=next(iter(logits.values())).device)
        parts: dict[str, float] = {}
        for name in TARGETS:
            y = labels[name]
            if (y != IGNORE).sum() == 0:
                continue
            cw = None if self.class_weights is None else self.class_weights.get(name)
            if cw is not None:
                cw = cw.to(logits[name].device, dtype=logits[name].dtype)
            loss = nn.functional.cross_entropy(
                logits[name], y, weight=cw, ignore_index=IGNORE)
            total = total + self.weights.get(name, 1.0) * loss
            parts[name] = float(loss.detach())
        return total, parts


def class_weights_from(rows: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
    """Inverse-frequency weights, normalised to mean 1 so the loss scale stays comparable.

    Without these the heads chase the majority class: `abnormal_risk` HIGH is 49 of 477 real
    records, and an unweighted head reaches 90% accuracy by never predicting it.
    """
    out = {}
    for name, classes in TARGETS.items():
        counts = [0] * len(classes)
        for r in rows:
            if name in set(r.get("trainable_targets") or list(TARGETS)):
                v = r["labels"].get(name)
                if v in classes:
                    counts[classes.index(v)] += 1
        if sum(counts) == 0:
            continue
        w = torch.tensor([(sum(counts) / (len(classes) * c)) if c else 0.0 for c in counts],
                         dtype=torch.float32)
        nz = w[w > 0]
        out[name] = w / nz.mean() if len(nz) else w
    return out


def load_jsonl(path) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]
