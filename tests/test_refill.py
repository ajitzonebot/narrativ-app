"""Queue refill (owner, 30 Nov 2026: "whenever the queue runs out of stock, we need a mechanism to load it back ... we need a
threshold"): queuewatch counts what the live feed serves; narrativ/refill.py tops up backlog.json below 150 / 150."""
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from narrativ import config
from narrativ import next as NX
from narrativ import queuewatch as QW
from narrativ import refill as RF

GOLDEN = Path(__file__).parent / "golden" / "queue_2026-11-30"


class _Clock(datetime):
    now_at: datetime

    @classmethod
    def now(cls, tz=None):
        return cls.now_at.astimezone(tz)


def peek(monkeypatch, at: datetime, task: str) -> dict:
    """`python3 -m narrativ.next --task <task> --peek 3` at `at` (claims nothing)."""
    _Clock.now_at = at
    monkeypatch.setattr(NX, "datetime", _Clock)
    return NX.main(["--task", task, "--peek", "3"])


# ---------------------------------------------------------------- 1. the count: recorded inputs of 30 Nov 2026, 21:31 IST
@pytest.fixture
def recorded(tmp_path, monkeypatch):
    """docs/data as committed at 21:31 IST (364010bfe; theses, packs and items trimmed to the fields the feed reads)."""
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "docs" / "data"
    shutil.copytree(GOLDEN, d, ignore=shutil.ignore_patterns("runs"))
    (d / "claims").mkdir()
    return d


T2131 = datetime(2026, 11, 30, 21, 31, tzinfo=QW.IST)


def test_recorded_status_equals_the_feed(recorded, monkeypatch):
    st = QW.build(T2131)
    assert st["waiting"] == st["queued"] == {"review": 43, "catalyst": 31}   # what queue_status.json said at 21:31
    for task in ("review", "catalyst"):
        assert peek(monkeypatch, T2131, task)["waiting"] == st["waiting"][task]


def test_recorded_gap_is_two_runs_sharing_the_43(recorded, monkeypatch):
    """A review run and a catalyst run both started at 21:32 IST: each claims file reached the other run only with its
    push, so the review run took 12 reviews + 8 enriches, the catalyst run the 31 non-review items, 8 of them both."""
    review = json.loads((GOLDEN / "runs" / "review-2026-11-30T16-02-00-00.json").read_text())["items"]
    cat = json.loads((GOLDEN / "runs" / "catalyst-2026-11-30T21-32-05-30.json").read_text())["items"]
    ladder = [x["symbol"] for x in NX.ladder(json.loads((recorded / "queue.json").read_text()),
                                             json.loads((recorded / "backlog.json").read_text()),
                                             json.loads((recorded / "theses.json").read_text()), {"items": {}},
                                             lambda s: NX._load(recorded / "packs" / f"{s}.json", None), "review", "2026-11-30", T2131,
                                             QW.context(json.loads((recorded / "theses.json").read_text()), T2131)["blocked"])[0]]
    assert len(ladder) == 43 and len(review) == 20 and set(review) <= set(ladder)
    assert set(ladder) <= set(review) | set(cat)
    assert sorted(set(review) & set(cat)) == ["APARINDS.NS", "CASTROLIND.NS", "DIFFNKG.NS", "GRSE.NS", "IIFL.NS", "MANAKSTEEL.NS",
                                              "MARKSANS.NS", "PGHL.NS"]
    for f in (GOLDEN / "runs").iterdir():   # both claims files in: nothing of the 43 is left for anyone
        shutil.copy(f, recorded / "claims" / f.name)
    at = datetime(2026, 11, 30, 21, 45, tzinfo=QW.IST)
    st = QW.build(at)
    assert st["queued"] == {"review": 0, "catalyst": 0}
    # the feed then serves its never-dry fallback, counted by queuewatch the same way (it left next.refill out before 30 Nov
    # 2026); its promise histories list no past call here, so they wait for one (1 Dec 2026)
    for task in ("review", "catalyst"):
        assert st["waiting"][task] == peek(monkeypatch, at, task)["waiting"]


