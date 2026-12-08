"""Build benchmark cases from real sqlglot history: single-source-file fix commits
whose PR closes a user-filed GitHub issue. The issue is the agent's input; the
upstream test change is the hidden oracle."""
import json, re, subprocess, sys
from pathlib import Path

REPO = Path(sys.argv[1] if len(sys.argv) > 1 else "../work/sqlglot").resolve()
OUT = Path(__file__).resolve().parent.parent / "data" / "cases.json"


def git(*a):
    return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, check=True).stdout


def gh(*a):
    r = subprocess.run(["gh", *a], capture_output=True, text=True)
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None


cases = []
for line in git("log", "--since=2026-03-01", "--no-merges", "--format=%H|%s").splitlines():
    sha, subject = line.split("|", 1)
    if not subject.lower().startswith("fix"):
        continue
    m = re.search(r"\(#(\d+)\)\s*$", subject)
    if not m:
        continue
    files = git("show", "--name-only", "--format=", sha).split()
    src = [f for f in files if f.startswith("sqlglot/") and f.endswith(".py")]
    tests = [f for f in files if f.startswith("tests/") and f.endswith(".py")]
    if len(src) != 1 or not 1 <= len(tests) <= 2 or len(files) != len(src) + len(tests):
        continue
    pr = gh("pr", "view", m.group(1), "-R", "tobymao/sqlglot", "--json", "number,closingIssuesReferences")
    if not pr or not pr["closingIssuesReferences"]:
        continue
    num = pr["closingIssuesReferences"][0]["number"]
    issue = gh("issue", "view", str(num), "-R", "tobymao/sqlglot", "--json", "number,title,body,author")
    if not issue:
        continue
    cases.append({
        "id": f"sqlglot-{num}",
        "issue": num,
        "issue_title": issue["title"],
        "issue_body": issue["body"],
        "issue_author": issue["author"]["login"],
        "pr": int(m.group(1)),
        "fix_commit": sha,
        "parent": git("rev-parse", f"{sha}^").strip(),
        "gold_file": src[0],
        "test_files": tests,
        "subject": subject,
    })
    print(len(cases), cases[-1]["id"], src[0], flush=True)

OUT.write_text(json.dumps(cases, indent=1))
print("wrote", len(cases), "cases to", OUT)
