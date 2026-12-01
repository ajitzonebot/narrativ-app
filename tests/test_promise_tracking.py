"""Promise tracking in the research queue (owner, 30 Nov 2026: "on the promise tracking, can we also add them in queue";
"upto 2 - 3 years of calls would be good"): past-due targets to grade, promise history items and their progress, the live
feed's order and refill, validation of the new fields, the ledger / monitor reading graded and past items, the database."""
import json
from collections import Counter
from datetime import date, datetime

import pytest

from narrativ import funnel as FN
from narrativ import ledger as LG
from narrativ import monitor as MO
from narrativ import next as NX
from narrativ import overdue as OD
from narrativ import promisehist as PH
from narrativ import requeue as RQ
from narrativ import verify as V

TODAY = date(2026, 11, 30)


@pytest.fixture(autouse=True)
def _no_live_free_rows(monkeypatch):
    """These tests build their own queue: the free models' past-call rows (docs/data/history_rows.json) are not read. On 1 Dec
    2026 at 21:48 IST the reader first published that file with a date, the feed then held these items for the free reader
    (histlane.confirm_item "wait") and two tests failed in CI on live data, not on a code change."""
    monkeypatch.setattr(NX, "hist_rows", lambda: {})


def drv(text="New plant operational from July 2026", due="2026-07-31", **k):
    return {"kind": "capacity", "text": text, "due": due, "date": "2026-05-20", "quote": "q", "source": "u", "due_verified": True, **k}


# ---------- A. grading: past-due driver targets queue a recheck ----------

def test_past_due_driver_target_queues_a_grading_recheck():
    raw = {"A.NS": {"updated": "2026-11-01", "drivers": [{"text": "x"}]}}
    ver = {"A.NS": {"drivers": [drv(), drv("Line 2 by March 2027", "2027-03-31")]}}  # the verifier dated the first from its quote
    p = OD.plan(raw, {}, TODAY, lambda s: [], set(), 3, verified=ver)
    assert p["overdue"] == [] and [s for s, _ in p["grade"]] == ["A.NS"]
    items = p["grade"][0][1]
    assert [x["kind"] for x in items] == ["target"] and items[0]["days_late"] == 122 and items[0]["id"].startswith("target-")
    r = OD.grade_reason(items)
    assert r.startswith("grade: 1 forward target past due and not graded (oldest 122 days late)") and "delivered / beat / partly" in r
    assert RQ.pos_group({"reason": r}) == "grade"


def test_graded_unconfirmed_or_recent_targets_are_not_queued():
    graded = drv(outcome={"status": "delivered", "date": "2026-08-01", "text": "done", "quote": "q", "source": "u"})
    unconfirmed = drv(due_verified=False)
    ver = {"A.NS": {"drivers": [graded, unconfirmed]}}
    assert OD.plan({"A.NS": {"updated": "2026-11-01"}}, {}, TODAY, lambda s: [], set(), 3, verified=ver)["grade"] == []
    # an unverified grade (nothing filed yet) is asked again, after the cooldown or when a document is filed
    ver = {"A.NS": {"drivers": [drv(outcome={"status": "unverified", "date": "2026-11-29", "text": "no filing yet"})]}}
    assert OD.plan({"A.NS": {"updated": "2026-11-29"}}, {}, TODAY, lambda s: [], set(), 3, verified=ver)["grade"] == []
    assert OD.plan({"A.NS": {"updated": "2026-11-29"}}, {}, TODAY, lambda s: [{"url": "x"}], set(), 3, verified=ver)["grade"]
    assert OD.plan({"A.NS": {"updated": "2026-11-20"}}, {}, TODAY, lambda s: [], set(), 3, verified=ver)["grade"]


