"""Function-level code index over a repo checkout, searched with SIE.

Chunks are functions, methods and class-level tables (sqlglot keeps a lot of
behaviour in dicts like TRANSFORMS and FUNCTIONS). Vectors are cached by content
hash, so re-indexing another commit only embeds what changed.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import sie

CACHE = Path(__file__).resolve().parent.parent / ".cache" / "vectors.sqlite"
MAX_LINES = 80
EMBED_CHARS = 2400


@dataclass
class Chunk:
    path: str
    name: str
    start: int
    end: int
    text: str

    @property
    def key(self) -> str:
        return f"{self.path}::{self.name}"

    def embed_text(self) -> str:
        return f"# {self.path} :: {self.name}\n{self.text}"[:EMBED_CHARS]


def _split(path, name, lines, start, end):
    if end - start + 1 <= MAX_LINES:
        return [Chunk(path, name, start, end, "\n".join(lines[start - 1 : end]))]
    out = []
    for s in range(start, end + 1, MAX_LINES - 10):
        e = min(end, s + MAX_LINES - 1)
        out.append(Chunk(path, f"{name}[{s}]", s, e, "\n".join(lines[s - 1 : e])))
        if e == end:
            break
    return out


def chunk_file(root: Path, rel: str) -> list[Chunk]:
    src = (root / rel).read_text(encoding="utf-8", errors="replace")
    lines = src.splitlines()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return _split(rel, "<module>", lines, 1, len(lines))
    out: list[Chunk] = []

    def visit(body, prefix):
        for node in body:
            start = min([d.lineno for d in getattr(node, "decorator_list", [])] + [node.lineno])
            end = node.end_lineno or node.lineno
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.extend(_split(rel, prefix + node.name, lines, start, end))
            elif isinstance(node, ast.ClassDef):
                visit(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and end - start >= 2:
                tgt = node.targets[0] if isinstance(node, ast.Assign) else node.target
                nm = ast.unparse(tgt)[:60]
                out.extend(_split(rel, prefix + nm, lines, start, end))

    visit(tree.body, "")
    return out


def chunk_repo(root: Path, package: str = "sqlglot") -> list[Chunk]:
    chunks = []
    for p in sorted((root / package).rglob("*.py")):
        chunks.extend(chunk_file(root, str(p.relative_to(root))))
    return chunks


class _Cache:
    def __init__(self):
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(CACHE)
        self.db.execute("create table if not exists v (k text primary key, d blob, s text)")

    def get(self, keys):
        out = {}
        for i in range(0, len(keys), 500):
            part = keys[i : i + 500]
            q = f"select k, d, s from v where k in ({','.join('?' * len(part))})"
            for k, d, s in self.db.execute(q, part):
                out[k] = (np.frombuffer(d, dtype=np.float32), {int(a): b for a, b in json.loads(s).items()})
        return out

    def put(self, rows):
        self.db.executemany(
            "insert or replace into v values (?,?,?)",
            [(k, d.astype(np.float32).tobytes(), json.dumps(s)) for k, d, s in rows],
        )
        self.db.commit()


_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")


def tokens(text: str) -> list[str]:
    out = []
    for t in _TOKEN.findall(text):
        low = t.lower()
        out.append(low)
        parts = [p for p in re.split(r"_|(?<=[a-z])(?=[A-Z])", t) if p]
        if len(parts) > 1:
            out.extend(p.lower() for p in parts)
    return out


class Index:
    def __init__(self, root: Path, chunks: list[Chunk], dense: np.ndarray, sparse: list[dict]):
        self.root, self.chunks, self.dense, self.sparse = root, chunks, dense, sparse
        self._bm25 = None

    @classmethod
    def build(cls, root: Path, log=print, embed: bool = True) -> "Index":
        chunks = chunk_repo(root)
        if not embed:
            return cls(root, chunks, None, [])
        texts = [c.embed_text() for c in chunks]
        keys = [hashlib.sha1(t.encode()).hexdigest() for t in texts]
        cache = _Cache()
        have = cache.get(keys)
        todo = [i for i, k in enumerate(keys) if k not in have]
        if todo:
            log(f"index: embedding {len(todo)} new chunks of {len(chunks)} with SIE ({sie.DENSE} + {sie.SPARSE})")
            for s in range(0, len(todo), 256):
                part = todo[s : s + 256]
                d = sie.dense([texts[i] for i in part])
                sp = sie.sparse([texts[i] for i in part])
                cache.put([(keys[i], d[j], sp[j]) for j, i in enumerate(part)])
                have.update({keys[i]: (d[j], sp[j]) for j, i in enumerate(part)})
                log(f"  {min(s + 256, len(todo))}/{len(todo)}")
        dense = np.vstack([have[k][0] for k in keys])
        return cls(root, chunks, dense, [have[k][1] for k in keys])

    # --- retrieval modes -------------------------------------------------
    def bm25(self, query: str, k: int = 50) -> list[tuple[int, float]]:
        if self._bm25 is None:
            docs = [Counter(tokens(c.embed_text())) for c in self.chunks]
            df = Counter()
            for d in docs:
                df.update(d.keys())
            n = len(docs)
            avg = sum(sum(d.values()) for d in docs) / n
            self._bm25 = (docs, {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}, avg)
        docs, idf, avg = self._bm25
        q = set(tokens(query))
        scores = []
        for i, d in enumerate(docs):
            ln = sum(d.values())
            s = 0.0
            for t in q:
                tf = d.get(t)
                if tf:
                    s += idf[t] * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * ln / avg))
            scores.append(s)
        top = np.argsort(scores)[::-1][:k]
        return [(int(i), float(scores[i])) for i in top]

    def dense_search(self, query: str, k: int = 50) -> list[tuple[int, float]]:
        q = sie.dense([query])[0]
        s = self.dense @ q
        top = np.argsort(-s)[:k]
        return [(int(i), float(s[i])) for i in top]

    def sparse_search(self, query: str, k: int = 50) -> list[tuple[int, float]]:
        q = sie.sparse([query])[0]
        s = np.array([sum(v * d.get(t, 0.0) for t, v in q.items()) for d in self.sparse])
        top = np.argsort(-s)[:k]
        return [(int(i), float(s[i])) for i in top]

    def hybrid(self, query: str, k: int = 50) -> list[tuple[int, float]]:
        fused: dict[int, float] = {}
        for ranked in (self.dense_search(query, 100), self.sparse_search(query, 100), self.bm25(query, 100)):
            for r, (i, _) in enumerate(ranked):
                fused[i] = fused.get(i, 0.0) + 1.0 / (60 + r)
        return sorted(fused.items(), key=lambda x: -x[1])[:k]

    def search(self, query: str, k: int = 8, mode: str = "sie", pool: int = 40, paths: list[str] | None = None):
        """mode: 'bm25' (no SIE), 'dense', 'hybrid', or 'sie' (hybrid + SIE rerank)."""
        if mode == "bm25":
            cand = self.bm25(query, pool * 3)
        elif mode == "dense":
            cand = self.dense_search(query, pool * 3)
        else:
            cand = self.hybrid(query, pool * 3)
        if paths:
            pref = [c for c in cand if any(self.chunks[c[0]].path.startswith(p) for p in paths)]
            cand = pref + [c for c in cand if c not in pref]
        cand = cand[:pool]
        if mode == "sie":
            scores = sie.rerank(query[:2000], [self.chunks[i].embed_text()[:1500] for i, _ in cand])
            cand = sorted(((i, s) for (i, _), s in zip(cand, scores)), key=lambda x: -x[1])
        return [(self.chunks[i], s) for i, s in cand[:k]]
