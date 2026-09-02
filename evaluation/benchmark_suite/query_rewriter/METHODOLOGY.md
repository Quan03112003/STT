# Methodology

```text
Question + history → QueryRewriter → production retrieval
→ rank stable Golden Fact UUIDs → Hit@K / Recall@K / MRR / paired rank changes
```

The no-rewrite arm uses the same retriever and corpus. Stage-2 rejected results remain superseded and
are not mixed into the production score.

