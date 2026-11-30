"""OpenRouter free models as extra readers (owner, 30 Nov 2026: "lets start with adding more providers, will start with
open router first"). One OpenAI-style chat call per document; nothing paid is ever called (only model ids ending ":free").

Limits (openrouter.ai/docs/api/reference/limits, read 30 Nov 2026): free models 20 requests a minute; 50 a day while the
account has bought less than 10 credits in all, 1000 a day from 10. The day is the UTC day. The key's own count is read
from GET /api/v1/key (`free_model_daily_requests`: used, limit, remaining) before every call, so the budget is OpenRouter's
number, not ours; reading the key does not count. A 429 is retried once after its Retry-After (at most 90 s); a second
429 ends that model for the run. Prompts and answers are public filings only.

Key: OPENROUTER_API_KEY (GitHub secret in the public repo). Models are named "openrouter/<id>" in the reader, e.g.
"openrouter/deepseek/deepseek-chat-v3.1:free".
"""
import json
import os
import re
import time

import requests

API = "https://openrouter.ai/api/v1"
PREFIX = "openrouter/"
HEADERS = {"X-Title": "Narrativ"}
PACE = 3.5         # seconds between calls: under 20 a minute
RESERVE = 0        # free calls of the day left unused
CHARS_PER_TOKEN = 3.5
OUT_TOKENS = 8000  # room kept for the answer when a document is cut to fit a model's context


def key() -> str | None:
    return os.environ.get("OPENROUTER_API_KEY") or None


def _h(k: str) -> dict:
    return {"Authorization": f"Bearer {k}", **HEADERS}


def is_or(model: str) -> bool:
    return model.startswith(PREFIX)


def key_info(k: str) -> dict:
    r = requests.get(f"{API}/key", headers=_h(k), timeout=30)
    r.raise_for_status()
    return r.json().get("data") or {}


def free_left(k: str) -> int | None:
    """Free-model calls left today on this key (OpenRouter's own count); None when the key does not say."""
    try:
        d = key_info(k).get("free_model_daily_requests") or {}
    except requests.RequestException:
        return None
    rem = d.get("remaining")
    return int(rem) if isinstance(rem, (int, float)) else None


def free_models(k: str | None = None) -> list[dict]:
    """Free text models: id ending ":free" and zero prompt and completion price. Context length when listed."""
    r = requests.get(f"{API}/models", headers=_h(k) if k else HEADERS, timeout=60)
    r.raise_for_status()
    out = []
    for m in r.json().get("data") or []:
        p = m.get("pricing") or {}
        if not str(m.get("id", "")).endswith(":free") or str(p.get("prompt")) not in ("0", "0.0") \
                or str(p.get("completion")) not in ("0", "0.0"):
            continue
        out.append({"id": m["id"], "context": m.get("context_length"),
                    "params": m.get("supported_parameters") or []})
    return sorted(out, key=lambda m: m["id"])


def oa_schema(s):
    """The reader's Gemini schema ("nullable": True) as JSON Schema ("type": [t, "null"])."""
    if isinstance(s, dict):
        out = {k: oa_schema(v) for k, v in s.items() if k != "nullable"}
        if s.get("nullable") and isinstance(s.get("type"), str):
            out["type"] = [s["type"], "null"]
        return out
    if isinstance(s, list):
        return [oa_schema(v) for v in s]
    return s


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def parse(raw: str) -> dict | None:
    """The answer's JSON object: as is, without a ``` fence, or the outermost {...} in the text."""
    t = _FENCE.sub("", (raw or "").strip())
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except ValueError:
            continue
    return None


def fit(text: str, context: int | None, prompt_chars: int) -> str:
    """The document cut to what the model's context holds (with room for the prompt and the answer)."""
    if not context:
        return text
    room = int((context - OUT_TOKENS) * CHARS_PER_TOKEN) - prompt_chars
    return text if len(text) <= room else text[:max(room, 0)]


def chat(k: str, model: str, prompt: str, schema: dict | None = None, timeout: int = 600) -> tuple[str, dict]:
    """One call. Returns (answer text, meta); meta has "error" when there is no answer. The JSON schema is asked first;
    a model that refuses it (HTTP 400) is asked again with plain JSON mode, then with no response format (the prompt asks for JSON)."""
    model = model.removeprefix(PREFIX)
    if not model.endswith(":free"):
        return "", {"error": "not a free model"}
    fmts: list = ([{"type": "json_schema", "json_schema": {"name": "items", "strict": False, "schema": oa_schema(schema)}}]
                  if schema else []) + [{"type": "json_object"}, None]  # None: no response_format (some free models take none)
    refused, i = 0, 0
    while i < len(fmts):
        body = {"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0}
        if fmts[i]:
            body["response_format"] = fmts[i]
        try:
            r = requests.post(f"{API}/chat/completions", headers=_h(k), json=body, timeout=(30, timeout))
        except requests.RequestException as e:
            return "", {"error": type(e).__name__}
        if r.status_code == 429:
            refused += 1
            if refused >= 2:
                return "", {"error": "HTTP 429", "refused": True}
            try:
                wait = float(r.headers.get("Retry-After") or 60)
            except ValueError:
                wait = 60.0
            time.sleep(min(max(wait, 5.0), 90.0))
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
        if not isinstance(js, dict):
            return "", {"error": "answer body is not an object"}
        if js.get("error"):  # an upstream error can come back with HTTP 200
            return "", {"error": str((js["error"] or {}).get("message") or "error")[:160]}
        ch = (js.get("choices") or [{}])[0]
        txt = ((ch.get("message") or {}).get("content")) or ""
        return txt, {"usage": js.get("usage"), "finish": ch.get("finish_reason"), "provider": js.get("provider"),
                     "format": (fmts[i] or {}).get("type", "none")}
    return "", {"error": "no answer"}


def json_note(schema: dict) -> str:
    """The answer's shape in words, for models that take no response format: {"items": [{field: ..., ...}]}."""
    it = (((schema.get("properties") or {}).get("items") or {}).get("items") or {})
    fields = ", ".join(f'"{f}"' for f in (it.get("properties") or {}))
    return (f'Answer with one JSON object only, no other text: {{"items": [...]}}, each item an object with the fields {fields}'
            f' (unknown values null).')


def read(k: str, model: str, prompt: str, text: str, schema: dict, context: int | None = None) -> tuple[list[dict], dict]:
    """The reader's call for an OpenRouter model: (items, meta), as narrativ.reader.read returns them."""
    ask = prompt + "\n" + json_note(schema)
    doc = fit(text, context, len(ask) + 20)
    raw, meta = chat(k, model, ask + "\n\nDOCUMENT:\n" + doc, schema)
    if meta.get("error"):
        return [], meta
    js = parse(raw)
    if js is None:
        return [], {**meta, "error": "answer is not JSON"}
    items = js.get("items")
    meta["cut"] = len(doc) < len(text)
    return (items if isinstance(items, list) else []), meta


if __name__ == "__main__":
    k = key()
    info = key_info(k) if k else {}
    print(json.dumps({"is_free_tier": info.get("is_free_tier"), "free_model_daily_requests": info.get("free_model_daily_requests")}))
    for m in free_models(k):
        print(m["id"], m["context"], "structured" if "structured_outputs" in m["params"] else "")
