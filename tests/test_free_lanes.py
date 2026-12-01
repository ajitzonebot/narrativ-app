"""Free lanes read first, Claude confirms (owner, 1 Dec 2026: "yes do it, make sure this change doesnt affect anything, make
entire code aligned with this new PR"): lane H (promise history, narrativ/histlane.py) and lane P (why the price is down,
narrativ/pblane.py). Model calls are stubs."""
import json
import threading
from collections import Counter
from datetime import date, datetime

from narrativ import histlane as HL
from narrativ import next as NX
from narrativ import pblane as PF
from narrativ import reader as R

CALL = ("Good morning. Moderator: welcome to the Q4 FY25 call. Management: We expect revenue of Rs 1,000 crore in FY26. "
        "We will commission the new plant by March 2026. Our team is strong and we are optimistic about the future. "
        "Analyst: what about margins? Management: margins should stay around 18%. " + "Filler text. " * 40)
LATER = ("Moderator: welcome to the Q4 FY26 call. Management: Revenue for FY26 was Rs 1,040 crore, ahead of our guidance. "
         "The new plant was commissioned in June 2026, a quarter later than planned. " + "More text. " * 40)
U1 = "https://nsearchives.nseindia.in/corporate/X_20250520_Transcript.pdf"
U2 = "https://nsearchives.nseindia.in/corporate/X_20260521_Transcript.pdf"


class Q:
    """quota.Quota as the lanes use it: every model has `n` calls left."""
    def __init__(self, n=500):
        self.n, self.taken = n, Counter()

    def left(self, m):
        return self.n

    def take(self, m, est, stop_at=None, cap=None):
        self.taken[m] += 1
        return True

    def ok(self, m):
        pass

    def refused(self, m):
        return False

    def gone(self, m):
        pass


ROWS = [
    {"kind": "guidance", "text": "Revenue of Rs 1,000 crore in FY26", "value": 1000, "unit": "Rs crore", "due": "2026-03-31",
     "quote": "We expect revenue of Rs 1,000 crore in FY26."},
    {"kind": "capacity", "text": "Plant by March 2026", "value": None, "unit": None, "due": "2026-03-31",
     "quote": "We will commission the new plant by March 2026."},
    {"kind": "other", "text": "Team is strong", "value": None, "unit": None, "due": None,
     "quote": "Our team is strong and we are optimistic about the future."},
    {"kind": "guidance", "text": "Revenue will double", "value": 2000, "unit": "Rs crore", "due": "2027-03-31",
     "quote": "We expect revenue to double to Rs 2,000 crore."},  # a paraphrase: not in the call
]


# ---------------------------------------------------------------- lane H: reading past calls
def test_accept_keeps_dated_or_numeric_verbatim_rows_only():
    kept, drop = HL.accept([dict(r) for r in ROWS], CALL, "2025-05-20")
    assert [r["quote"] for r in kept] == [ROWS[0]["quote"], ROWS[1]["quote"]]
    assert all(r["source"] == "history" for r in kept)
    assert drop["quote not verbatim"] == 1 and drop["not dated or numeric"] == 1


def test_accept_flags_a_due_the_quote_does_not_state():
    r = {"kind": "margin", "text": "Margins around 18%", "value": 18, "unit": "%", "due": "2026-03-31",
         "quote": "margins should stay around 18%."}
    kept, drop = HL.accept([r], CALL, "2025-05-20")
    assert len(kept) == 1 and kept[0]["due"] is None and kept[0]["due_unsupported"] == "2026-03-31"
    assert drop["flagged: due not stated in quote"] == 1


def _stub_lane(monkeypatch, texts, answers):
    calls = []

    def fake_lane(lane, key, text, est, stop_at, quota, bad400, log, name, prompt=None, schema=None):
        calls.append((name, prompt is not None))
        return answers.pop(0), {"_t0": 0}, lane[0], True
    monkeypatch.setattr(R, "_read_lane", fake_lane)
    from narrativ import packs
    monkeypatch.setattr(packs, "doc_text", lambda u, ns, kind=None: (texts.get(u), None, u))
    monkeypatch.setattr(R, "STORE", R.STORE.__class__(str(R.STORE)) if False else R.STORE)
    return calls


