"""Every SIE call the agent makes goes through here, so the README can point at one file."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

import numpy as np
from sie_sdk import SIEClient
from sie_sdk.types import Item

DENSE = "ibm-granite/granite-embedding-english-r2"
SPARSE = "ibm-granite/granite-embedding-30m-sparse"
RERANK = "Alibaba-NLP/gte-reranker-modernbert-base"
EXTRACT = "fastino/gliner2-base-v1"


@dataclass
class Meter:
    calls: dict = field(default_factory=dict)
    seconds: dict = field(default_factory=dict)

    def add(self, op: str, dt: float) -> None:
        self.calls[op] = self.calls.get(op, 0) + 1
        self.seconds[op] = round(self.seconds.get(op, 0.0) + dt, 3)


METER = Meter()
_client: SIEClient | None = None


def client() -> SIEClient:
    global _client
    if _client is None:
        base = os.environ.get("SIE_BASE_URL")
        if base:
            _client = SIEClient(base, api_key=os.environ.get("SIE_API_KEY"), timeout_s=900)
        elif os.environ.get("SIE_API_KEY"):
            _client = SIEClient(timeout_s=900)
        else:
            _client = SIEClient("http://127.0.0.1:8080", timeout_s=900)
    return _client


def _timed(op, fn):
    t = time.time()
    try:
        return fn()
    finally:
        METER.add(op, time.time() - t)


def dense(texts: list[str], batch: int = 32) -> np.ndarray:
    out = []
    for i in range(0, len(texts), batch):
        res = _timed("encode.dense", lambda: client().encode(DENSE, [Item(text=t) for t in texts[i : i + batch]]))
        out.extend(np.asarray(r["dense"], dtype=np.float32) for r in res)
    m = np.vstack(out)
    return m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)


def sparse(texts: list[str], batch: int = 64) -> list[dict[int, float]]:
    out = []
    for i in range(0, len(texts), batch):
        res = _timed(
            "encode.sparse",
            lambda: client().encode(SPARSE, [Item(text=t) for t in texts[i : i + batch]], output_types=["sparse"]),
        )
        for r in res:
            sp = r["sparse"]
            out.append({int(k): float(v) for k, v in zip(sp["indices"], sp["values"])})
    return out


def rerank(query: str, docs: list[str]) -> list[float]:
    """Cross-encoder relevance for each doc, in the input order."""
    res = _timed("score.rerank", lambda: client().score(RERANK, Item(text=query), [Item(text=d) for d in docs]))
    by_id = {s["item_id"]: s["score"] for s in res["scores"]}
    return [float(by_id.get(f"item-{i}", 0.0)) for i in range(len(docs))]


def entities(text: str, labels: list[str], threshold: float = 0.45) -> list[dict]:
    res = _timed("extract.entities", lambda: client().extract(EXTRACT, Item(text=text[:3000]), labels=labels))
    return [e for e in res["entities"] if e["score"] >= threshold]


def classify(text: str, labels: list[str], task: str) -> list[dict]:
    res = _timed(
        "extract.classify",
        lambda: client().extract(EXTRACT, Item(text=text[:3000]), labels=labels, options={"classification_task": task}),
    )
    return res.get("classifications", [])
