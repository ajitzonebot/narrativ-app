"""Research packs job (owner, 30 Nov 2026: "yes we can do 1 2 3"): python3 -m narrativ.packs build (packs.yml) builds the
packs of the items the runs can be served, from the saved results of the last daily build, and only when their inputs
changed (fingerprint) or the pack is a week old."""
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from narrativ import announcements as ANN
from narrativ import filings
from narrativ import packs as PK

IST = PK.IST
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=IST)
TODAY = "2026-11-30"
TEXT = "Moderator: Good evening. " + "Management expects revenue growth of 20% during FY27 because the new plant reaches full capacity. " * 40


def row(d, url, rule="Transcript"):
    return [d, "Analysts/Institutional Investor Meet/Con. Call Updates", f"{rule} of the call", url, "", rule]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A queue of 2 items, a backlog of 4 (one promise history), dossiers, and an announcement store with one transcript each."""
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "docs" / "data"
    for sub in ("fin", "packs", "stocks"):
        (d / sub).mkdir(parents=True)
    q = [{"symbol": "R.NS", "task": "review", "pos": "candidate", "reason": "rules say Buy: full review (priority 61.2)"},
         {"symbol": "K.NS", "task": "recheck", "pos": "overdue", "reason": "overdue: promise 12 days late"}]
    b = [{"symbol": "E.NS", "task": "enrich", "pos": "no_driver", "reason": "no forward driver yet (priority 61.2)"},
         {"symbol": "F.NS", "task": "enrich", "pos": "first_study", "reason": "first study"},
         {"symbol": "H.NS", "task": "promise_history", "pos": "history", "reason": "promise history"},
         {"symbol": "W.NS", "task": "recheck", "pos": "stale", "reason": "thesis older than 90 days"}]
    (d / "queue.json").write_text(json.dumps({"date": TODAY, "items": q}))
    (d / "backlog.json").write_text(json.dumps({"date": TODAY, "items": b}))
    th = {"R.NS": {"updated": "2026-11-20"}, "K.NS": {"updated": "2026-11-01"}, "E.NS": {"updated": "2026-09-01"},
          "H.NS": {"updated": "2026-10-01"}, "W.NS": {"updated": TODAY}}   # W worked since the daily run
    (d / "theses.json").write_text(json.dumps(th))
    (d / "research.json").write_text(json.dumps(th))
    for s in ("R.NS", "K.NS", "E.NS", "F.NS"):
        (d / "fin" / f"{s}.json").write_text(json.dumps({
            "metrics": {"last_quarter": "2026-09-30", "filed": "2026-11-10"}, "decision": {"d": "Hold"},
            "levels": {"surv": {"name": "Rock solid", "items": []}}, "stock": {"lender": "", "website": None}}))
    store = {"rows": {s: [row("2026-11-12", f"https://nsearchives.nseindia.com/corporate/{s[:1]}_T1.pdf")] for s in ("R.NS", "K.NS", "E.NS", "F.NS")}}
    monkeypatch.setattr(ANN, "_load", lambda: store)
    reads = []

    def doc_text(url, ns, kind=None):
        reads.append(url)
        return TEXT, 4, url
    monkeypatch.setattr(PK, "doc_text", doc_text)
    monkeypatch.setattr(PK, "_text", lambda url, ns: (TEXT, 4))
    monkeypatch.setattr(filings, "NSESession", lambda *a, **k: object())
    return {"dir": d, "store": store, "reads": reads}


def packs(d: Path) -> dict:
    return {f.stem: json.loads(f.read_text()) for f in (d / "packs").glob("*.json")}


def test_select_serves_reviews_then_the_first_n_in_serve_order(repo):
    q = json.loads((repo["dir"] / "queue.json").read_text())
    b = json.loads((repo["dir"] / "backlog.json").read_text())
    th = json.loads((repo["dir"] / "theses.json").read_text())
    # promise history (no pack) and W (worked since the daily run) left out; the review first; F (first study) before E (hunt)
    assert [x["symbol"] for x in PK.select(q, b, th, "2026-12-01", n=10)] == ["R.NS", "K.NS", "F.NS", "E.NS"]
    assert [x["symbol"] for x in PK.select(q, b, th, "2026-12-01", n=1)] == ["R.NS", "K.NS"]   # every review, then 1 more
    dup = {"date": TODAY, "items": [{"symbol": "R.NS", "task": "recheck", "pos": "news", "reason": "x"}]}
    assert [x["symbol"] for x in PK.select(q, dup, th, "2026-12-01", n=10)].count("R.NS") == 1  # one pack per stock


def test_second_run_skips_unchanged_packs(repo):
    d = repo["dir"]
    (d / "packs" / "GONE.NS.json").write_text("{}")             # a stock no longer queued: deleted
    r1 = PK.run_job(NOW)
    assert (r1["selected"], r1["built"], r1["skipped"], r1["removed"]) == (4, 4, 0, 1)
    pk = packs(d)
    assert set(pk) == {"R.NS", "K.NS", "E.NS", "F.NS"}
    for p in pk.values():
        assert p["built"] == "2026-12-01T09:00+05:30" and p["data_date"] == TODAY and len(p["fingerprint"]) == 16
        assert p["docs_checked"] and p["readable_docs"] == 1
    n = len(repo["reads"])
    r2 = PK.run_job(NOW + timedelta(hours=3))
    assert (r2["built"], r2["skipped"]) == (0, 4) and len(repo["reads"]) == n   # nothing read again
    assert packs(d) == pk


def test_changed_inputs_rebuild_only_their_pack(repo):
    d = repo["dir"]
    PK.run_job(NOW)
    repo["store"]["rows"]["K.NS"].append(row("2026-11-28", "https://nsearchives.nseindia.com/corporate/K_T2.pdf"))  # new transcript
    fin = json.loads((d / "fin" / "E.NS.json").read_text())
    fin["decision"] = {"d": "Hold", "candidate": "Buy"}                                                         # new decision
    (d / "fin" / "E.NS.json").write_text(json.dumps(fin))
    q = json.loads((d / "queue.json").read_text())
    q["items"][0]["reason"] = "rules say Buy: full review (priority 70.1)"   # numbers in a reason do not count
    (d / "queue.json").write_text(json.dumps(q))
    r = PK.run_job(NOW + timedelta(hours=1))
    assert (r["built"], r["skipped"]) == (2, 2)
    assert packs(d)["K.NS"]["built"] == "2026-12-01T10:00+05:30" and packs(d)["R.NS"]["built"] == "2026-12-01T09:00+05:30"


def test_docling_text_rebuilds_the_pack(repo):
    PK.run_job(NOW)
    Path("data/docling").mkdir(parents=True)
    Path("data/docling/index.json").write_text(json.dumps({"https://nsearchives.nseindia.com/corporate/R_T1.pdf":
                                                           {"s": "R.NS", "ok": True, "at": "2026-12-01", "chars": 50000}}))
    assert PK.run_job(NOW + timedelta(hours=1))["built"] == 1


def test_weekly_rebuild_and_force(repo):
    PK.run_job(NOW)
    assert PK.run_job(NOW + timedelta(days=6))["built"] == 0
    assert PK.run_job(NOW + timedelta(days=7))["built"] == 4          # a week old: built again whatever the fingerprint
    assert PK.run_job(NOW + timedelta(days=7, hours=1), force=True)["built"] == 4


def test_light_and_old_packs_are_rebuilt_and_wanted(repo):
    d = repo["dir"]
    q, b = json.loads((d / "queue.json").read_text()), json.loads((d / "backlog.json").read_text())
    th = json.loads((d / "theses.json").read_text())
    (d / "packs" / "K.NS.json").write_text(json.dumps({"symbol": "K.NS", "light": True}))      # refill / re-sort / daily run
    (d / "packs" / "R.NS.json").write_text(json.dumps({"symbol": "R.NS", "docs_checked": True}))  # the daily run's, before the job
    assert PK.wanted(q, b, th, "2026-12-01") == ["R.NS", "K.NS", "F.NS", "E.NS"]
    PK.run_job(NOW)
    assert PK.wanted(q, b, th, "2026-12-01") == []
    assert not packs(d)["K.NS"].get("light")


def test_time_budget_leaves_old_packs(repo):
    d = repo["dir"]
    (d / "packs" / "K.NS.json").write_text(json.dumps({"symbol": "K.NS", "light": True}))
    r = PK.run_job(NOW, minutes=0)
    assert (r["built"], r["not_reached"]) == (0, 4)
    assert packs(d) == {"K.NS": {"symbol": "K.NS", "light": True}}     # not reached: the old pack stays, built next run


def test_a_failing_item_gets_a_light_pack_and_the_job_goes_on(repo, monkeypatch):
    d = repo["dir"]

    def boom(url, ns, kind=None):
        if "/R_" in url:
            raise RuntimeError("bad pdf")
        return TEXT, 4, url
    monkeypatch.setattr(PK, "doc_text", boom)
    r = PK.run_job(NOW)
    assert (r["built"], r["failed"]) == (3, 1)
    p = packs(d)["R.NS"]
    assert p["light"] and "bad pdf" in p["error"] and p["built"] and "fingerprint" not in p   # tried again next run
    monkeypatch.setattr(PK, "doc_text", lambda url, ns, kind=None: (TEXT, 4, url))
    assert PK.run_job(NOW + timedelta(hours=1))["built"] == 1
