"""Groq free plan as a reader (narrativ/groq.py): chunks under the minute's tokens, header durations, JSON-mode fallback,
rows joined one per quote, a second 429 ends the model."""
from narrativ import groq as g
from narrativ import reader


class R:
    def __init__(self, code, js=None, headers=None):
        self.status_code, self._js, self.headers = code, js or {}, headers or {}

    def json(self):
        return self._js


def ok(text):
    return R(200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]},
             {"x-ratelimit-remaining-tokens": "7000", "x-ratelimit-reset-tokens": "1s"})


def test_chunks_cover_text_and_fit():
    t = ("A sentence here. " * 3000)
    size = g.chunk_chars(2000)
    parts = g.chunks(t, size)
    assert "".join(parts) == t and all(len(p) <= size for p in parts) and len(parts) > 1
    assert size < (g.TPM - g.OUT_TOKENS) * g.CHARS_PER_TOKEN


def test_secs():
    assert g.secs("2m59.56s") == 179.56 and g.secs("7.66s") == 7.66 and g.secs("120ms") == 0.12 and g.secs(None) == 0


def test_read_joins_chunks_and_drops_repeats(monkeypatch):
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    monkeypatch.setattr(g, "chunk_chars", lambda n, tpm=g.TPM: 10)
    answers = iter(['{"items": [{"quote": "a"}, {"quote": "b"}]}', '{"items": [{"quote": "b"}, {"quote": "c"}]}'])
    monkeypatch.setattr(g.requests, "post", lambda *a, **k: ok(next(answers)))
    items, meta = g.read("k", "groq/x", "P", "0123456789abcdefghij", reader.SCHEMA)
    assert [i["quote"] for i in items] == ["a", "b", "c"] and meta["chunks"] == 2


def test_json_mode_after_400(monkeypatch):
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    sent = []

    def post(url, headers, json, timeout):
        sent.append(json["response_format"]["type"])
        return R(400) if len(sent) == 1 else ok('{"items": []}')
    monkeypatch.setattr(g.requests, "post", post)
    assert g.read("k", "groq/x", "P", "doc", reader.SCHEMA)[0] == [] and sent == ["json_schema", "json_object"]


def test_second_429_ends(monkeypatch):
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    monkeypatch.setattr(g.requests, "post", lambda *a, **k: R(429, headers={"retry-after": "1"}))
    items, meta = g.read("k", "groq/x", "P", "doc", reader.SCHEMA)
    assert items == [] and meta["refused"] and meta["error"] == "HTTP 429"
