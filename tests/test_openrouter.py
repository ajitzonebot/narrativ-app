"""OpenRouter free models as readers (narrativ/openrouter.py): free ids only, schema conversion, JSON parsing, the response
format fallback, a second 429 ending the model, documents cut to the context."""
import json

import pytest

from narrativ import openrouter as o
from narrativ import reader


class R:
    def __init__(self, code, js=None, headers=None):
        self.status_code, self._js, self.headers = code, js or {}, headers or {}

    def json(self):
        return self._js


def ok(text):
    return R(200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 5}})


def test_paid_model_never_called(monkeypatch):
    monkeypatch.setattr(o.requests, "post", lambda *a, **k: pytest.fail("called"))
    assert o.chat("k", "openrouter/openai/gpt-x", "p")[1]["error"] == "not a free model"


def test_schema_nullable_becomes_null_type():
    s = o.oa_schema(reader.SCHEMA)
    it = s["properties"]["items"]["items"]["properties"]
    assert it["value"]["type"] == ["number", "null"] and "nullable" not in json.dumps(s)
    assert it["kind"]["type"] == "string"


@pytest.mark.parametrize("raw", ['{"items": []}', '```json\n{"items": []}\n```', 'Here: {"items": []} done'])
def test_parse(raw):
    assert o.parse(raw) == {"items": []}


def test_parse_not_json():
    assert o.parse("no") is None and o.parse("[1]") is None


def test_format_fallback_on_400(monkeypatch):
    sent = []

    def post(url, headers, json, timeout):
        sent.append(json.get("response_format"))
        return R(400, {"error": {"message": "bad"}}) if len(sent) < 3 else ok('{"items": [{"kind": "order", "quote": "q"}]}')
    monkeypatch.setattr(o.requests, "post", post)
    items, meta = o.read("k", "openrouter/x/y:free", "P", "doc", reader.SCHEMA)
    assert [f and f["type"] for f in sent] == ["json_schema", "json_object", None]
    assert items == [{"kind": "order", "quote": "q"}] and meta["format"] == "none"


def test_second_429_ends_model(monkeypatch):
    monkeypatch.setattr(o.time, "sleep", lambda s: None)
    monkeypatch.setattr(o.requests, "post", lambda *a, **k: R(429, headers={"Retry-After": "1"}))
    items, meta = o.read("k", "openrouter/x/y:free", "P", "doc", reader.SCHEMA)
    assert items == [] and meta == {"error": "HTTP 429", "refused": True}


def test_error_in_200_body(monkeypatch):
    monkeypatch.setattr(o.requests, "post", lambda *a, **k: R(200, {"error": {"message": "upstream down"}}))
    assert o.read("k", "openrouter/x/y:free", "P", "doc", reader.SCHEMA)[1]["error"] == "upstream down"


def test_fit_cuts_to_context():
    t = "x" * 1_000_000
    cut = o.fit(t, 32_000, 1000)
    assert len(cut) == int((32_000 - o.OUT_TOKENS) * o.CHARS_PER_TOKEN) - 1000
    assert o.fit("short", 32_000, 1000) == "short" and o.fit(t, None, 0) == t


def test_free_models_only_zero_priced_free_ids(monkeypatch):
    data = {"data": [{"id": "a/b:free", "pricing": {"prompt": "0", "completion": "0"}, "context_length": 9},
                     {"id": "a/c", "pricing": {"prompt": "0", "completion": "0"}},
                     {"id": "a/d:free", "pricing": {"prompt": "0.1", "completion": "0"}}]}
    monkeypatch.setattr(o.requests, "get", lambda *a, **k: type("G", (), {"raise_for_status": lambda s: None, "json": lambda s: data})())
    assert [m["id"] for m in o.free_models()] == ["a/b:free"]


def test_file_name():
    assert reader.fname("openrouter/nvidia/n-3:free") == "openrouter__nvidia__n-3-free"
    assert reader.fname("gemini-3.8-flash") == "gemini-3.8-flash"


def test_non_json_body(monkeypatch):
    class Bad(R):
        def json(self):
            raise ValueError("no")
    monkeypatch.setattr(o.requests, "post", lambda *a, **k: Bad(200))
    assert o.read("k", "openrouter/x/y:free", "P", "doc", reader.SCHEMA)[1]["error"] == "answer body is not JSON"
