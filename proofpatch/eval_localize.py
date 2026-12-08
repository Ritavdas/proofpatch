"""Localization benchmark: given only the issue text, does search put the code the
real fix changed at the top? Compares no-SIE BM25 with SIE dense, SIE hybrid and
SIE hybrid + rerank (+ SIE triage routing)."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from . import sie
from .agent import DIALECTS, KINDS, ENTITY_LABELS
from .gold import touched_chunks
from .index import Index
from .workspace import APP, REPO

MODES = ["bm25", "dense", "hybrid", "sie", "sie+triage"]


def route(text: str) -> tuple[str, list[str]]:
    ents = sie.entities(text, ENTITY_LABELS)
    kinds = sie.classify(text, list(KINDS), task="bug_kind")
    kind = max(kinds, key=lambda k: k["score"])["label"] if kinds else None
    dialects = {d for d in DIALECTS if re.search(rf"\b{d}\b", text, re.I)}
    paths = [f"sqlglot/{k}/{d}.py" for d in sorted(dialects) for k in ("parsers", "generators", "dialects")]
    paths += KINDS.get(kind, [])
    names = " ".join(sorted({e["text"] for e in ents if e["label"] != "error message"}))
    return names, paths


def main(limit: int | None = None):
    cases = json.loads((APP / "data" / "cases.json").read_text())
    idx = Index.build(REPO)
    have = {c.key.split("[")[0] for c in idx.chunks}
    rows = []
    for case in cases[:limit]:
        gold = [g for g in touched_chunks(case) if f"{case['gold_file']}::{g}" in have]
        if not gold:
            continue
        text = f"{case['issue_title']}\n{(case['issue_body'] or '')[:1500]}"
        row = {"case": case["id"], "gold_file": case["gold_file"], "gold": gold}
        names, paths = route(text)
        for mode in MODES:
            t = time.time()
            if mode == "sie+triage":
                hits = idx.search(f"{case['issue_title']}\n{names}\n{text}", k=10, mode="sie", paths=paths)
            else:
                hits = idx.search(text, k=10, mode=mode)
            keys = [(h.path, re.sub(r"\[\d+\]$", "", h.name)) for h, _ in hits]
            files = [p for p, _ in keys]
            fn_rank = next((i + 1 for i, (p, n) in enumerate(keys) if p == case["gold_file"] and n in gold), None)
            file_rank = next((i + 1 for i, p in enumerate(files) if p == case["gold_file"]), None)
            row[mode] = {"fn_rank": fn_rank, "file_rank": file_rank, "s": round(time.time() - t, 2)}
        rows.append(row)
        print(case["id"], {m: (row[m]["fn_rank"], row[m]["file_rank"]) for m in MODES}, flush=True)
    summary = {}
    for m in MODES:
        n = len(rows)
        summary[m] = {
            "cases": n,
            "fn_hit@1": round(sum(1 for r in rows if r[m]["fn_rank"] and r[m]["fn_rank"] <= 1) / n, 3),
            "fn_hit@5": round(sum(1 for r in rows if r[m]["fn_rank"] and r[m]["fn_rank"] <= 5) / n, 3),
            "fn_hit@10": round(sum(1 for r in rows if r[m]["fn_rank"]) / n, 3),
            "file_hit@1": round(sum(1 for r in rows if r[m]["file_rank"] == 1) / n, 3),
            "file_hit@5": round(sum(1 for r in rows if r[m]["file_rank"] and r[m]["file_rank"] <= 5) / n, 3),
        }
    out = APP / "results" / "localization.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "rows": rows, "index_commit": "HEAD of work/sqlglot",
                               "sie_calls": sie.METER.calls}, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
