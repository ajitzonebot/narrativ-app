"""docs/data/queue_status.json for the Worker's research queue watch (narrativ/queuewatch.py, owner 30 Nov 2026)."""
import json
from datetime import datetime, timedelta

import pytest

from narrativ import next as NX
from narrativ import queuewatch as QW

NOW = datetime(2026, 11, 30, 10, 0, tzinfo=QW.IST)


def it(s, task, pos, **k):
    return {"symbol": s, "task": task, "pos": pos, **k}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "docs" / "data"
    (d / "claims").mkdir(parents=True)
    (d / "packs").mkdir()
    q = {"date": "2026-11-30", "items": [it("A.NS", "review", "candidate"), it("B.NS", "recheck", "bad_news"),
                                         it("C.NS", "enrich", "gaps"), it("D.NS", "recheck", "news")]}
    (d / "queue.json").write_text(json.dumps(q))
    (d / "backlog.json").write_text(json.dumps({"date": "2026-11-30", "items": [it("F.NS", "enrich", "first_study")]}))
    (d / "packs" / "F.NS.json").write_text(json.dumps({"docs_checked": True, "readable_docs": 1}))
    (d / "theses.json").write_text(json.dumps({"D.NS": {"updated": "2026-11-30"}, "A.NS": {}, "B.NS": {}, "C.NS": {}}))
    runs = [{"task": "review", "start": "2026-11-29T23:05+05:30", "end": "2026-11-30T00:06+05:30", "done": ["X.NS:pass"], "stopped": "limit"},
            {"task": "catalyst", "start": "2026-11-30T07:06+05:30", "end": "2026-11-30T07:08+05:30", "done": [], "stopped": "no work"},
            {"task": "review", "start": "2026-11-30T04:06+05:30", "end": "2026-11-30T05:10+05:30", "done": ["Y.NS:pass", "Z.NS:fail"],
             "stopped": "limit"}]
    (d / "research_runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs))
    # a review run in progress: it claimed C.NS at 09:08 and has not logged its line yet
    (d / "claims" / "review-2026-11-30T09-06-05-30.json").write_text(
        json.dumps({"items": {"C.NS": {"run": "review", "at": "2026-11-30T09:08+05:30"}}}))
    return d


def test_waiting_is_what_the_live_feed_peek_counts(repo, monkeypatch):
    st = QW.build(NOW)
    assert st["waiting"] == {"review": 3, "catalyst": 2}   # D worked today, C claimed; catalyst runs leave out the review A
    assert st["by_group"] == {"bad_news": 1, "candidate": 1, "first_study": 1}
    assert st["skipped"] == {"worked today or since the daily run": 1, "taken by a run in the last 90 minutes": 1}

    class Clock(datetime):  # the feed's own --peek at the same moment gives the same counts, and claims nothing
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)
    monkeypatch.setattr(NX, "datetime", Clock)
    claims = sorted(p.name for p in (repo / "claims").iterdir())
    for task in ("review", "catalyst"):
        assert NX.main(["--task", task, "--peek", "5"])["waiting"] == st["waiting"][task]
    assert sorted(p.name for p in (repo / "claims").iterdir()) == claims


def test_last_runs_and_starts_from_the_log_and_the_claims(repo):
    st = QW.build(NOW)
    assert st["last_runs"]["review"] == {"start": "2026-11-30T04:06+05:30", "end": "2026-11-30T05:10+05:30", "done": 2, "stopped": "limit"}
    assert st["last_runs"]["catalyst"]["stopped"] == "no work"
    assert st["starts"]["review"] == ["2026-11-29T23:05+05:30", "2026-11-30T04:06+05:30", "2026-11-30T09:08+05:30"]
    assert st["starts"]["catalyst"] == ["2026-11-30T07:06+05:30"]
    assert st["at"] == "2026-11-30T10:00+05:30" and st["history"] == [{"at": st["at"], "review": 3, "catalyst": 2}]


def test_rewritten_only_on_change_or_when_old(repo):
    f = repo / "queue_status.json"
    assert QW.write(NOW) and json.loads(f.read_text())["at"] == "2026-11-30T10:00+05:30"
    assert not QW.write(NOW + timedelta(minutes=30))                     # unchanged and young: no write, no commit
    assert QW.write(NOW + timedelta(minutes=QW.REFRESH_MIN))             # old enough: refreshed for the stale check
    st = json.loads(f.read_text())
    assert [h["at"] for h in st["history"]] == ["2026-11-30T10:00+05:30", "2026-11-30T10:50+05:30"]
    (repo / "theses.json").write_text(json.dumps({"A.NS": {"updated": "2026-11-30"}, "D.NS": {"updated": "2026-11-30"}}))   # A done: the count changes
    assert QW.write(NOW + timedelta(minutes=55))
    assert json.loads(f.read_text())["waiting"]["review"] == 2
    later = NOW + timedelta(hours=QW.KEEP_HOURS + 1)                     # history keeps KEEP_HOURS
    QW.write(later)
    assert [h["at"] for h in json.loads(f.read_text())["history"]] == [later.isoformat(timespec="minutes")]


def test_d1_rows_one_per_write(repo):
    QW.write(NOW)
    QW.write(NOW + timedelta(minutes=QW.REFRESH_MIN))
    rows = QW.d1_rows()
    assert [r[:3] for r in rows] == [["2026-11-30T10:00+05:30", 3, 2], ["2026-11-30T10:50+05:30", 4, 3]]  # C's claim expired
    assert rows[0][3] is None and rows[1][3] == {"bad_news": 1, "candidate": 1, "first_study": 1, "gaps": 1}
    assert len(rows[0]) == len(QW.D1_COLS)


def test_requeue_writes_it_and_commits_only_when_needed(repo):
    from narrativ import requeue
    (repo / "picks.json").write_text(json.dumps({"picks": []}))
    assert requeue.main()["changed"] and (repo / "queue_status.json").exists()
    assert not requeue.main()["changed"]   # nothing new 1 second later: no commit every 30 minutes


def test_schema_has_the_table():
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[1] / "db" / "schema.sql").read_text()
    assert "CREATE TABLE IF NOT EXISTS queue_status" in sql
    for c in QW.D1_COLS:
        assert f"  {c} " in sql.split("CREATE TABLE IF NOT EXISTS queue_status", 1)[1].split(");", 1)[0]