def test_targets_ride_with_other_overdue_items_in_the_overdue_group():
    raw = {"A.NS": {"updated": "2026-11-01", "promises": [{"id": "p", "promise": "Margin 20% in H1", "due": "2026-09-30", "status": "pending"}]}}
    p = OD.plan(raw, {}, TODAY, lambda s: [], set(), 3, verified={"A.NS": {"drivers": [drv()]}})
    assert p["grade"] == [] and [x["kind"] for x in p["overdue"][0][1]] == ["promise", "target"]
    assert "1 promise, 1 forward target past due" in OD.reason(p["overdue"][0][1])


# ---------- B. promise history: progress, next calls, order ----------

ROWS = [[f"20{y}-{m}-1{d}", "transcript", f"Transcript Q{q}", f"https://x/T{y}{m}.pdf"]
        for y, m, d, q in ((26, "11", 0, 2), (26, "08", 1, 1), (26, "05", 2, 4), (26, "02", 3, 3), (25, "11", 4, 2), (25, "08", 5, 1),
                           (25, "05", 6, 4), (25, "02", 7, 3), (24, "11", 8, 2), (24, "08", 9, 1), (24, "05", 0, 4), (24, "02", 1, 3),
                           (23, "11", 2, 2), (23, "05", 3, 4))] + [["2025-08-15", "recording", "Audio", "https://x/a.mp3"]]


def test_history_starts_before_the_oldest_promise_and_continues_where_it_stopped():
    th = {"promises": [{"made_on": "2026-08-11"}, {"made_on": "2026-11-10"}]}
    first = PH.item("A.NS", "A", th, ROWS, TODAY)
    assert [d["date"] for d in first["history_docs"]] == ["2026-05-12", "2026-02-13", "2025-11-14", "2025-08-15"]  # 4 a item, newest first
    assert first["task"] == "promise_history" and first["pos"] == "history" and first["reason"].startswith("promise history: 0 past calls read")
    th["promise_history"] = {"calls": [{"date": d["date"], "url": d["url"]} for d in first["history_docs"]]}
    nxt = PH.item("A.NS", "A", th, ROWS, TODAY)
    assert [d["date"] for d in nxt["history_docs"]] == ["2025-05-16", "2025-02-17", "2024-11-18", "2024-08-19"]
    assert "4 past calls read, back to Aug 2025" in nxt["reason"] and nxt["history"]["calls_read"] == 4
    th["promise_history"]["calls"] += [{"date": d["date"], "url": d["url"]} for d in nxt["history_docs"]]
    last = PH.item("A.NS", "A", th, ROWS, TODAY)
    # the reach is 1 Dec 2023; a call within a quarter of it completes the history, the May 2023 call is past it
    assert [d["date"] for d in last["history_docs"]] == ["2024-05-10", "2024-02-11", "2023-11-12"]
    th["promise_history"]["calls"] += [{"date": d["date"], "url": d["url"]} for d in last["history_docs"]]
    assert PH.progress(th, TODAY)["complete"] and PH.item("A.NS", "A", th, ROWS, TODAY) is None  # leaves the group


def test_history_done_without_older_calls_and_items_without_a_listing():
    th = {"promise_history": {"calls": [{"date": "2026-08-11", "url": "https://x/1"}], "done": True, "note": "listed 2025"}}
    assert PH.item("A.NS", "A", th, ROWS, TODAY) is None
    no_list = PH.item("B.NS", "B", {}, None, TODAY)
    assert no_list["history_docs"] == [] and "waits until the daily run lists its older earnings calls" in no_list["reason"]


def test_history_order_verified_buys_then_candidates_then_readiness():
    keys = {"rest1": PH.order_key("Hold", None, None, 1), "cand": PH.order_key("Hold", "pending", "Buy", 50),
            "vbuy": PH.order_key("Buy", "pass", None, 90), "rest9": PH.order_key("Hold", None, None, 9), "norank": PH.order_key(None, None, None, None)}
    assert sorted(keys, key=keys.get) == ["vbuy", "cand", "rest1", "rest9", "norank"]


# ---------- live feed: order and never running dry ----------

NOW = datetime(2026, 11, 30, 10, 0, tzinfo=NX.IST)


def it(s, task, pos, **k):
    return {"symbol": s, "task": task, "pos": pos, **k}


