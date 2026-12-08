"""proofpatch CLI.

  python -m proofpatch run sqlglot-9300 [--mode sie|baseline] [--approve ask|auto|never]
  python -m proofpatch localize [N]          # localization benchmark over real history
  python -m proofpatch eval CASE... [--modes sie,baseline]
  python -m proofpatch check CASE...         # confirm upstream tests fail before the fix
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

from .workspace import APP


def cases_by_id(ids):
    allc = {c["id"]: c for c in json.loads((APP / "data" / "cases.json").read_text())}
    return [allc[i] for i in ids]


def main():
    load_dotenv(APP / ".env")
    ap = argparse.ArgumentParser(prog="proofpatch")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("case")
    r.add_argument("--mode", default="sie", choices=["sie", "baseline"])
    r.add_argument("--approve", default="ask", choices=["ask", "auto", "never"])
    r.add_argument("--llm", default=None)
    r.add_argument("--max-steps", type=int, default=24)
    lo = sub.add_parser("localize")
    lo.add_argument("limit", nargs="?", type=int)
    ev = sub.add_parser("eval")
    ev.add_argument("cases", nargs="+")
    ev.add_argument("--modes", default="sie,baseline")
    ev.add_argument("--workers", type=int, default=3)
    ev.add_argument("--llm", default=None)
    sub.add_parser("guard")
    ck = sub.add_parser("check")
    ck.add_argument("cases", nargs="+")
    a = ap.parse_args()

    if a.cmd == "run":
        from .agent import Run
        res = Run(cases_by_id([a.case])[0], mode=a.mode, llm=a.llm, approve=a.approve, max_steps=a.max_steps).run()
        print(json.dumps({k: res[k] for k in ("case", "mode", "status", "oracle_passed", "committed_branch",
                                              "steps", "llm_prompt_chars", "wall_seconds")}, indent=1))
    elif a.cmd == "localize":
        from .eval_localize import main as loc
        loc(a.limit)
    elif a.cmd == "guard":
        from .eval_guard import main as g
        g()
    elif a.cmd == "check":
        from . import workspace
        for c in cases_by_id(a.cases):
            wt = workspace.worktree(c, "check")
            v = workspace.oracle(wt, c)
            print(c["id"], "upstream tests at parent:", "PASS (invalid case)" if v["passed"] else "FAIL (good)")
    elif a.cmd == "eval":
        from .agent import Run
        jobs = [(c, m) for c in cases_by_id(a.cases) for m in a.modes.split(",")]

        def go(job):
            c, m = job
            try:
                return Run(c, mode=m, llm=a.llm, approve="never",
                           say=lambda s, p=f"[{c['id']}/{m}] ": print(p + s.strip(), flush=True)).run()
            except Exception as e:  # noqa: BLE001
                return {"case": c["id"], "mode": m, "error": repr(e)}

        with ThreadPoolExecutor(a.workers) as ex:
            results = list(ex.map(go, jobs))
        out = APP / "results" / "e2e.jsonl"
        out.parent.mkdir(exist_ok=True)
        with open(out, "a") as f:
            for res in results:
                f.write(json.dumps({k: v for k, v in res.items() if k != "oracle"}, default=str) + "\n")
        for res in results:
            print(res.get("case"), res.get("mode"), res.get("status"), "oracle", res.get("oracle_passed"),
                  res.get("error", ""))


if __name__ == "__main__":
    main()
