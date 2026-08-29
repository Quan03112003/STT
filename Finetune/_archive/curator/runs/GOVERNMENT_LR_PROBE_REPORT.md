# Government Learning-Rate Probe — prepared, not run

**Question:** did Government V1/V2 fail mainly because the continual update was too weak?

**Design:** V2 config, only `learning_rate` changed. Both probes start independently from
checkpoint-22 (`fallback → Probe A`, `fallback → Probe B`), never chained.

| | value |
|---|---|
| parent adapter | `runs/fallbacks/curator_stage1_it85_checkpoint22` |
| parent SHA256 | `808ac7fc0fb3d78643f8d0d19df17c4e69b179bd6aed23e7628fb443b5207ba8` ✓ |
| train dataset | `data/curator_government_v2_train/train_sft.jsonl` |
| train SHA256 | `c53107ae0ccb3a434114d1daacc10d294e30a52a9f18db88bfc4d83f1f9b9e1b` ✓ unchanged |
| train / dev examples | 71 (269 gov pairs) / 12 (88 pairs) |
| epochs / eff. batch / steps | 2 / 16 / 10 |
| LoRA | r16 α32 drop0.05 · q,k,v,o |
| Probe A LR | 3e-5 |
| Probe B LR | 1e-4 |
| selection set | Government DEV — benchmark NOT used (S9/S15) |

## Status

`PREPARED_NOT_RUN`. No Kaggle API credentials exist on this machine
(`~/.kaggle/kaggle.json` absent, no `KAGGLE_*` in `.env`), so STEPS 7–13 did not execute.
Everything through STEP 6 is complete and verified.

## Fallback DEV baseline (already measured, same evaluator, same DEV set)

| metric | checkpoint-22 |
|---|---|
| DEV WER | 0.05743 |
| DEV CER | 0.05037 |
| structure / count / id / order | 1.0 / 1.0 / 1.0 / 1.0 |
| severe hallucinations | 2 |
| unsupported entity insertions | 2 |

Note the incumbent is not clean on DEV either (2 severe), so the zero-tolerance gate as
written rejects checkpoint-22 too. Only relative comparison is meaningful.

## To resume

Set Kaggle credentials, then push and run one at a time (never concurrently).