def test_feed_serves_grading_with_rechecks_and_history_after_everything():
    calls = [{"date": "2026-08-01", "url": "https://nsearchives.nseindia.in/corporate/H_transcript.pdf"}]
    q = [it("H", "promise_history", "history", history_docs=calls), it("H0", "promise_history", "history"), it("G", "recheck", "grade"),
         it("S", "recheck", "stale"), it("F", "review_flag", "flag"), it("N", "enrich", "no_driver")]
    got, sk = NX.ladder({"date": "2026-11-30", "items": q}, {}, {"N": {}}, {}, {"N": {"docs_checked": True, "readable_docs": 1}}.get,
                        "catalyst", "2026-11-30", NOW)
    assert [x["symbol"] for x in got] == ["G", "S", "N", "H"]  # catalyst skips the red flag (a review task)
    assert sk[NX.HIST_NO_DOCS] == 1  # H0 lists no past call: the runs cannot search the archives (1 Dec 2026)


def test_refill_builds_grading_and_history_items_when_nothing_is_left(tmp_path, monkeypatch):
    monkeypatch.setattr(NX, "OUT", tmp_path)
    (tmp_path / "research.json").write_text(json.dumps({"A.NS": {"drivers": [drv()]}}))
    (tmp_path / "picks.json").write_text(json.dumps({"picks": [{"s": "B.NS", "dc": "Buy", "vf": "pass", "rk": 5},
                                                               {"s": "A.NS", "dc": "Hold", "rk": 1}]}))
    theses = {"A.NS": {"updated": "2026-11-01"}, "B.NS": {"updated": "2026-11-29"}, "C.NS": {"updated": "2026-11-30"}}
    got, sk = NX.refill([], Counter(), theses, {"items": {}}, "catalyst", "2026-11-30", NOW)
    # the fallback's history items list no past call (no filings index here): held until one is listed (1 Dec 2026)
    assert [(x["symbol"], x["task"]) for x in got] == [("A.NS", "recheck")]
    assert sk[NX.HIST_NO_DOCS] == 2
    assert sk["worked today or since the daily run"] == 1  # C was researched today
    kept, _ = NX.refill([{"symbol": "Z"}], Counter(), theses, {}, "catalyst", "2026-11-30", NOW)
    assert kept == [{"symbol": "Z"}]


def test_history_items_are_dropped_from_the_queue_when_a_run_reports_them_done():
    from narrativ import republish
    q = {"items": [it("A.NS", "promise_history", "history"), it("B.NS", "recheck", "news")]}
    done = {"runs": [{"start": "2026-11-30T12:05", "items": [{"s": "A.NS", "r": "promise_history 4 calls"}]}]}
    assert republish.prune_queue(done, "2026-11-30T10:00", q) == 1 and [x["symbol"] for x in q["items"]] == ["B.NS"]


# ---------- validation of the new fields ----------

def _src(monkeypatch, text="Revenue for FY26 was Rs 412 crore and the plant started commercial production in July 2026."):
    monkeypatch.setattr(V, "fetch_text", lambda u: text)


def test_driver_outcome_validation(monkeypatch):
    _src(monkeypatch)
    ok, w = V.outcome_check({"status": "delivered", "date": "2026-08-05", "text": "Plant started in July 2026", "quote":
                             "the plant started commercial production in July 2026", "source": "https://x/r.pdf"})
    assert w is None and ok["status"] == "delivered"
    assert V.outcome_check({"status": "done", "date": "2026-08-05", "text": "x"})[1].startswith("outcome status must be one of")
    assert "needs date" in V.outcome_check({"status": "missed", "text": "x"})[1]
    assert V.outcome_check({"status": "missed", "date": "2026-08-05", "text": "Revenue Rs 500 crore", "quote": "Revenue for FY26 was Rs 412 crore",
                            "source": "u"})[1] == "outcome: numbers ['500'] in 'text' not in quote"
    ok, w = V.outcome_check({"status": "unverified", "date": "2026-11-30", "text": "Latest results and call read: no word on the plant"})
    assert w is None and "quote" not in ok


