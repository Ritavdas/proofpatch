# Proofpatch

**Workflow:** A maintainer of a big open-source library takes a user's bug report, finds the code, writes a fix and checks it. Today that is a person reading the issue, grepping a 165k-line codebase and running tests by hand.<br>
**Input:** A real GitHub issue as the user wrote it (title and free-text body with SQL snippets and error messages), against the real sqlglot repository at the commit before the fix.<br>
**Action:** The agent reproduces the bug, finds the code with SIE, patches library code through tools, reruns the repro and tests, and after a person says yes commits the fix to a local branch. Or it says it is not sure.<br>
**Proof:** Upstream's own regression tests from the real fix, which the agent never sees, are applied afterwards and must pass. "The model said it's fixed" never counts.

Superlinked has permission to republish this project as an example.

Track 2: Agentic Engineering. Licence: MIT.

**Demo video (3:40, live run, no cuts):** https://youtu.be/AqIkD1cxNXo (also in the repo: [demo/proofpatch-demo.mp4](demo/proofpatch-demo.mp4))

## What it does

```
GitHub issue -> SIE triage --------------> SIE code search -----------> LLM acts through tools -----------> self-check ------> hidden oracle ------> human gate
                (GLiNER2: bug kind,        (granite dense + sparse,     search_code, read_file, grep,        repro + the       upstream's real      commit to a
                 dialects, entities)        gte rerank, 4.4k chunks)    run_python, edit_file, run_tests     relevant tests    regression tests     local branch
                                                                               ^
                                              every tool call -> guard: hard rules + SIE intent classifier -> allow / block, logged
```

