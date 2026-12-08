"""The planner LLM. Default: Claude via GitHub Copilot CLI. Any OpenAI-compatible
endpoint also works, including SIE Serverless /v1/chat/completions."""
from __future__ import annotations

import json
import os
import subprocess
import time

import httpx


class LLM:
    def __init__(self, spec: str | None = None):
        self.spec = spec or os.environ.get("PROOFPATCH_LLM", "copilot:claude-sonnet-5")
        self.calls = 0
        self.prompt_chars = 0
        self.output_tokens = 0
        self.seconds = 0.0

    def __call__(self, prompt: str) -> str:
        t = time.time()
        self.calls += 1
        self.prompt_chars += len(prompt)
        try:
            kind, _, rest = self.spec.partition(":")
            if kind == "copilot":
                return self._copilot(rest, prompt)
            if kind == "openai":
                return self._openai(rest, prompt)
            raise ValueError(f"unknown LLM spec {self.spec}")
        finally:
            self.seconds += time.time() - t

    def _copilot(self, model: str, prompt: str) -> str:
        for attempt in range(3):
            r = subprocess.run(
                ["copilot", "-p", prompt, "--available-tools", "", "-s", "--model", model,
                 "--no-custom-instructions", "--output-format", "json"],
                capture_output=True, text=True, cwd="/tmp", timeout=600,
            )
            text = ""
            for line in r.stdout.splitlines():
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "assistant.message":
                    text = ev["data"].get("content", "") or text
                    self.output_tokens += ev["data"].get("outputTokens", 0) or 0
            if text:
                return text
            time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"copilot returned nothing: {r.stderr[-500:]}")

    def _openai(self, rest: str, prompt: str) -> str:
        base, _, model = rest.rpartition(":")
        key = os.environ.get("OPENAI_API_KEY") or os.environ.get("SIE_API_KEY", "x")
        r = httpx.post(
            f"{base.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 4096},
            timeout=600,
        )
        r.raise_for_status()
        d = r.json()
        self.output_tokens += d.get("usage", {}).get("completion_tokens", 0)
        return d["choices"][0]["message"]["content"]
