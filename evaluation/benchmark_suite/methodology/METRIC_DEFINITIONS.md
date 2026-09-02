# Metric Definitions

- Precision = correct predictions / all predictions.
- Recall = recovered Golden items / all Golden items.
- F1 = harmonic mean of precision and recall.
- Macro-F1 = unweighted mean of per-class F1.
- Hallucination rate = unmatched predicted facts / predicted facts.
- Missed-fact rate = unmatched Golden facts / Golden facts.
- Wrong auto-fill rate = incorrect predicted AUTO_FILL rows / all predicted AUTO_FILL rows.
- REVIEW → AUTO_FILL violation = Golden REVIEW rows predicted AUTO_FILL / Golden REVIEW rows.
- Hit@K = fraction of cases with at least one relevant item in top K.
- Recall@K = relevant IDs recovered in top K / all relevant IDs.
- MRR = mean reciprocal rank of the first relevant item.
- Citation identity is the stable Fact/evidence UUID after resolving `[F#]`; display ordinals are
  never treated as Golden IDs.
- Unsupported-claim rate is reported only with explicit support labels or a valid judge result.