def test_empty_ladder_fallback_is_counted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "docs" / "data"
    d.mkdir(parents=True)
    (d / "queue.json").write_text(json.dumps({"date": "2026-11-30", "items": [{"symbol": "A.NS", "task": "recheck", "pos": "news"}]}))
    (d / "theses.json").write_text(json.dumps({"A.NS": {"updated": "2026-11-30"}, "B.NS": {"updated": "2026-11-20"}}))
    w = QW.waiting(json.loads((d / "queue.json").read_text()), {}, json.loads((d / "theses.json").read_text()), T2131)
    assert w["queued"] == {"review": 0, "catalyst": 0}
    # B.NS's promise history, built by next.refill, lists no past call: held until one is listed (1 Dec 2026)
    assert w["waiting"] == {"review": 0, "catalyst": 0}
    assert peek(monkeypatch, T2131, "catalyst")["waiting"] == 0


# ---------------------------------------------------------------- 2. the refill
TODAY = "2026-11-30"
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=QW.IST)


def row(s, **k):
    return {"s": s, "n": s.split(".")[0].title(), "vd": "Watchlist", "pr": 50.0, "dc": "Hold", **k}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "docs" / "data"
    for sub in ("claims", "packs", "stocks"):
        (d / sub).mkdir(parents=True)
    q = {"date": TODAY, "items": [{"symbol": "A.NS", "name": "A", "task": "review", "pos": "complete", "reason": "r", "why_pos": "w"},
                                  {"symbol": "B.NS", "name": "B", "task": "recheck", "pos": "news", "reason": "r", "why_pos": "w"}]}
    (d / "queue.json").write_text(json.dumps(q, indent=1))
    (d / "backlog.json").write_text(json.dumps({"date": TODAY, "items": []}))
    old = "2026-11-20"
    theses = {
        "A.NS": {"updated": old}, "B.NS": {"updated": old},
        "K.NS": {"updated": old, "promises": [{"id": 1, "promise": "plant by Oct", "due": "2026-10-01", "status": "pending"}]},
        "S.NS": {"updated": "2026-08-01"},                       # stale, with an announcement since
        "G.NS": {"updated": old, "drivers": [{"text": "Revenue Rs 500 crore in FY27 H1", "due": "2026-10-15"}]},
        "Q.NS": {"updated": old},                                # researched, unexplained price fall
        "H1.NS": {"updated": old}, "H2.NS": {"updated": old},    # promise history
        "W.NS": {"updated": TODAY},                              # worked since the daily run
        "C.NS": {"updated": old},                                # claimed by a run
    }
    (d / "theses.json").write_text(json.dumps(theses))
    picks = [row(s) for s in theses] + [row("F.NS", pr=70.0), row("N.NS", pr=90.0), row("P.NS"), row("X.NS", out={"l": 1})]
    picks[[p["s"] for p in picks].index("H2.NS")] |= {"dc": "Buy", "vf": "pass"}   # verified Buy: its history first
    (d / "picks.json").write_text(json.dumps({"updated": "2026-11-30T03:40:00+00:00", "picks": picks}))
    (d / "memory.json").write_text(json.dumps({"stocks": []}))
    (d / "stocks" / "S.NS.json").write_text(json.dumps({"events": [{"date": "2026-11-25", "sev": "green", "text": "order"}]}))
    (d / "packs" / "F.NS.json").write_text(json.dumps({"docs_checked": True, "readable_docs": 1}))
    for s in ("P.NS", "Q.NS"):  # a price break is served only with something to read in its pack (issue log b7923a00e1)
        (d / "packs" / f"{s}.json").write_text(json.dumps({"docs_checked": True, "events": [{"url": f"https://x/{s}.pdf"}]}))
    (d / "price_breaks.json").write_text(json.dumps({"date": TODAY, "items": [
        {"symbol": "P.NS", "good": True, "line": "Unexplained: down 35%.", "window": ["2026-06-01", TODAY]},
        {"symbol": "Q.NS", "good": False, "line": "Unexplained: down 40%.", "window": ["2026-05-01", TODAY]}]}))
    (d / "claims" / "review-2026-11-30T14-05-05-30.json").write_text(
        json.dumps({"items": {"C.NS": {"run": "review", "at": "2026-11-30T14:20+05:30"}}}))
    return d