def test_run_reads_listed_calls_and_queues_gemma_checks(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "STORE", tmp_path / "store.json")
    monkeypatch.setattr(HL.HD, "STORE", tmp_path / "history_docs.json")
    calls = _stub_lane(monkeypatch, {U1: CALL}, [[dict(r) for r in ROWS]])
    store, log, checks = {}, Counter(), []
    item = {"symbol": "X.NS", "task": "promise_history", "history_docs": [{"date": "2025-05-20", "url": U1}]}
    HL.run(["gemini-3.5-flash-lite"], "k", store, threading.Lock(), 1e12, [object()], log, Q(), checks, [item])
    e = store[U1]["hist"]
    assert len(e["rows"]) == 2 and e["call_date"] == "2025-05-20" and log["hist_read"] == 1
    assert len(checks) == 2 and checks[0][1] == "hist"          # lane D checks the dated rows
    assert calls == [("hist", False)]                            # the reader's own prompt
    assert HL.todo([item], {"checked": {}}, store) == []         # read once


def test_run_leaves_the_reserve():
    store, log = {}, Counter()
    item = {"symbol": "X.NS", "task": "promise_history", "history_docs": [{"date": "2025-05-20", "url": U1}]}
    HL.run(["m"], "k", store, threading.Lock(), 1e12, [object()], log, Q(n=HL.RESERVE), None, [item])
    assert store == {} and log["hist_stop_reserve"] == 1


def test_check_grades_needs_a_verbatim_outcome_quote():
    batch = [(U1, 0, ROWS[0]), (U1, 1, ROWS[1])]
    raw = [{"n": 1, "status": "beat", "quote": "Revenue for FY26 was Rs 1,040 crore, ahead of our guidance."},
           {"n": 2, "status": "delayed", "quote": "The plant came up late."},           # paraphrase: dropped
           {"n": 3, "status": "missed", "quote": "Revenue for FY26 was Rs 1,040 crore"}]  # no such statement
    got = HL.check_grades(raw, batch, LATER, U2, "2026-05-21", "m")
    assert list(got) == [0] and got[0]["status"] == "beat" and got[0]["source"] == U2
    assert HL.check_grades([{"n": 1, "status": "raised", "quote": "Revenue for FY26 was Rs 1,040 crore"}], batch, LATER, U2, "d", "m") == {}


def test_grade_asks_the_first_document_after_the_due_date(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "STORE", tmp_path / "store.json")
    store = {U1: {"s": "X.NS", "kind": "transcript", "date": "2025-05-20",
                  "hist": {"rows": [dict(ROWS[0]), dict(ROWS[1])], "call_date": "2025-05-20", "at": "2026-12-01"}}}
    answer = [{"n": 1, "status": "beat", "quote": "Revenue for FY26 was Rs 1,040 crore, ahead of our guidance."},
              {"n": 2, "status": "delayed", "quote": "The new plant was commissioned in June 2026, a quarter later than planned."}]
    calls = _stub_lane(monkeypatch, {U2: LATER}, [answer])
    log = Counter()
    docs = [{"s": "X.NS", "url": U2, "date": "2026-05-21", "kind": "transcript"},
            {"s": "X.NS", "url": "https://x/old.pdf", "date": "2025-01-10", "kind": "transcript"}]
    HL.grade(["m"], "k", store, threading.Lock(), 1e12, [object()], log, Q(), docs)
    rows = store[U1]["hist"]["rows"]
    assert rows[0]["proposed"]["status"] == "beat" and rows[1]["proposed"]["status"] == "delayed"
    assert rows[0]["proposed"]["source"] == U2 and calls == [("hist_grade", True)]
    HL.grade(["m"], "k", store, threading.Lock(), 1e12, [object()], log, Q(), docs)  # graded once
    assert log["hist_graded_calls"] == 1


