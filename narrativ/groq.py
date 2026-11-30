"""Groq free plan as an extra reader (owner, 30 Nov 2026: "shall we test the next free tier ai"). OpenAI-style chat calls.

Free plan (console.groq.com/docs/rate-limits, read 30 Nov 2026): openai/gpt-oss-120b, openai/gpt-oss-20b and
qwen/qwen3.8-27b 30 requests a minute, 1,000 a day, 8,000 tokens a minute, 200,000 tokens a day, counted per model for the
organisation. A transcript (~27,000 tokens) is larger than one minute's tokens, so a document is read in chunks of
CHUNK_CHARS characters, one call each, waiting for the minute's tokens to free up (x-ratelimit-remaining-tokens /
x-ratelimit-reset-tokens headers, which count tokens a minute); rows of all chunks are joined, one row per quote. A refused
call (429) waits its retry-after (at most 90 s) and is tried once more; a second refusal ends the model for the run. The
answer room (max_completion_tokens) counts toward the minute's tokens, so it is kept small.

Key: GROQ_API_KEY (GitHub secret in the public repo; free plan, no card on the account). Models are named "groq/<id>" in the
reader, e.g. "groq/openai/gpt-oss-120b".
"""
import os
import re
import time

import requests

from narrativ.openrouter import json_note, oa_schema, parse

API = "https://api.groq.com/openai/v1"
PREFIX = "groq/"
TPM = 8000          # free plan tokens a minute (per model)
OUT_TOKENS = 1500   # answer room per chunk
CHARS_PER_TOKEN = 3.5
PACE = 2.5          # seconds between calls at least (30 a minute)
MAX_CHUNKS = 12     # a document needing more chunks is cut (and marked "cut")


def key() -> str | None:
    return os.environ.get("GROQ_API_KEY") or None


def is_groq(model: str) -> bool:
    return model.startswith(PREFIX)


def _h(k: str) -> dict:
    return {"Authorization": f"Bearer {k}"}


def models(k: str) -> list[str]:
    r = requests.get(f"{API}/models", headers=_h(k), timeout=30)
    r.raise_for_status()
    return sorted(m["id"] for m in r.json().get("data") or [] if m.get("active", True))


def chunk_chars(prompt_chars: int, tpm: int = TPM) -> int:
    """Document characters a call can carry: the minute's tokens less the prompt and the answer room."""
    return max(2000, int((tpm - OUT_TOKENS) * CHARS_PER_TOKEN * 0.9) - prompt_chars)


def chunks(text: str, size: int) -> list[str]:
    """The text in pieces of at most `size` characters, cut at a paragraph or sentence end where one is near."""
    out, i = [], 0
    while i < len(text):
        j = min(len(text), i + size)
        if j < len(text):
            k = max(text.rfind("\n\n", i, j), text.rfind(". ", i, j))
            if k > i + size // 2:
                j = k + 1
        out.append(text[i:j])
        i = j
    return out


_DUR = re.compile(r"(?:(\d+)m)?(?:([\d.]+)s)?$")


def secs(v: str | None) -> float:
    """A Groq reset header ("2m59.56s", "7.66s", "120ms") in seconds; 0 when absent or unreadable."""
    v = (v or "").strip()
    if v.endswith("ms"):
        try:
            return float(v[:-2]) / 1000
        except ValueError:
            return 0.0
    m = _DUR.match(v)
    if not v or not m:
        return 0.0
    return int(m.group(1) or 0) * 60 + float(m.group(2) or 0)


class Meter:
    """The minute's tokens as the last answer's headers said: wait before a call that would not fit."""
    def __init__(self):
        self.remaining: int | None = None
        self.reset_at = 0.0
        self.last = 0.0

    def wait(self, need: int) -> None:
        now = time.time()
        if self.remaining is not None and self.remaining < need and self.reset_at > now:
            time.sleep(min(self.reset_at - now + 1, 65))
        gap = PACE - (time.time() - self.last)
        if gap > 0:
            time.sleep(gap)

    def note(self, headers) -> None:
        self.last = time.time()
        try:
            self.remaining = int(headers.get("x-ratelimit-remaining-tokens"))
        except (TypeError, ValueError):
            self.remaining = None
        self.reset_at = time.time() + secs(headers.get("x-ratelimit-reset-tokens"))


def chat(k: str, model: str, prompt: str, schema: dict | None, meter: Meter, est: int) -> tuple[str, dict]:
    """One call: JSON schema first (best effort), then JSON mode on a 400. Returns (text, meta); meta "error" if none."""
    model = model.removeprefix(PREFIX)
    fmts: list = ([{"type": "json_schema", "json_schema": {"name": "items", "strict": False, "schema": oa_schema(schema)}}]
                  if schema else []) + [{"type": "json_object"}]
    refused, i = 0, 0
    while i < len(fmts):
        meter.wait(est)
        body = {"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0,
                "max_completion_tokens": OUT_TOKENS, "response_format": fmts[i]}
        try:
            r = requests.post(f"{API}/chat/completions", headers=_h(k), json=body, timeout=(30, 300))
        except requests.RequestException as e:
            return "", {"error": type(e).__name__}
        meter.note(r.headers)
        if r.status_code == 429:
            refused += 1
            if refused >= 2:
                return "", {"error": "HTTP 429", "refused": True}
            try:
                wait = float(r.headers.get("retry-after") or 60)
            except ValueError:
                wait = 60.0
            time.sleep(min(max(wait, 2.0), 90.0))
            continue
        if r.status_code == 400 and i + 1 < len(fmts):
            i += 1
            continue
        if r.status_code >= 400:
            try:
                msg = str((r.json().get("error") or {}).get("message") or "")[:160]
            except ValueError:
                msg = ""
            return "", {"error": f"HTTP {r.status_code}" + (f": {msg}" if msg else "")}
        try:
            js = r.json()
        except ValueError:
            return "", {"error": "answer body is not JSON"}
        ch = (js.get("choices") or [{}])[0] if isinstance(js, dict) else {}
        return ((ch.get("message") or {}).get("content")) or "", {"usage": js.get("usage") if isinstance(js, dict) else None,
                                                                  "finish": ch.get("finish_reason"), "format": fmts[i]["type"]}
    return "", {"error": "no answer"}


def read(k: str, model: str, prompt: str, text: str, schema: dict) -> tuple[list[dict], dict]:
    """The reader's call for a Groq model, in chunks: (items, meta) as narrativ.reader.read returns them."""
    ask = prompt + "\n" + json_note(schema) + "\nThis is one part of the document; list what is in this part only."
    parts = chunks(text, chunk_chars(len(ask) + 40))
    cut = len(parts) > MAX_CHUNKS
    parts = parts[:MAX_CHUNKS]
    meter, items, seen, metas = Meter(), [], set(), []
    for n, p in enumerate(parts):
        raw, meta = chat(k, model, f"{ask}\n\nDOCUMENT (part {n + 1} of {len(parts)}):\n{p}", schema, meter,
                         int(len(ask) + len(p)) // 3 + OUT_TOKENS)
        if meta.get("error"):
            return [], {**meta, "chunks_done": n, "chunks": len(parts)}
        js = parse(raw)
        got = js.get("items") if js else None
        for it in got if isinstance(got, list) else []:
            q = str((it or {}).get("quote") or "").strip() if isinstance(it, dict) else ""
            if q and q not in seen:
                seen.add(q)
                items.append(it)
        metas.append({"finish": meta.get("finish"), "usage": meta.get("usage"), "json": js is not None})
    return items, {"chunks": len(parts), "cut": cut, "parts": metas}
