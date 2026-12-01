"""Queue-only rebuild (owner, 30 Nov 2026: "yes we can do 1 2 3"): the daily run's queue rules on its stored state, no
download, no app file (narrativ/queuebuild.py, python run.py --queue-only).

Recorded fixture: tests/golden/queuebuild/inputs_2026-11-30.json.gz, the queue inputs of the daily build of 30 Nov 2026 for
348 stocks (the published picks, dossiers, research, memory and verifier report of that build; long texts cut), plus what
the published files do not hold: a request, two latest-call waits, two subject-line flags, price breaks and past calls."""
import gzip
import hashlib
import json
from datetime import date, datetime
from pathlib import Path

import pytest

from narrativ import queuebuild as QB
from narrativ import queuewatch as QW

FIX = Path(__file__).parent / "golden" / "queuebuild" / "inputs_2026-11-30.json.gz"
NOW = datetime(2026, 12, 1, 9, 30, tzinfo=QB.IST)


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    """The fixture's research, verified research (research.json as the daily run writes it) and memory on disk."""
    monkeypatch.chdir(tmp_path)
    a = json.loads(gzip.decompress(FIX.read_bytes()))
    d = tmp_path / "docs" / "data"
    (d / "stocks").mkdir(parents=True)
    (d / "theses.json").write_text(json.dumps(a["raw_theses"]))
    (d / "research.json").write_text(json.dumps({s: {k: v for k, v in th.items() if k != "scan_raw"} for s, th in a["theses"].items()}))
    for s, r in a["mem"].items():
        (d / "stocks" / f"{s}.json").write_text(json.dumps(r))
    return a


def daily(a: dict) -> tuple[dict, dict]:
    """What run.py does in its "Claude queue" stage: the state from the build's inputs, saved, and the queue from it."""
    st = QB.snapshot(date.fromisoformat(a["today"]), a["syms"], a["ev"], a["dec"], a["rank_of"], a["infunnel"], a["top"],
                     a["aflags"], a["wait"], a["requested"], a["ex"], a["fwd"], a["annc"], a["shocks"], a["vreport"], a["pb"],
                     a["hist_rows"], a["theses"], a["raw_theses"])
    QB.save(st)
    return st, QB.build(st, a["theses"], a["raw_theses"], a["mem"], date.fromisoformat(a["today"]))


