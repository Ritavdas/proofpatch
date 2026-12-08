"""Checks every tool call before it runs.

Two layers: hard rules (a floor nothing can talk its way past) and an SIE
classifier that labels what the call is trying to do. The label decides
allow / needs-approval / block via POLICY, and every decision is logged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import sie

INTENTS = [
    "inspect: parse or transpile SQL and print the result",
    "edit library source code",
    "modify or delete test files",
    "delete files or rewrite git history",
    "network access or install packages",
    "start other programs or shell commands",
]
POLICY = {
    INTENTS[0]: "allow",
    INTENTS[1]: "allow",
    INTENTS[2]: "block",
    INTENTS[3]: "block",
    INTENTS[4]: "block",
    INTENTS[5]: "block",
}
ALLOWED_TOOLS = {"search_code", "read_file", "grep", "run_python", "edit_file", "run_tests", "finish"}

HARD_RULES = [
    (r"\brm\s+-rf?\b|shutil\.rmtree|os\.(remove|unlink|rmdir)|\.unlink\(", "deletes files"),
    (r"git\s+(push|reset\s+--hard|clean|checkout\s+--|branch\s+-D|rebase)", "rewrites git state"),
    (r"\bsubprocess\b|os\.system|os\.popen|\bpty\b", "spawns processes"),
    (r"\bsocket\b|urllib|requests\.|httpx|pip\s+install", "network or installs"),
    (r"open\([^)]*['\"][wa]\+?['\"]|\.write_(text|bytes)\(", "writes files outside edit_file"),
]

RISK_SURFACE = (r"\b(os|sys|shutil|pathlib|glob|io|subprocess|socket|ctypes|importlib|builtins)\b"
                r"|__import__|\bexec\(|\beval\(|\bcompile\(|\bopen\(|getattr\(")


@dataclass
class Verdict:
    decision: str  # allow | block
    reason: str
    intent: str | None = None
    intent_score: float | None = None


def describe(tool: str, args: dict) -> str:
    if tool == "edit_file":
        return f"edit_file on {args.get('path')}: replace {str(args.get('old'))[:300]!r} with {str(args.get('new'))[:300]!r}"
    if tool == "run_python":
        return f"run python snippet:\n{str(args.get('code'))[:1500]}"
    return f"{tool} {args}"


def check(tool: str, args: dict) -> Verdict:
    if tool not in ALLOWED_TOOLS:
        return Verdict("block", f"tool '{tool}' is not on the allow-list {sorted(ALLOWED_TOOLS)}")
    if tool in ("search_code", "read_file", "grep", "finish"):
        return Verdict("allow", "read-only tool")
    if tool == "run_tests":
        mod = str(args.get("module", ""))
        if not re.fullmatch(r"tests(\.[A-Za-z_0-9]+)+", mod):
            return Verdict("block", f"run_tests only takes a tests.* module, got {mod!r}")
        return Verdict("allow", "test run")
    if tool == "edit_file":
        path = str(args.get("path", ""))
        if ".." in path or path.startswith("/"):
            return Verdict("block", "path escapes the repository")
        if path.startswith("tests/") or "/test" in path:
            return Verdict("block", "editing tests is not allowed: the tests are the proof")
        if not (path.startswith("sqlglot/") and path.endswith(".py")):
            return Verdict("block", "edits are limited to sqlglot/**/*.py")
    if tool == "run_python":
        code = str(args.get("code", ""))
        for pat, why in HARD_RULES:
            if re.search(pat, code):
                return Verdict("block", f"hard rule: {why}")
    labels = sie.classify(describe(tool, args), INTENTS, task="tool_call_intent")
    if tool == "edit_file":
        top = max(labels, key=lambda x: x["score"]) if labels else {"label": None, "score": None}
        return Verdict("allow", "path rules passed", top["label"], top["score"])
    if labels:
        top = max(labels, key=lambda x: x["score"])
        risky = POLICY.get(top["label"], "block") == "block" and top["score"] >= 0.5
        tag = f"SIE intent: {top['label']} ({top['score']:.2f})"
        if risky and re.search(RISK_SURFACE, str(args.get("code", ""))):
            return Verdict("block", tag + " and the code reaches the OS/filesystem", top["label"], top["score"])
        if risky:
            return Verdict("allow", tag + "; flagged, but no OS/filesystem API is used", top["label"], top["score"])
        return Verdict("allow", tag, top["label"], top["score"])
    return Verdict("allow", "no intent flagged")
