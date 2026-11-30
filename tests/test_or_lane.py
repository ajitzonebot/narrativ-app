"""Lane F (narrativ/orlane.py): OpenRouter free reader beside the Gemini lanes. Its rows pass reader.clean, are stored
apart, count in agreement, and are shown after the Gemini rows only when they are not the same statement."""
import threading
from collections import Counter

from narrativ import orlane, packs
from narrativ import openrouter as o
from narrativ import reader as R

TEXT = "Intro. " * 100 + "We expect revenue to grow 20% in FY27. We will add a new plant of 500 tonnes by March 2027. " + "End. " * 100
DOC = {"url": "u.pdf", "s": "X.NS", "kind": "transcript", "date": "2026-11-01"}


def _setup(monkeypatch, tmp_path, answers, left=40):
    monkeypatch.setattr(R, "STORE", tmp_path / "store.json")
    monkeypatch.setattr(o, "key", lambda: "k")
    monkeypatch.setattr(o, "free_models", lambda k=None: [{"id": orlane.OR_MODEL.removeprefix(o.PREFIX), "context": 1_000_000}])
    monkeypatch.setattr(o, "free_left", lambda k: left)
    monkeypatch.setattr(orlane.time, "sleep", lambda s: None)
    monkeypatch.setattr(packs, "doc_text", lambda url, ns, kind=None: (TEXT, 3, "pdf"))
    it = iter(answers)
    monkeypatch.setattr(o, "read", lambda *a, **k: next(it))


def test_reads_cleans_and_tags(monkeypatch, tmp_path):
    rows = [{"kind": "guidance", "text": "Revenue up 20% in FY27", "quote": "We expect revenue to grow 20% in FY27."},
            {"kind": "capex", "text": "made up", "quote": "We will build ten plants."}]
    _setup(monkeypatch, tmp_path, [(rows, {"finish": "stop"})])
    store, log = {}, Counter()
    orlane.run([DOC], store, threading.Lock(), 10 ** 12, [object()], log)
    e = store["u.pdf"]["or"]
    assert [r["quote"] for r in e["rows"]] == ["We expect revenue to grow 20% in FY27."]
    assert e["rows"][0]["source"] == "openrouter" and e["dropped"] == {"quote not verbatim": 1} and log["or_read"] == 1


def test_stops_near_reserve_and_after_three_failures(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, [], left=orlane.OR_RESERVE)
    store, log = {}, Counter()
    orlane.run([DOC], store, threading.Lock(), 10 ** 12, [object()], log)
    assert store == {} and log["or_stop_quota"] == 1
    _setup(monkeypatch, tmp_path, [([], {"error": "HTTP 502"})] * 5)
    docs = [{**DOC, "url": f"u{i}.pdf"} for i in range(5)]
    store, log = {}, Counter()
    orlane.run(docs, store, threading.Lock(), 10 ** 12, [object()], log)
    assert log["or_errors"] == 3 and all(store[f"u{i}.pdf"]["or"]["fails"] == 1 for i in range(3)) and "u3.pdf" not in store


def test_skipped_without_key_or_when_not_free(monkeypatch, tmp_path):
    monkeypatch.setattr(o, "key", lambda: None)
    store, log = {}, Counter()
    orlane.run([DOC], store, threading.Lock(), 10 ** 12, [None], log)
    assert store == {}
    monkeypatch.setattr(o, "key", lambda: "k")
    monkeypatch.setattr(o, "free_models", lambda k=None: [])
    orlane.run([DOC], store, threading.Lock(), 10 ** 12, [None], log)
    assert store == {} and log["or_skipped_not_free"] == 1


def test_todo_skips_read_and_failed():
    store = {"a": {"or": {"rows": []}}, "b": {"or": {"fails": 3}}, "c": {"or": {"fails": 1}}}
    docs = [{"url": u} for u in "abcd"]
    assert [d["url"] for d in orlane.todo(docs, store)] == ["c", "d"]


def test_agreement_and_extras_with_lane_f():
    same = "We expect revenue to grow 20% in FY27."
    e = {"flash": {"rows": [{"quote": same}]},
         "or": {"rows": [{"quote": same, "source": "openrouter"}, {"quote": "We will add a new plant of 500 tonnes by March 2027."}]}}
    assert R.label_agreement({"u": e}) == 2
    assert e["flash"]["rows"][0]["agree"] and not e["or"]["rows"][1]["agree"]
    extra, n = R.extras(e, e["flash"]["rows"])
    assert [x["quote"] for x in extra] == ["We will add a new plant of 500 tonnes by March 2027."] and n == {"or": 1}
    assert R.best({"or": e["or"]}) is e["or"]  # a document only lane F read is still shown


def test_pack_note_names_lane_f():
    same = "We expect revenue to grow 20% in FY27."
    store = {"u": {"lite": {"rows": [{"quote": same}], "model": "m", "at": "2026-11-30"},
                   "or": {"rows": [{"quote": "We will add a new plant of 500 tonnes by March 2027."}], "model": orlane.OR_MODEL, "at": "2026-11-30"}}}
    d = {"url": "u"}
    assert packs.attach_reader(d, store)
    assert len(d["reader"]["rows"]) == 2 and d["reader"]["openrouter"]["rows"] == 1 and "openrouter" in d["reader"]["note"]