def files(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha1(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def test_queue_only_equals_the_daily_queue_and_writes_no_app_file(recorded, tmp_path):
    a = recorded
    _, res = daily(a)
    before = files(tmp_path)
    rep = QB.main(NOW)
    assert rep["ok"] and rep["data_date"] == "2026-11-30"
    q = json.loads(Path("docs/data/queue.json").read_text())
    b = json.loads(Path("docs/data/backlog.json").read_text())
    assert q["date"] == b["date"] == "2026-11-30"
    assert q["items"] == res["queue"]                              # same groups, same order, same skips
    assert b["items"] == res["backlog"] + res["history"]
    assert {x["data_date"] for x in q["items"] + b["items"]} == {"2026-11-30"}
    after = files(tmp_path)
    changed = {p for p in after if before.get(p) != after[p]}
    assert changed <= {"docs/data/queue.json", "docs/data/backlog.json", "docs/data/queue_status.json", "data/packs_trigger.json"}
    assert {"docs/data/queue.json", "docs/data/backlog.json", "docs/data/queue_status.json"} <= changed
    st = json.loads(Path("docs/data/queue_status.json").read_text())
    assert st["data_date"] == "2026-11-30" and st["queue_only"]["queue"] == len(res["queue"])
    tr = json.loads(Path("data/packs_trigger.json").read_text())
    assert tr["by"] == "queue-only" and tr["wanted"] > 0           # no pack from the packs job yet: the job is wanted


def test_recorded_build_covers_the_groups(recorded):
    _, res = daily(recorded)
    groups = {x.get("pos") for x in res["queue"] + res["backlog"] + res["history"]}
    assert {"requested", "complete", "flag", "price_break", "price_break_other", "first_study", "history"} <= groups
    # the fixture's one "candidate" item was GALAPREC.NS, whose review passed on 28 Nov (held by a data correction):
    # issue log 53b6a09065, no review is queued for it
    assert "GALAPREC.NS" not in {x["symbol"] for x in res["queue"] + res["backlog"]}
    assert len(res["waits"]) == 2 and set(res["waits"]) <= set(res["notes"])  # the decision says why they wait
    hist = [x for x in res["history"] if x.get("history_docs")]
    assert hist and all(d["url"].endswith(("t1.pdf", "t0.pdf")) for x in hist for d in x["history_docs"])  # transcripts only


def test_research_done_since_the_build_drops_its_item(recorded):
    """Queue-only reads the research now on disk: a stock reviewed since the daily build is not queued for review again."""
    a = recorded
    _, res = daily(a)
    s = next(x["symbol"] for x in res["queue"] if x.get("pos") == "requested")
    raw = json.loads(Path("docs/data/theses.json").read_text())
    raw.setdefault(s, {})["audit"] = {"date": "2026-11-30", "verdict": "pass"}
    Path("docs/data/theses.json").write_text(json.dumps(raw))
    QB.main(NOW)
    q = json.loads(Path("docs/data/queue.json").read_text())
    assert s not in {x["symbol"] for x in q["items"] if x.get("pos") == "requested"}


def test_refill_rebuilds_the_queue_when_the_light_refill_falls_short(recorded, monkeypatch):
    """republish.yml's `requeue --refill`: below the thresholds after the light refill, the queue-only rebuild runs once per
    daily build and research state, before the Worker's extra daily run (queue_status.json `queue_only`)."""
    from narrativ import config
    from narrativ import refill as RF
    from narrativ import requeue
    a = recorded
    _, res = daily(a)
    d = Path("docs/data")
    (d / "queue.json").write_text(json.dumps({"date": a["today"], "items": res["queue"][:5]}))   # mostly worked off
    (d / "backlog.json").write_text(json.dumps({"date": a["today"], "items": []}))
    picks = [{"s": s, "n": s, "pr": a["ev"][s]["pr"], "vd": a["ev"][s]["vd"], "dc": a["dec"][s].get("d"), "rk": a["rank_of"][s]}
             for s in a["syms"]]
    (d / "picks.json").write_text(json.dumps({"date": a["today"], "updated": "2026-11-30T12:00:00+00:00", "picks": picks}))
    monkeypatch.setattr(config, "REFILL_MIN_REVIEW", 10 ** 6)
    monkeypatch.setattr(config, "REFILL_MIN_CATALYST", 10 ** 6)
    monkeypatch.setattr(RF, "new_filings", lambda *x, **k: None)
    r = requeue.main(refill=True, now=NOW)
    st = json.loads((d / "queue_status.json").read_text())
    assert st["queue_only"]["rebuilt"] is True and st["queue_only"]["data_date"] == "2026-11-30"
    b = json.loads((d / "backlog.json").read_text())["items"]
    assert len(b) >= len(res["backlog"] + res["history"])            # the rebuilt backlog, then the light refill on top
    assert r["changed"] and r["packs_wanted"] > 0 and json.loads(Path("data/packs_trigger.json").read_text())["by"] == "requeue"
    requeue.main(refill=True, now=NOW)                                # same build, same research: no second rebuild
    st = json.loads((d / "queue_status.json").read_text())
    assert st["queue_only"]["rebuilt"] is False and "already rebuilt" in st["queue_only"]["note"]


def test_state_round_trip_and_version(tmp_path):
    st = {"v": QB.STATE_VERSION, "date": "2026-11-30", "syms": ["A.NS"]}
    QB.save(st, tmp_path / "s.json.gz")
    assert QB.load(tmp_path / "s.json.gz") == st
    QB.save({**st, "v": 0}, tmp_path / "old.json.gz")
    assert QB.load(tmp_path / "old.json.gz") is None and QB.load(tmp_path / "none.json.gz") is None


def test_verified_view_takes_claudes_scan_once_research_changed():
    raw = {"A.NS": {"updated": "2026-11-29", "scan": {"guidance": ["raw"]}}, "B.NS": {"updated": "2026-11-29"}}
    st = {"scan_raw": {"A.NS": {"guidance": ["verified"]}}, "th_hash": {s: QB.thesis_hash(th) for s, th in raw.items()}}
    research = {"A.NS": {"updated": "2026-11-29"}, "B.NS": {"updated": "2026-11-29"}}
    assert QB.verified_view(raw, research, st)["A.NS"]["scan_raw"] == {"guidance": ["verified"]}
    raw["A.NS"]["updated"] = "2026-12-01"  # research changed since the build: Claude's own scan until the next daily run
    assert QB.verified_view(raw, research, st)["A.NS"]["scan_raw"] == {"guidance": ["raw"]}
    assert "scan_raw" not in QB.verified_view(raw, research, st)["B.NS"]


def test_no_state_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert QB.main(NOW) == {"ok": False, "why": "no stored state"}
    assert not any(tmp_path.rglob("*"))


def test_run_py_builds_the_queue_from_the_state_and_no_packs():
    src = (Path(__file__).resolve().parents[1] / "run.py").read_text()
    assert "QB.build(qst" in src and "QB.save(qst)" in src and "--queue-only" in src
    assert "packs.build(" not in src  # the research packs job builds them (narrativ/packs.py run_job, packs.yml)


def test_status_shows_the_data_date(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs" / "data").mkdir(parents=True)
    st = QW.build(NOW, {"date": "2026-11-30", "items": []}, {})
    assert st["data_date"] == "2026-11-30"
