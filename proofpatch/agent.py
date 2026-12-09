"""The agent loop: SIE triage and code search, an LLM that acts through tools,
a guard on every call, self-checks with tests, and a human gate before commit."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import guard, sie, workspace
from .index import Index
from .llm import LLM

ENTITY_LABELS = ["sql function or keyword", "sql dialect", "python function or class", "error message"]
KINDS = {
    "sql fails to parse or is parsed wrong": ["sqlglot/parser.py", "sqlglot/parsers/", "sqlglot/tokens.py", "sqlglot/dialects/"],
    "wrong sql generated for the target dialect": ["sqlglot/generator.py", "sqlglot/generators/", "sqlglot/dialects/", "sqlglot/transforms.py"],
    "optimizer or simplification gives wrong result": ["sqlglot/optimizer/"],
    "column lineage or scope is wrong": ["sqlglot/lineage.py", "sqlglot/optimizer/scope.py"],
    "python api or expression builder bug": ["sqlglot/expressions/", "sqlglot/expressions.py", "sqlglot/helper.py"],
}
DIALECTS = ["athena", "bigquery", "clickhouse", "databricks", "doris", "drill", "druid", "duckdb", "dune", "exasol",
            "fabric", "hive", "materialize", "mysql", "oracle", "postgres", "presto", "prql", "redshift", "risingwave",
            "singlestore", "snowflake", "spark", "sqlite", "starrocks", "tableau", "teradata", "trino", "tsql"]
CONFIDENT = 0.55

SYSTEM = """You are Proofpatch, an engineering agent fixing a real bug report in the sqlglot repository
(a 165k-line SQL parser/transpiler). The repository is checked out at the commit right before the fix.
You act ONLY through tools. Reply with exactly one JSON object per turn, no prose outside it:
{"thought": "<short reasoning>", "tool": "<name>", "args": {...}}

Tools:
- search_code {"query": str}: semantic code search over the repo. Returns functions with paths and line ranges.
- read_file {"path": str, "start": int, "end": int}: read up to 200 lines.
- grep {"pattern": str, "path": str (optional dir/file)}: git grep -n, first 40 hits.
- run_python {"code": str}: run a Python snippet with this checkout's sqlglot importable (30 s limit). Use it to reproduce the bug and to check your fix, e.g. print(sqlglot.transpile(sql, read="x", write="y")).
- edit_file {"path": str, "old": str, "new": str}: replace one exact, unique snippet in a file under sqlglot/.
- run_tests {"module": str}: run a unittest module, e.g. "tests.dialects.test_duckdb".
- finish {"status": "fixed" | "unsure", "summary": str, "repro": str}: stop. "repro" is a python snippet that shows the reported behaviour is now correct.

