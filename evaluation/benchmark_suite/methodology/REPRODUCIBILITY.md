# Reproducibility

Every new run freezes dataset SHA256, Git commit, backend/model, configuration, timestamp and,
for RAG, corpus checksum and judge model. Results are append/checkpoint based and never overwrite
an older run directory. Python entry points are run from the repository root with `PYTHONPATH=.`.

External LLM runs require explicit authorization to transmit benchmark content. RAGAS additionally
requires a valid Human Golden contract and judge configuration. Blocked runs retain a manifest and
an exact blocker rather than substituting cached or fake scores.