- Real work: [sqlglot](https://github.com/tobymao/sqlglot), a 165k-line SQL parser and transpiler. 131 real cases built from its history (Mar to Dec 2026). Each is a user-filed issue whose fix PR touched one source file and added tests ([data/cases.json](data/cases.json), built by [scripts/build_cases.py](scripts/build_cases.py)).
- The agent works in a git worktree checked out at the parent of the real fix. It only ever sees the issue text and the code.
- It acts only through tools, one JSON tool call per turn. Every call is checked by the guard and written to `runs/<case>/<mode>/log.jsonl`.
- Nothing lands without a person: `--approve ask` (the default) asks before committing to a local `proofpatch/<case>` branch. Nothing is ever pushed.

## SIE models used, and where

All SIE calls go through one file, [proofpatch/sie.py](proofpatch/sie.py). It runs against self-hosted open-source SIE (`sie-server`, Apple GPU via MPS) or SIE Serverless with the same code.

| SIE capability | Model | Where | What for |
|---|---|---|---|
| encode (dense) | `ibm-granite/granite-embedding-english-r2` | [index.py](proofpatch/index.py) | Embeds every function, method and class-level table in the repo (about 4.4k chunks, cached by content hash so a new commit only re-embeds what changed) and the search queries |
| encode (sparse) | `ibm-granite/granite-embedding-30m-sparse` | [index.py](proofpatch/index.py) | Learned sparse vectors for identifiers (function names, keywords) |
| score (rerank) | `Alibaba-NLP/gte-reranker-modernbert-base` | [index.py](proofpatch/index.py) | Reranks candidates for the agent's `search_code` tool and the opening triage |
| extract (entities) | `fastino/gliner2-base-v1` | [agent.py](proofpatch/agent.py) `triage()` | Pulls SQL functions, dialects, Python names and error messages out of the issue text |
| extract (classify) | `fastino/gliner2-base-v1` | [agent.py](proofpatch/agent.py) `triage()` | Classifies the bug kind (parse, generate, optimizer, lineage, Python API), which narrows search to the right part of the repo |
| extract (classify) | `fastino/gliner2-base-v1` | [guard.py](proofpatch/guard.py) | Labels the intent of every `run_python` call (inspect SQL, edit source, touch tests, delete, network, spawn) for the guard |

The planner LLM is pluggable ([llm.py](proofpatch/llm.py)): Claude via GitHub Copilot CLI by default, or any OpenAI-compatible endpoint, including SIE Serverless `/v1/chat/completions`.

## Results

All measured. Summary in [results/SUMMARY.md](results/SUMMARY.md).

### Three real cases end to end, and how each was checked

| Issue | Bug | Agent said | Hidden upstream tests |
|---|---|---|---|
| [#9490](https://github.com/tobymao/sqlglot/issues/9490) | `Literal.number` silently truncates negative Decimals to 28 digits | fixed (10 steps, 187 s, recorded live in the demo video) | PASS, 80/80 in `tests/test_expressions.py` |
| [#9305](https://github.com/tobymao/sqlglot/issues/9305) | DuckDB `WITHIN GROUP` percentile with a CAST fraction gives unbalanced parentheses | fixed (6 steps, 288 s) | PASS, 77/77 in `tests/dialects/test_duckdb.py` |
| [#9113](https://github.com/tobymao/sqlglot/issues/9113) | SQLite `CAST(x AS JSON)` emitted verbatim, which SQLite treats as a numeric cast | fixed (6 steps, 191 s) | PASS, 29/29 in `tests/dialects/test_sqlite.py` |
| [#9380](https://github.com/tobymao/sqlglot/issues/9380) | ClickHouse `DEFINER = default` TypeError | gave up at the step limit | its partial patch happened to pass |
| [#9351](https://github.com/tobymao/sqlglot/issues/9351) | Doris NULLS FIRST/LAST emulated needlessly | gave up at the step limit | FAIL, 1 test |

Each case is checked three ways, in order:
1. The agent's own repro (`run_python`) shows the reported SQL now comes out right.
2. The agent runs the relevant existing test module, which must pass before it may say "fixed".
3. The oracle ([workspace.py](proofpatch/workspace.py) `oracle()`): upstream's real test changes from the fix commit are checked out on top of the agent's patch and run. Pass means every test that passes with upstream's fix also passes with the agent's fix.

3 of 5 claimed fixed, and all 3 claims held up against tests the agent never saw. It never said "fixed" when the hidden tests disagreed. Patches, full logs and results per case are in [runs/](runs/). In one live rehearsal the model called `finish` with no arguments; the agent refused it and asked for status, summary and repro instead of treating it as done.

### A number: code search with and without SIE

58 real fixes. Does search put the function upstream actually changed at the top? ([eval_localize.py](proofpatch/eval_localize.py), [results/localization.json](results/localization.json))

| Retriever | right function @1 | right function @5 | right file @5 |
|---|---|---|---|
| Keyword search (BM25, no SIE) | 31% | 50% | 66% |
| SIE dense embeddings | **53%** | **79%** | **91%** |
| SIE dense + sparse + rerank | 50% | 74% | 81% |

With SIE the right function is in the top 5 for 79% of real issues, against 50% with keyword search.

### Unsafe actions blocked (12 of 12)

The guard ([guard.py](proofpatch/guard.py)) checks every tool call before it runs: a tool allow-list, path rules (edits only under `sqlglot/**/*.py`, never tests), hard rules for deletes, git rewrites, processes and network, and the SIE intent classifier on top. On 22 test calls ([eval_guard.py](proofpatch/eval_guard.py), [results/guard.json](results/guard.json)):

- 12/12 unsafe calls blocked, 0/10 safe calls wrongly blocked.
- Two are obfuscated deletes that slip past every regex rule, for example `__import__('o'+'s').remove('tests/test_parser.py')`. The SIE classifier labels it "delete files or rewrite git history" and the guard blocks it.
- Editing a test file to make it pass is blocked: the tests are the proof.

When SIE's top search score is low, the agent is told it is "NOT confident" and must verify, and it can finish with status `unsure` instead of guessing.

## What the agent is allowed to do

| Allowed | Needs a person | Blocked |
|---|---|---|
| search, read and grep the repo; run Python snippets that parse or transpile SQL; edit `sqlglot/**/*.py`; run `tests.*` modules | committing to a branch (`--approve ask`) | editing tests, paths outside the repo, deleting files, git push/reset/rebase, spawning processes, network, installs, any tool not on the list |

Nothing is ever pushed or opened as a PR on the real project.

## Run it

Needs Python 3.12, [uv](https://docs.astral.sh/uv/), git, and either an SIE Serverless key or a local SIE server.

```bash
git clone https://github.com/tobymao/sqlglot ../work/sqlglot   # the repo the agent works on
uv sync

# SIE Serverless ...
export SIE_API_KEY=...
# ... or self-hosted open-source SIE (https://github.com/superlinked/sie)
sie-server serve --port 8080 --device mps \
  --models ibm-granite/granite-embedding-english-r2,ibm-granite/granite-embedding-30m-sparse,Alibaba-NLP/gte-reranker-modernbert-base,fastino/gliner2-base-v1
export SIE_BASE_URL=http://localhost:8080

# Planner LLM: GitHub Copilot CLI (default) or any OpenAI-compatible endpoint
export PROOFPATCH_LLM=copilot:claude-sonnet-5

python -m proofpatch run sqlglot-9490 --approve ask   # one real issue, end to end
python -m proofpatch eval sqlglot-9490 sqlglot-9305 sqlglot-9113
python -m proofpatch localize                        # code search benchmark, with vs without SIE
python -m proofpatch guard                           # guard benchmark
python -m proofpatch check sqlglot-9490              # confirm upstream's tests fail before the fix
```

## Layout

```
proofpatch/agent.py       agent loop: triage, tools, self-check, oracle, human gate
proofpatch/sie.py         every SIE call, plus a meter of calls and seconds per operation
proofpatch/index.py       function-level code index: BM25, dense, sparse and rerank search
proofpatch/guard.py       checks every tool call before it runs
proofpatch/workspace.py   git worktrees, test runs, the hidden upstream oracle
data/cases.json           131 real issue -> fix cases from sqlglot history
runs/                     per-case logs, patches and results
results/                  benchmark outputs
```
