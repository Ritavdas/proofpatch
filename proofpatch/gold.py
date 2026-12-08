"""Which functions did the real upstream fix touch? Used only for scoring."""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

from .index import chunk_file
from .workspace import REPO


def touched_chunks(case: dict) -> list[str]:
    """Names of chunks (functions / class tables) in the fixed file whose lines the fix changed."""
    diff = subprocess.run(["git", "diff", "-U0", case["parent"], case["fix_commit"], "--", case["gold_file"]],
                          cwd=REPO, capture_output=True, text=True).stdout
    lines = set()
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.M):
        s, n = int(m.group(1)), int(m.group(2) or 1)
        lines.update(range(s, s + max(n, 1)))
    src = subprocess.run(["git", "show", f"{case['fix_commit']}:{case['gold_file']}"], cwd=REPO,
                         capture_output=True, text=True).stdout
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / case["gold_file"]
        p.parent.mkdir(parents=True)
        p.write_text(src)
        chunks = chunk_file(Path(d), case["gold_file"])
    names = {re.sub(r"\[\d+\]$", "", c.name) for c in chunks if lines & set(range(c.start, c.end + 1))}
    return sorted(names)
