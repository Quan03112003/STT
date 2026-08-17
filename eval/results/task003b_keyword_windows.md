# TASK-003b — Keyword window evaluation

Run on 2026-08-17 against 15 real audio jobs. The evaluation called only
`ConclusionConsolidator.tim_cua_so()` locally; it did not call an LLM or print transcript text.

| Job | Segments | Windows before | Windows after |
|---|---:|---:|---:|
| `320e92d4` | 138 | 0 | 2 |
| `ec897697` | 36 | 0 | 0 |
| `3ffdfaeb` | 136 | 3 | 7 |
| `61c85a52` | 102 | 2 | 4 |
| `9944f34a` | 81 | 1 | 1 |
| `5728d4cf` | 31 | 0 | 2 |
| `8cdc9027` | 80 | 0 | 2 |
| `76566f7c` | 4 | 1 | 1 |
| `470f406d` | 8 | 0 | 0 |
| `c49c6cf9` | 6 | 0 | 0 |
| `e1ee8529` | 9 | 0 | 0 |
| `e7a1fa69` | 12 | 1 | 1 |
| `0521bbb8` | 12 | 1 | 1 |
| `ecf91752` | 1 | 1 | 0 |
| `cec1f57f` | 1 | 0 | 0 |
| **Total** | **767** | **11** | **21** |

“Before” reproduces the prior accent-stripping plus substring matcher. “After” uses opt-in
`đ → d`, word-boundary matching, and the TASK-003b false-positive disambiguation.