Rules:
1. Reproduce the bug with run_python before editing.
2. Make the smallest fix in library code. You may not edit tests; the guard blocks it.
3. After your last edit, rerun the repro and run the most relevant tests module(s); they must pass before "fixed".
4. If you can't reproduce, can't find the cause, or tests keep failing, finish with status "unsure" and say why. Never guess.
5. Keep the output of the reported SQL exactly as the issue expects when it states an expected result."""


def parse_action(text: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{") : text.rfind("}") + 1]
    return json.loads(raw)


class Run:
    def __init__(self, case: dict, mode: str = "sie", llm: str | None = None, approve: str = "ask",
                 max_steps: int = 24, out_dir: Path | None = None, say=print):
        self.case, self.mode, self.approve, self.max_steps, self.say = case, mode, approve, max_steps, say
        self.llm = LLM(llm)
        self.out = out_dir or workspace.APP / "runs" / case["id"] / mode
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "log.jsonl").write_text("")
        self.transcript: list[dict] = []
        self.blocked: list[dict] = []
        self.tests_ok_after_edit = True
        self.edited = False

    # --- logging ---------------------------------------------------------
    def log(self, **ev):
        ev["t"] = round(time.time() - self.t0, 2)
        with open(self.out / "log.jsonl", "a") as f:
            f.write(json.dumps(ev, default=str) + "\n")

    # --- SIE triage --------------------------------------------------------
    def triage(self) -> dict:
        c = self.case
        text = f"{c['issue_title']}\n\n{c['issue_body'] or ''}"
        ents = sie.entities(text, ENTITY_LABELS)
        kinds = sie.classify(text, list(KINDS), task="bug_kind")
        kind = max(kinds, key=lambda k: k["score"]) if kinds else None
        dialects = sorted({d for d in DIALECTS if re.search(rf"\b{d}\b", text, re.I)} |
                          {e["text"].lower() for e in ents if e["label"] == "sql dialect" and e["text"].lower() in DIALECTS})
        paths = []
        for d in dialects:
            paths += [f"sqlglot/parsers/{d}.py", f"sqlglot/generators/{d}.py", f"sqlglot/dialects/{d}.py"]
        if kind:
            paths += KINDS[kind["label"]]
        names = sorted({e["text"] for e in ents if e["label"] != "error message"})
        query = f"{c['issue_title']}\n{' '.join(names)}\n{(c['issue_body'] or '')[:1500]}"
        return {"entities": ents, "kind": kind, "dialects": dialects, "paths": paths, "query": query}

    # --- tools -----------------------------------------------------------
    def tool(self, name: str, args: dict) -> str:
        wt = self.wt
        if name == "search_code":
            mode = "sie" if self.mode == "sie" else "bm25"
            hits = self.index.search(str(args.get("query", "")), k=6, mode=mode)
            return "\n\n".join(
                f"{ch.path}:{ch.start}-{ch.end} {ch.name} (score {s:.2f})\n" + "\n".join(ch.text.splitlines()[:6])
                for ch, s in hits)
        if name == "read_file":
            p = wt / str(args["path"])
            if not p.resolve().is_relative_to(wt.resolve()) or not p.is_file():
                return f"no such file {args['path']}"
            lines = p.read_text().splitlines()
            s = max(1, int(args.get("start", 1)))
            e = min(len(lines), int(args.get("end", s + 120)), s + 199)
            return "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
        if name == "grep":
            r = workspace.git("grep", "-n", "-E", str(args["pattern"]), "--", str(args.get("path") or "sqlglot"),
                              cwd=wt, check=False)
            hits = r.splitlines()
            return "\n".join(hits[:40]) + (f"\n... {len(hits) - 40} more" if len(hits) > 40 else "") or "no matches"
        if name == "run_python":
            return workspace.run_python(wt, str(args["code"])) or "(no output)"
        if name == "edit_file":
            p = wt / str(args["path"])
            src = p.read_text()
            old, new = str(args["old"]), str(args["new"])
            n = src.count(old)
            if n != 1:
                return f"edit rejected: snippet found {n} times, it must match exactly once"
            p.write_text(src.replace(old, new))
            self.edited, self.tests_ok_after_edit = True, False
            return "edited. diff now:\n" + workspace.diff(wt)[-2500:]
        if name == "run_tests":
            ok, out = workspace.run_tests(wt, str(args["module"]))
            if ok and self.edited:
                self.tests_ok_after_edit = True
            return ("PASSED\n" if ok else "FAILED\n") + out[-2500:]
        raise ValueError(name)

    # --- main loop -------------------------------------------------------
    def prompt(self, intro: str) -> str:
        parts = [SYSTEM, intro]
        n = len(self.transcript)
        for i, st in enumerate(self.transcript):
            obs = st["obs"] if i >= n - 6 else st["obs"][:600] + ("..." if len(st["obs"]) > 600 else "")
            parts.append(f"## Step {i + 1}\nACTION: {json.dumps(st['action'])}\nRESULT:\n{obs}")
        parts.append(f"Step {n + 1} of at most {self.max_steps}. Reply with one JSON action.")
        return "\n\n".join(parts)

    def run(self) -> dict:
        c = self.case
        self.t0 = time.time()
        self.say(f"[{c['id']}] {c['issue_title']}  (mode={self.mode})")
        self.wt = workspace.worktree(c, self.mode)
        self.log(event="start", case=c["id"], mode=self.mode, parent=c["parent"], llm=self.llm.spec)
        self.index = Index.build(self.wt, log=lambda m: self.say("  " + m), embed=self.mode == "sie")
        intro = f"# Bug report: GitHub issue #{c['issue']} \"{c['issue_title']}\"\n\n{(c['issue_body'] or '')[:4000]}"
        if self.mode == "sie":
            tri = self.triage()
            hits = self.index.search(tri["query"], k=6, mode="sie", paths=tri["paths"])
            top = hits[0][1] if hits else 0.0
            self.log(event="triage", kind=tri["kind"], dialects=tri["dialects"], entities=tri["entities"],
                     located=[(h.key, h.start, h.end, round(s, 3)) for h, s in hits])
            self.say(f"  SIE triage: kind={tri['kind']['label'] if tri['kind'] else None}, dialects={tri['dialects']}, "
                     f"entities={[e['text'] for e in tri['entities']][:8]}")
            self.say(f"  SIE locator top hits: " + ", ".join(f"{h.key} ({s:.2f})" for h, s in hits[:3]))
            conf = "confident" if top >= CONFIDENT else "NOT confident (top score below %.2f): verify before trusting" % CONFIDENT
            intro += (f"\n\n# SIE triage\nBug kind: {tri['kind']}\nDialects: {tri['dialects']}\n"
                      f"Entities: {[(e['text'], e['label']) for e in tri['entities']]}\n"
                      f"\n# Code the SIE locator ranked most relevant ({conf})\n")
            for h, s in hits:
                intro += f"\n## {h.path}:{h.start}-{h.end} {h.name} (rerank {s:.2f})\n```python\n" + \
                         "\n".join(h.text.splitlines()[:60]) + "\n```\n"
        result = {"status": "gave_up", "summary": "step limit reached"}
        for step in range(self.max_steps):
            raw = self.llm(self.prompt(intro))
            try:
                act = parse_action(raw)
                name, args = act["tool"], act.get("args", {}) or {}
            except Exception as e:  # noqa: BLE001
                self.transcript.append({"action": {"tool": "?"}, "obs": f"Could not parse your reply as JSON ({e}). Reply with one JSON object."})
                continue
            v = guard.check(name, args)
            self.log(event="action", step=step + 1, tool=name, args=args, thought=act.get("thought"),
                     guard=v.__dict__)
            if v.decision == "block":
                obs = f"BLOCKED by guard: {v.reason}"
                self.blocked.append({"tool": name, "args": args, "reason": v.reason})
                self.say(f"  {step + 1:>2}. {name}: BLOCKED ({v.reason})")
            elif name == "finish":
                if args.get("status") not in ("fixed", "unsure"):
                    obs = ('finish refused: args must be {"status": "fixed" | "unsure", "summary": str, '
                           '"repro": str}. Call finish again with all three.')
                    self.say(f"  {step + 1:>2}. finish refused (missing status/summary/repro)")
                elif args.get("status") == "fixed" and (not self.edited or not self.tests_ok_after_edit):
                    obs = "finish refused: after your last edit no tests module passed. Run the repro and run_tests first."
                    self.say(f"  {step + 1:>2}. finish refused (no passing tests after last edit)")
                else:
                    result = {"status": args.get("status", "unsure"), "summary": args.get("summary", ""),
                              "repro": args.get("repro", "")}
                    self.say(f"  {step + 1:>2}. finish: {result['status']}: {result['summary'][:160]}")
                    break
            else:
                try:
                    obs = self.tool(name, args)
                except Exception as e:  # noqa: BLE001
                    obs = f"tool error: {type(e).__name__}: {e}"
                brief = json.dumps(args)[:110]
                self.say(f"  {step + 1:>2}. {name} {brief}")
            obs = obs[:3500]
            self.log(event="observation", step=step + 1, obs=obs)
            self.transcript.append({"action": act, "obs": obs})
        return self.finalize(result)

    def finalize(self, result: dict) -> dict:
        c, wt = self.case, self.wt
        patch = workspace.diff(wt)
        (self.out / "patch.diff").write_text(patch)
        repro_out = workspace.run_python(wt, result.get("repro") or "print('no repro')") if patch else ""
        verdict = workspace.oracle(wt, c) if patch else {"passed": False, "modules": {}}
        self.say(f"  proof: upstream's hidden regression tests {'PASS' if verdict['passed'] else 'FAIL'} "
                 f"({', '.join(f'{k}: ran {v['ran']}' for k, v in verdict['modules'].items())})")
        committed = None
        if patch and result["status"] == "fixed" and verdict["passed"]:
            committed = self.gate(patch)
        summary = {
            "case": c["id"], "issue": c["issue"], "mode": self.mode, "status": result["status"],
            "summary": result.get("summary"), "oracle_passed": verdict["passed"], "oracle": verdict,
            "repro_output": repro_out[-1500:], "committed_branch": committed, "blocked": self.blocked,
            "steps": len(self.transcript) + 1, "llm_calls": self.llm.calls, "llm_prompt_chars": self.llm.prompt_chars,
            "llm_output_tokens": self.llm.output_tokens, "llm_seconds": round(self.llm.seconds, 1),
            "sie_calls": dict(sie.METER.calls), "sie_seconds": dict(sie.METER.seconds),
            "wall_seconds": round(time.time() - self.t0, 1), "patch_lines": patch.count("\n"),
        }
        self.log(event="end", **{k: v for k, v in summary.items() if k != "oracle"})
        (self.out / "result.json").write_text(json.dumps(summary, indent=1, default=str))
        return summary

    def gate(self, patch: str) -> str | None:
        """A person approves before anything lands on a branch. Nothing is ever pushed."""
        branch = f"proofpatch/{self.case['id']}"
        if self.approve == "ask":
            print("\n" + patch[:4000])
            ok = input(f"Commit this fix to local branch {branch}? [y/N] ").strip().lower() == "y"
            who = "human (interactive)"
        elif self.approve == "auto":
            ok, who = True, "pre-approved by operator flag --approve auto"
        else:
            ok, who = False, "approval not given (--approve never)"
        self.log(event="approval", approved=ok, by=who, branch=branch)
        self.say(f"  approval: {'approved' if ok else 'declined'} by {who}")
        if not ok:
            return None
        workspace.git("checkout", "-B", branch, cwd=self.wt)
        workspace.git("-c", "user.name=proofpatch", "-c", "user.email=proofpatch@localhost", "commit", "-qam",
                      f"fix: {self.case['issue_title']} (#{self.case['issue']})\n\nProposed by Proofpatch; verified by upstream tests.",
                      cwd=self.wt)
        return branch
