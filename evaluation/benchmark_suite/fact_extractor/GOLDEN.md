# Golden

- File: `golden/fact_extractor_golden_v2_closed_world.jsonl`
- Schema: `fact_extractor_golden_v2`
- Size: 30 meetings, 20,794 segments, 778 facts
- SHA256: `5c15b8e540cc0c2ad9169ee8cfb972b1beffcbe84e6c665fdd83e47554799f29`
- Source: `/Users/hunggoodboy/Downloads/VinaVoice_FactExtractor_Golden_v2_ClosedWorld/`
- Validator: 0 errors; every fact has valid type and transcript-traceable evidence
- Status: closed-world benchmark-ready, but not strict human-only taxonomy Gold

The five labels mean: `decision` = settled choice; `commitment` = assigned action;
`risk` = stated obstacle; `open_question` = unresolved question; `info` = salient background.
The 409 added facts were grounded in human minutes/manual alignment, but their five-way type was
AI-mapped. Never relabel or remove facts because a test run scores poorly.