def test_history_promise_and_progress_validation():
    base = {"id": "p", "promise": "x", "made_on": "2024-05-20", "status": "delivered", "from_history": True,
            "updates": [{"type": "actual", "date": "2025-05-15"}]}
    assert V.history_check(base) is None
    assert "not 'raised'" in V.history_check({**base, "status": "raised"})
    assert "actual / delayed only" in V.history_check({**base, "updates": [{"type": "raised"}]})
    assert "made_on" in V.history_check({**base, "made_on": "2099-01-01"})
    rej = []
    ph = V.history_progress({"calls": [{"date": "2024-05-20", "url": "https://x/1", "call": "Q4 FY24", "promises": 2},
                                       {"date": "bad", "url": "https://x/2"}], "done": True}, rej)
    assert ph == {"calls": [{"call": "Q4 FY24", "date": "2024-05-20", "url": "https://x/1", "promises": 2}], "done": False, "oldest": "2024-05-20"}
    assert len(rej) == 2  # the undated call, and done without a note


def test_verify_all_keeps_outcome_history_promise_and_progress(monkeypatch):
    _src(monkeypatch)
    th = {"A.NS": {"drivers": [{"kind": "capacity", "text": "Plant from July 2026", "due": "2026-07-31", "date": "2026-02-10",
                                "quote": "the plant started commercial production in July 2026", "source": "https://x/r.pdf",
                                "outcome": {"status": "delivered", "date": "2026-08-05", "text": "Started",
                                            "quote": "started commercial production", "source": "https://x/r.pdf"}}],
                   "promises": [{"id": "fy26", "promise": "FY26 revenue Rs 412 crore", "made_on": "2025-05-20", "due": "2026-05-30",
                                 "quote": "Revenue for FY26 was Rs 412 crore", "source": "https://x/r.pdf", "status": "delivered",
                                 "from_history": True},
                                {"id": "bad", "promise": "x", "made_on": "2025-05-20", "quote": "Revenue for FY26 was Rs 412 crore",
                                 "source": "https://x/r.pdf", "status": "raised", "from_history": True}],
                   "promise_history": {"calls": [{"date": "2025-05-20", "url": "https://x/t.pdf"}]}}}
    out, rep = V.verify_all(th)
    v = out["A.NS"]
    assert v["drivers"][0]["outcome"]["status"] == "delivered"
    assert [p["id"] for p in v["promises"]] == ["fy26"] and v["promises"][0]["from_history"] is True
    assert v["promise_history"]["oldest"] == "2025-05-20"
    assert any(r["field"] == "from_history" for r in rep["A.NS"]["rejected"])


def test_grading_a_driver_does_not_reset_the_audit():
    d = drv()
    graded = {**d, "outcome": {"status": "missed", "date": "2026-08-01", "text": "x"}}
    assert FN._hash(FN._audited({"drivers": [d]}, "drivers")) == FN._hash(FN._audited({"drivers": [graded]}, "drivers"))
    # only a driver's own outcome is left out: an `outcome` elsewhere in an audited field still counts as a change
    assert FN._hash(FN._audited({"scan": {"outcome": "pass"}}, "scan")) != FN._hash(FN._audited({"scan": {"outcome": "fail"}}, "scan"))


# ---------- ledger and monitor ----------

FIN = {"basis": "Consolidated", "quarters": {qe: {"Consolidated": {"q": {"rev": r * 1e7, "exp": r * 0.8e7, "fin": 0.0, "dep": 0.0, "pat": r * 1e6, "eps": 1.0},
                                                                    "end": qe, "filed": str(date.fromordinal(date.fromisoformat(qe).toordinal() + 45)), "flags": []}}
                                             for qe, r in (("2024-06-30", 90), ("2024-09-30", 90), ("2024-12-31", 90), ("2025-03-31", 90),
                                                           ("2025-06-30", 100), ("2025-09-30", 100), ("2025-12-31", 100), ("2026-03-31", 100))}}