def test_grade_moves_to_the_next_document_and_skips_refusals(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "STORE", tmp_path / "store.json")
    U3 = "https://x/later2.pdf"
    store = {U1: {"s": "X.NS", "kind": "transcript", "date": "2025-05-20",
                  "hist": {"rows": [dict(ROWS[0])], "call_date": "2025-05-20", "at": "2026-12-01"}}}
    docs = [{"s": "X.NS", "url": U2, "date": "2026-05-21", "kind": "transcript"},
            {"s": "X.NS", "url": U3, "date": "2026-08-10", "kind": "transcript"}]
    from narrativ import packs
    monkeypatch.setattr(packs, "doc_text", lambda u, ns, kind=None: (LATER, None, u))
    seen = []

    def refused(lane, key, text, est, stop_at, quota, bad400, log, name, prompt=None, schema=None):
        seen.append(name)
        return None, None, None, True
    monkeypatch.setattr(R, "_read_lane", refused)
    HL.grade(["m"], "k", store, threading.Lock(), 1e12, [object()], Counter(), Q(), docs)
    assert "grade_tried" not in store[U1]["hist"]["rows"][0]          # a refusal is not the document's answer
    monkeypatch.setattr(R, "_read_lane", lambda *a, **k: ([{"n": 1, "status": "unknown"}], {}, "m", True))
    HL.grade(["m"], "k", store, threading.Lock(), 1e12, [object()], Counter(), Q(), docs)
    assert store[U1]["hist"]["rows"][0]["grade_tried"] == [U2]       # U2 does not say: U3 is asked next
    assert HL.settling_doc(HL._docs_of(store, docs)["X.NS"], date(2026, 3, 31), {U2})[1] == U3


# ---------------------------------------------------------------- lane H: confirm items in the feed
def _rows_doc(tmp_path, store, items, today):
    return HL.publish(store, items, today, tmp_path / "history_rows.json")


def test_publish_and_confirm_item(monkeypatch, tmp_path):
    monkeypatch.setattr(HL.HD, "STORE", tmp_path / "history_docs.json")
    store = {U1: {"s": "X.NS", "kind": "transcript", "date": "2025-05-20",
                  "hist": {"rows": [dict(ROWS[0])], "call_date": "2025-05-20", "model": "m", "at": "2026-12-01"}},
             U2: {"s": "X.NS", "kind": "transcript", "date": "2025-08-20", "hist": {"fails": 3, "error": "no text layer"}}}
    item = {"symbol": "X.NS", "task": "promise_history", "pos": "history", "reason": "promise history: 0 past calls read",
            "history_docs": [{"date": "2025-05-20", "url": U1, "title": "Q4 FY25"}, {"date": "2025-08-20", "url": U2}],
            "data_date": "2026-12-01"}
    doc = _rows_doc(tmp_path, store, [item], date(2026, 12, 1))
    assert doc["stocks"]["X.NS"]["failed"][0]["url"] == U2 and doc["pending"] == {}
    mode, served = HL.confirm_item(item, doc, "2026-12-01")
    assert mode == "confirm" and served["free_rows"][0]["rows"][0]["quote"] == ROWS[0]["quote"]
    assert [d["url"] for d in served["claude_reads"]] == [U2] and served["reason"].startswith("promise history, read by the free")
    assert NX._group(served) == "history_confirm"
    # a call not read yet: waits WAIT_DAYS from when it was first listed, then Claude reads it as before
    U3 = "https://x/third.pdf"
    item3 = {**item, "history_docs": item["history_docs"] + [{"date": "2025-02-01", "url": U3}]}
    doc = _rows_doc(tmp_path, store, [item3], date(2026, 12, 1))
    assert doc["pending"] == {U3: "2026-12-01"}
    assert HL.confirm_item(item3, doc, "2026-12-02")[0] == "wait"
    mode, served = HL.confirm_item(item3, doc, "2026-12-05")
    assert mode == "confirm" and [d["url"] for d in served["claude_reads"]] == [U2, U3]
    # nothing read by the lane: Claude reads, as before; before the lane's first file: as before
    assert HL.confirm_item({**item, "symbol": "Y.NS"}, {**doc, "stocks": {}, "pending": {}}, "2026-12-05")[0] == "claude"
    assert HL.confirm_item(item, {}, "2026-12-05") == ("claude", item)


