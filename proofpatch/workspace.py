"""Git worktrees, test runs and the hidden upstream oracle."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
REPO = Path(os.environ.get("PROOFPATCH_REPO", APP.parent / "work" / "sqlglot")).resolve()
WT = APP.parent / "work" / "wt"
PY = sys.executable


def git(*a, cwd=REPO, check=True):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=check).stdout


def worktree(case: dict, tag: str) -> Path:
    path = WT / f"{case['id']}-{tag}"
    if path.exists():
        git("worktree", "remove", "--force", str(path), check=False)
        shutil.rmtree(path, ignore_errors=True)
    WT.mkdir(parents=True, exist_ok=True)
    git("worktree", "add", "--detach", str(path), case["parent"])
    return path


def module_of(test_path: str) -> str:
    return test_path[:-3].replace("/", ".")


def run_tests(root: Path, module: str, timeout: int = 300) -> tuple[bool, str]:
    env = {**os.environ, "PYTHONPATH": str(root)}
    try:
        r = subprocess.run([PY, "-m", "unittest", "-q", module], cwd=root, capture_output=True, text=True,
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0, out


def run_python(root: Path, code: str, timeout: int = 30) -> str:
    env = {**os.environ, "PYTHONPATH": str(root)}
    try:
        r = subprocess.run([PY, "-c", code], cwd=root, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return "timeout after 30s"
    return (r.stdout + r.stderr).strip()


def test_outcomes(root: Path, module: str, timeout: int = 300) -> dict[str, str]:
    env = {**os.environ, "PYTHONPATH": str(root)}
    try:
        r = subprocess.run([PY, "-m", "unittest", "-v", module], cwd=root, capture_output=True, text=True,
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return {"<timeout>": "ERROR"}
    out = {}
    for m in re.finditer(r"^(\w+) \(([\w.]+)\)(?:\n.*?)?\s\.\.\.\s(ok|FAIL|ERROR|skipped|expected failure)",
                         r.stderr, re.M):
        out[f"{m.group(2)}.{m.group(1)}" if not m.group(2).endswith(m.group(1)) else m.group(2)] = m.group(3)
    if not out:
        out["<import>"] = "ERROR"
    return out


def reference(case: dict) -> dict[str, dict[str, str]]:
    """Per-test outcomes with upstream's real fix, in this environment. Tests that fail
    even there (missing optional deps etc.) are not held against the agent."""
    cache = APP / "data" / "reference" / f"{case['id']}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    path = WT / f"{case['id']}-reference"
    if path.exists():
        git("worktree", "remove", "--force", str(path), check=False)
    git("worktree", "add", "--detach", str(path), case["fix_commit"])
    try:
        ref = {f: test_outcomes(path, module_of(f)) for f in case["test_files"]}
    finally:
        git("worktree", "remove", "--force", str(path), check=False)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(ref, indent=1))
    return ref


def oracle(root: Path, case: dict) -> dict:
    """Bring in upstream's own test changes from the real fix commit (never shown to
    the agent), run them, then put the original tests back. Pass = every test that
    passes with upstream's fix also passes with the agent's fix."""
    ref = reference(case)
    files = case["test_files"]
    git("checkout", case["fix_commit"], "--", *files, cwd=root)
    results = {}
    try:
        for f in files:
            got = test_outcomes(root, module_of(f))
            need = [t for t, o in ref[f].items() if o == "ok"]
            broken = [t for t in need if got.get(t) != "ok"]
            results[f] = {"passed": not broken, "ran": len(got), "required": len(need), "broken": broken[:20]}
    finally:
        git("checkout", case["parent"], "--", *files, cwd=root)
    return {"passed": all(r["passed"] for r in results.values()), "modules": results}


def diff(root: Path) -> str:
    return git("diff", cwd=root)
