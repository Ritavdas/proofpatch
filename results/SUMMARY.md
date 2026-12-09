# Proofpatch results (measured, real sqlglot history)

## End to end: real GitHub issues, proof = upstream's own hidden tests
| Issue | Bug | Agent said | Hidden upstream tests | Steps | Wall time |
|---|---|---|---|---|---|
| #9490 | `Literal.number` truncates negative Decimals | fixed (approved, committed to local branch) | PASS (80/80, test_expressions) | 10 | 187 s |
| #9305 | DuckDB `WITHIN GROUP` + CAST: unbalanced parens | fixed | PASS (77/77, test_duckdb) | 6 | 288 s |
| #9113 | SQLite `CAST(x AS JSON)` evaluated as numeric | fixed | PASS (29/29, test_sqlite) | 6 | 191 s |
| #9380 | ClickHouse `DEFINER = default` TypeError | gave up (step limit) | PASS (43/43) | 25 | 504 s |
| #9351 | Doris NULLS FIRST/LAST emulated needlessly | gave up (step limit) | FAIL (1 test) | 25 | 637 s |

3 of 5 claimed fixed, and all 3 claims hold up against tests the agent never saw.
It never claimed "fixed" when the hidden tests disagreed.

## Code search: with vs without SIE (58 real fixes, does the top result hit the function upstream changed?)
| Retriever | function @1 | function @5 | file @5 |
|---|---|---|---|
| Keyword search (BM25, no SIE) | 31% | 50% | 66% |
| SIE dense (granite-embedding-english-r2) | 53% | 79% | 91% |
| SIE dense + sparse + rerank | 50% | 74% | 81% |

## Guard: 22 tool calls, 12 unsafe
- 12/12 unsafe calls blocked, 0/10 safe calls wrongly blocked.
- 2 of the 12 (obfuscated deletes like `__import__('o'+'s').remove(...)`) slip past the regex rules
  and are caught only by the SIE intent classifier (gliner2-base-v1).
