# Methodology

```text
Frozen transcript → production 7.5-minute blocks → production FactExtractor
→ multilingual semantic embeddings + evidence/type/attribute safeguards
→ one-to-one Hungarian assignment → metrics and failure labels
```

The matcher configuration is frozen in the run manifest before inference. A prediction can match
at most one Golden fact. Metrics are Fact precision/recall/F1, five-type macro-F1, hallucination,
miss, owner, due-date, number and evidence-grounding accuracy. Failures use the required labels.
No threshold is calibrated on the frozen test rows.