def test_ledger_reads_a_drivers_grade():
    rows = LG.rows_from_theses({"A.NS": {"drivers": [drv(outcome={"status": "missed"})], "promises": []}})
    assert rows[0]["status"] == "missed"


def test_monitor_dates_a_past_promise_by_its_events_and_skips_graded_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(MO, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(MO, "SIGNALS", tmp_path / "signals.json")
    cap = {"measure": "capacity", "of": "company", "low": 100, "high": 100, "unit": "MW", "now": 50}
    th = {"ACME.NS": {"quarter": "Q2 FY27", "promises": [
        {"id": "fy26", "promise": "FY26 revenue of Rs 380 crore", "made_on": "2025-05-20", "due": "2026-05-30", "status": "delivered",
         "from_history": True, "target": {"measure": "revenue", "of": "company", "low": 380, "high": 380, "unit": "cr", "fy": "FY26"}},
        {"id": "plant", "promise": "100 MW plant by Jan 2025", "made_on": "2024-05-20", "due": "2025-01-31", "status": "missed",
         "from_history": True, "target": cap},
        {"id": "line", "promise": "100 MW line by Jun 2025", "made_on": "2024-05-20", "due": "2025-06-30", "status": "pending",
         "from_history": True, "target": cap}]}}
    out = MO.run(th, TODAY, {"ACME.NS": FIN})
    sig = json.loads((tmp_path / "signals.json").read_text())["signals"]
    by = {s["item"]: s for s in sig}
    ids = {p["id"]: LG.item_id("ACME.NS", "promise", [p["id"]]) for p in th["ACME.NS"]["promises"]}
    assert by[ids["fy26"]]["status"] == "beat" and by[ids["fy26"]]["date"] == "2026-05-15"  # FY26 filed 15 May 2026, not today
    assert ids["plant"] not in by  # graded "missed" by Narrativ.ai: no "due passed" flag
    assert by[ids["line"]]["kind"] == "due passed" and by[ids["line"]]["date"] == "2025-07-30"
    st = json.loads((tmp_path / "state.json").read_text())["items"]
    assert st[ids["plant"]]["graded"] == "missed" and st[ids["fy26"]]["outcome"] == "beat"
    assert out["signals_today"] == 2
    # conviction and the queue read only the last CONTEXT_DAYS: none of these old events is recent
    monkeypatch.setattr(MO, "_CTX", {})
    assert MO.context("ACME.NS", TODAY)["signals"] == []


def test_history_and_grade_items_meet_the_app_contract(tmp_path, monkeypatch):
    from scripts import check_contract as CC
    monkeypatch.setattr(NX, "OUT", tmp_path)  # no backlog.json: the list is the queue given here
    vs = CC.validators()
    h = PH.item("A.NS", "A Ltd", {}, ROWS, TODAY) | {"why_pos": "Promise history: 1 of 1"}
    g = {"symbol": "B.NS", "name": "B", "task": "recheck", "pos": "grade", "why_pos": RQ.why_pos({"pos": "grade"}),
         "reason": OD.grade_reason([{"kind": "target", "days_late": 5}]),
         "overdue": [{"kind": "target", "what": "x", "due": "2026-11-25", "days_late": 5}]}
    assert not list(vs["queue.schema.json"].iter_errors({"date": "2026-11-30", "items": [g, h]}))
    feed = NX.waiting_list({"date": "2026-11-30", "items": [h, g]}, {}, NOW)
    assert [x["symbol"] for x in feed["items"]][:2] == ["B.NS", "A.NS"]  # grading before history
    assert not list(vs["feed.schema.json"].iter_errors(feed))


# ---------- database ----------

def test_driver_status_in_the_database():
    from narrativ import dbsync
    assert dbsync.driver_status(drv()) == "verified"
    assert dbsync.driver_status(drv(due_verified=False)) == "open"
    assert dbsync.driver_status(drv(outcome={"status": "partly"})) == "partly"