def mins(monkeypatch, review, catalyst):
    monkeypatch.setattr(config, "REFILL_MIN_REVIEW", review)
    monkeypatch.setattr(config, "REFILL_MIN_CATALYST", catalyst)


def test_refill_order_and_skips(repo, monkeypatch):
    mins(monkeypatch, 1000, 1000)
    q0 = (repo / "queue.json").read_text()
    rep = RF.run(NOW)
    b = json.loads((repo / "backlog.json").read_text())["items"]
    # the daily run's group order; one item per stock, in its first group (S is stale, not promise history)
    assert [(x["symbol"], x["pos"]) for x in b] == [
        ("K.NS", "overdue"), ("S.NS", "stale"), ("G.NS", "grade"), ("P.NS", "price_break"), ("Q.NS", "price_break_other"),
        ("F.NS", "first_study")]
    assert rep["added"] == {"overdue": 1, "stale": 1, "grade": 1, "price_break": 2, "first_study": 1}
    # skipped as the feed skips them: W worked since the daily run, C claimed, N no checked documents; A, B already queued
    # H1, H2: promise histories list no past call (the runs cannot search the archives; 1 Dec 2026)
    assert rep["not_added"] == {"taken by a run in the last 90 minutes": 1, NX.WAIT_FIRST: 1, "worked today or since the daily run": 1,
                                NX.HIST_NO_DOCS: 2}
    assert (repo / "queue.json").read_text() == q0                 # today's queue order is never touched
    assert rep["before"] == {"review": 2, "catalyst": 1} and rep["after"] == {"review": 8, "catalyst": 7}
    assert QW.waiting(json.loads(q0), {"date": TODAY, "items": b}, json.loads((repo / "theses.json").read_text()), NOW)["queued"] == rep["after"]
    assert rep["below"] == ["review", "catalyst"] and "nothing more" in rep["note"]
    p = next(x for x in b if x["symbol"] == "P.NS")
    assert p["task"] == "enrich" and p["first_study"] and p["reason"].startswith("price broken with no visible cause (a good stock")
    assert all(x["refill"] == "2026-11-30T15:00+05:30" and "Added by the queue refill" in x["why_pos"] for x in b)
    assert {f.stem for f in (repo / "packs").iterdir()} == {"F.NS", "K.NS", "S.NS", "G.NS", "P.NS", "Q.NS"}  # light packs; none for history
    assert json.loads((repo / "packs" / "K.NS.json").read_text())["light"]


def test_refill_stops_at_the_thresholds(repo, monkeypatch):
    mins(monkeypatch, 4, 3)
    rep = RF.run(NOW)
    assert rep["added"] == {"overdue": 1, "stale": 1} and rep["after"] == {"review": 4, "catalyst": 3} and rep["below"] == []
    assert [x["symbol"] for x in json.loads((repo / "backlog.json").read_text())["items"]] == ["K.NS", "S.NS"]


def test_refill_does_nothing_at_or_above_the_thresholds(repo, monkeypatch):
    mins(monkeypatch, 2, 1)
    b0 = (repo / "backlog.json").read_text()
    rep = RF.run(NOW)
    assert rep == {"before": {"review": 2, "catalyst": 1}, "after": {"review": 2, "catalyst": 1}, "added": {}, "below": [],
                   "note": "every task at or above its threshold"}
    assert (repo / "backlog.json").read_text() == b0