def test_feed_serves_confirm_items_and_holds_unread_calls(monkeypatch, tmp_path):
    monkeypatch.setattr(NX, "OUT", tmp_path)
    store = {U1: {"s": "X.NS", "kind": "transcript", "date": "2025-05-20",
                  "hist": {"rows": [dict(ROWS[0])], "call_date": "2025-05-20", "model": "m", "at": "2026-12-01"}}}
    monkeypatch.setattr(HL.HD, "STORE", tmp_path / "history_docs.json")
    done = {"symbol": "X.NS", "task": "promise_history", "pos": "history", "history_docs": [{"date": "2025-05-20", "url": U1}],
            "data_date": "2026-12-01", "reason": "promise history: 0 past calls read"}
    wait = {"symbol": "W.NS", "task": "promise_history", "pos": "history", "history_docs": [{"date": "2025-05-20", "url": "https://x/w.pdf"}],
            "data_date": "2026-12-01", "reason": "promise history: 0 past calls read"}
    doc = HL.publish(store, [done, wait], date(2026, 12, 1), tmp_path / "history_rows.json")
    monkeypatch.setattr(NX, "hist_rows", lambda: doc)
    now = datetime(2026, 12, 1, 9, 0, tzinfo=NX.IST)
    out, sk = NX.ladder({"date": "2026-12-01", "items": [done, wait]}, {}, {}, {}, {}.get, "catalyst", "2026-12-01", now)
    assert [x["symbol"] for x in out] == ["X.NS"] and out[0]["free_rows"] and sk == {HL.wait_reason(): 1}
    assert NX.as_served(out[0], {})["group"] == "history_confirm"


# ---------------------------------------------------------------- lane P: why the price is down
DOC_A = "https://nsearchives.nseindia.in/corporate/P_plant.pdf"
TEXT_A = "Intimation: a fire at our Pune plant has stopped production for about six weeks. Insurance claims are being filed."


def test_checked_and_decide():
    texts = [(DOC_A, TEXT_A)]
    a = PF.checked({"cause": "real problem", "why": "plant fire", "quote": "a fire at our Pune plant has stopped production",
                    "doc": 1}, texts, "gemma")
    assert a["source"] == DOC_A and a["cause"] == "real problem"
    bad = PF.checked({"cause": "real problem", "why": "x", "quote": "the plant burned down", "doc": 1}, texts, "lite")
    assert bad["cause"] == "still unknown" and bad["rejected"] == "real problem"
    assert PF.checked({"cause": "bad luck"}, texts, "m") is None
    agree = PF.decide([a, dict(a, model="lite")], buy=False, look=None)
    assert agree["agree"] is True and agree["claude"] is False and agree["cause"] == "real problem"
    split = PF.decide([a, bad], buy=False, look=None)
    assert split["agree"] is False and split["claude"] and "disagree" in split["claude_why"]
    assert PF.decide([a, dict(a, model="lite")], buy=True, look=None)["claude_why"] == "a Buy or Buy candidate"
    unk = {"cause": "still unknown", "why": "nothing", "model": "gemma"}
    assert PF.decide([unk, dict(unk, model="lite")], buy=False, look=3)["claude"]
    assert not PF.decide([unk, dict(unk, model="lite")], buy=False, look=2)["claude"]


def test_run_answers_falls(monkeypatch, tmp_path):
    for k, v in (("FREE", tmp_path / "pb_free.json"), ("BREAKS", tmp_path / "price_breaks.json"), ("PACKS", tmp_path / "packs")):
        monkeypatch.setattr(PF, k, v)
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs" / "P.NS.json").write_text(json.dumps({"documents": [], "filings": [{"url": DOC_A}], "events": []}))
    (tmp_path / "packs" / "E.NS.json").write_text(json.dumps({"documents": [], "filings": [], "events": []}))
    falls = [{"symbol": "P.NS", "line": "Unexplained: down 30%.", "window": ["2026-08-01", "2026-12-01"],
              "looks": {"since": "2026-08-01", "first": "2026-12-01"}},
             {"symbol": "E.NS", "line": "Unexplained: down 25%.", "window": ["2026-09-01", "2026-12-01"],
              "looks": {"since": "2026-09-01", "first": "2026-12-01"}},
             {"symbol": "N.NS", "line": "Unexplained.", "window": ["2026-09-01", "2026-12-01"]}]  # no pack yet
    (tmp_path / "price_breaks.json").write_text(json.dumps({"items": falls}))
    from narrativ import packs
    monkeypatch.setattr(packs, "doc_text", lambda u, ns, kind=None: (TEXT_A if u == DOC_A else None, None, u))
    reply = json.dumps({"cause": "real problem", "why": "plant fire", "quote": "a fire at our Pune plant has stopped production",
                        "doc": 1})
    asked = []
    log = Counter()
    doc = PF.run("k", threading.Lock(), 1e12, [object()], log, Q(), ask=lambda m, p: asked.append(m) or reply,
                 today=date(2026, 12, 2), lanes={"gemma": ["gemma-4-31b-it"], "lite": ["gemini-3.5-flash-lite"]})
    p = doc["stocks"]["P.NS"]
    assert p["cause"] == "real problem" and p["agree"] is True and not p["claude"] and p["read"] == [DOC_A]
    assert asked == ["gemma-4-31b-it", "gemini-3.5-flash-lite"]
    e = doc["stocks"]["E.NS"]
    assert e["cause"] == "still unknown" and e["models"] == [PF.BY_CODE] and e["read"] == []
    assert "N.NS" not in doc["stocks"] and log["pb_wait_pack"] == 1
    # answered: not read again until its next look falls due
    asked.clear()
    PF.run("k", threading.Lock(), 1e12, [object()], Counter(), Q(), ask=lambda m, p: asked.append(m) or reply,
           today=date(2026, 12, 3), lanes={"gemma": ["g"], "lite": ["l"]})
    assert asked == []