def test_refill_needs_a_current_queue(repo, monkeypatch):
    mins(monkeypatch, 150, 150)
    rep = RF.run(NOW + timedelta(days=5))
    assert rep["added"] == {} and "older than 4 days" in rep["note"]


def test_price_falls_need_the_build_behind_the_queue(repo, monkeypatch):
    mins(monkeypatch, 1000, 1000)
    (repo / "price_breaks.json").write_text(json.dumps({"date": "2026-11-29", "items": []}))
    assert "price_break" not in RF.run(NOW)["added"]


# ---------------------------------------------------------------- 3. requeue --refill and the status the Worker reads
def test_requeue_refill_writes_the_status(repo, monkeypatch):
    from narrativ import requeue
    mins(monkeypatch, 1000, 1000)
    calls = []

    def probe(built, now, universe, get=None):
        calls.append(built)
        return {"since": built, "new": 3, "newest": "2026-11-30T14:10+05:30"}
    monkeypatch.setattr(RF, "new_filings", probe)
    r = requeue.main(refill=True, now=NOW)
    st = json.loads((repo / "queue_status.json").read_text())
    assert r["changed"] and "history" not in r["refill"]["added"]
    assert st["refill_min"] == {"review": 1000, "catalyst": 1000} and st["built"] == "2026-11-30T09:10+05:30"
    assert st["queued"] == st["refill"]["after"] and st["refill"]["below"] == ["review", "catalyst"]
    assert st["filings"] == {"since": "2026-11-30T09:10+05:30", "new": 3, "newest": "2026-11-30T14:10+05:30"}
    requeue.main(refill=True, now=NOW)   # still below: the build's positive count is kept, NSE is not asked again
    assert calls == ["2026-11-30T09:10+05:30"]
    mins(monkeypatch, 1, 1)
    requeue.main(refill=True, now=NOW)   # filled: no filings probe, no `filings` in the status
    assert calls == ["2026-11-30T09:10+05:30"] and "filings" not in json.loads((repo / "queue_status.json").read_text())


def test_requeue_without_refill_leaves_the_backlog(repo, monkeypatch):
    from narrativ import requeue
    mins(monkeypatch, 1000, 1000)
    b0 = (repo / "backlog.json").read_text()
    requeue.main(now=NOW)
    assert (repo / "backlog.json").read_text() == b0 and "refill" not in json.loads((repo / "queue_status.json").read_text())


def test_new_filings_counts_tracked_documents_after_the_build():
    rows = [{"symbol": "A", "an_dt": "30-Nov-2026 10:15:00", "desc": "Analysts/Institutional Investor Meet/Con. Call Updates", "attchmntText": "Transcript"},
            {"symbol": "A", "an_dt": "30-Nov-2026 08:00:00", "desc": "Outcome of Board Meeting", "attchmntText": "Results"},   # before the build
            {"symbol": "B", "an_dt": "30-Nov-2026 11:00:00", "desc": "Trading Window", "attchmntText": "Closure of trading window"},  # skipped kind
            {"symbol": "Z", "an_dt": "30-Nov-2026 12:00:00", "desc": "Outcome of Board Meeting", "attchmntText": "Results"},   # not tracked
            {"symbol": "B", "sort_date": "2026-11-30 13:05:00", "desc": "Outcome of Board Meeting", "attchmntText": "Order"}]
    seen = []

    def get(url, params):
        seen.append(params)
        return rows
    f = RF.new_filings("2026-11-30T09:10+05:30", NOW, {"A.NS", "B.NS"}, get)
    assert f == {"since": "2026-11-30T09:10+05:30", "new": 2, "newest": "2026-11-30T13:05+05:30"}
    assert seen == [{"index": "equities", "from_date": "30-11-2026", "to_date": "30-11-2026"}]
    assert RF.new_filings("2026-11-30T09:10+05:30", NOW, {"A.NS"}, lambda u, p: None) is None   # NSE did not answer
    assert RF.new_filings(None, NOW, {"A.NS"}, get) is None