def test_run_leaves_a_fall_unanswered_when_no_model_has_allowance(monkeypatch, tmp_path):
    for k, v in (("FREE", tmp_path / "pb_free.json"), ("BREAKS", tmp_path / "price_breaks.json"), ("PACKS", tmp_path / "packs")):
        monkeypatch.setattr(PF, k, v)
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs" / "P.NS.json").write_text(json.dumps({"filings": [{"url": DOC_A}]}))
    (tmp_path / "price_breaks.json").write_text(json.dumps({"items": [{"symbol": "P.NS", "line": "x", "window": ["2026-08-01", "d"]}]}))
    from narrativ import packs
    monkeypatch.setattr(packs, "doc_text", lambda u, ns, kind=None: (TEXT_A, None, u))
    log = Counter()
    doc = PF.run("k", threading.Lock(), 1e12, [object()], log, Q(n=PF.RESERVE), ask=lambda m, p: "{}", today=date(2026, 12, 2),
                 lanes={"gemma": ["g"], "lite": ["l"]})
    assert doc["stocks"] == {} and log["pb_stop_quota"] == 1


def test_feed_route_and_claude_item():
    looks = {"since": "2026-08-01", "first": "2026-12-01"}
    it = {"symbol": "P.NS", "pos": "price_break", "price_break_since": "2026-08-01", "pb_looks": looks, "data_date": "2026-12-01",
          "reason": "price broken"}
    ans = {"date": "2026-12-02", "since": "2026-08-01", "cause": "real problem", "why": "fire", "quote": "q", "source": DOC_A,
           "claude": False}
    t = date(2026, 12, 3)
    assert PF.feed_route(it, None, ans, False, t)[0] == "skip"
    assert PF.feed_route(it, None, {**ans, "claude": True, "claude_why": "a Buy or Buy candidate"}, True, t)[0] == "claude"
    d2 = date(2026, 12, 2)
    assert PF.feed_route(it, None, None, False, d2)[0] == "wait"                   # the lane's turn
    assert PF.feed_route(it, None, None, False, d2, lane_on=False)[0] == "old"     # before the lane first ran
    assert PF.feed_route(it, None, None, True, d2)[0] == "old"                     # a Buy does not wait
    assert PF.feed_route(it, None, None, False, t)[0] == "old"                     # not answered in WAIT_DAYS
    newer = {"date": "2026-12-03", "cause": "market", "why": "w", "quote": "q", "source": "s"}
    assert PF.feed_route(it, newer, ans, False, t)[0] == "old"                     # Claude's own research wins
    assert PF.feed_route(it, None, ans, False, date(2026, 12, 8))[0] == "wait"     # look 1 (8 Dec) is the lane's again
    other_fall = {**ans, "since": "2026-05-01"}
    assert PF.feed_route(it, None, other_fall, False, date(2026, 12, 2))[0] == "wait"  # an answer about an older fall
    ci = PF.claude_item(it, {**ans, "claude_why": "the two free models disagree"})
    assert ci["pb_free"]["cause"] == "real problem" and "the two free models disagree" in ci["reason"]


def test_latest_prefers_claude_on_a_tie():
    mine = {"date": "2026-12-02", "cause": "market"}
    free = {"date": "2026-12-02", "cause": "sentiment"}
    assert PF.latest(mine, free) is mine
    assert PF.latest({"date": "2026-12-01", "cause": "market"}, free)["by"] == "free"
    assert PF.latest(None, {"date": "2026-12-02", "cause": "nonsense"}) is None
