"""Usage-driven research runs (narrativ/usage.py; owner, 1 Dec 2026: "keep 5% remaining always")."""
from datetime import datetime, timezone
from pathlib import Path

from narrativ import usage as U

FIX = Path(__file__).parent / "fixtures" / "usage_stream.jsonl"
IST = U.IST
NOW = datetime(2026, 12, 1, 14, 10, tzinfo=IST)
WEEK_RESET = int(datetime(2026, 12, 2, 14, 30, tzinfo=IST).timestamp())
FIVE_RESET = int(datetime(2026, 12, 1, 17, 10, tzinfo=IST).timestamp())


def reading(five: float, week: float, five_reset: int = FIVE_RESET, week_reset: int = WEEK_RESET) -> dict:
    return {"five_hour": {"used": five, "resets": five_reset}, "seven_day": {"used": week, "resets": week_reset}, "overage": False}


def test_parses_the_rate_limit_event_of_claude_code():
    r = U.parse(FIX.read_text())
    assert r == {"five_hour": {"used": 0.05, "resets": 1796125200}, "seven_day": {"used": 0.09, "resets": 1796202000}, "overage": False}
    assert U.parse('{"type": "result"}\nnot json') is None


def test_runs_left_counts_this_run_and_every_scheduled_run_before_the_weekly_reset():
    reset = datetime.fromtimestamp(WEEK_RESET, timezone.utc)
    # after 14:10 on 1 Dec: 20:05 21:05 23:05, then 01:05 04:05 07:05 09:05 12:05 on 2 Dec (14:30 reset): 8, plus this run
    assert U.runs_left(NOW, reset) == 9


def test_owner_example_weekly_80_percent_used_binds_before_the_5_hour_window():
    b = U.budget(reading(0.25, 0.80), NOW, [])
    assert b["runs_left"] == 9
    assert abs(b["weekly_share"] - round(0.15 / 9, 5)) < 1e-9  # (1 - 0.80 - 0.05) over 9 runs
    assert abs(b["five_hour_room"] - 0.70) < 1e-9  # 1 - 0.25 - 0.05
    assert b["others_reserve"] == 0


def test_first_run_of_the_week_gets_its_share_of_everything_above_the_reserve():
    b = U.budget(reading(0.0, 0.0), NOW, [])
    assert abs(b["weekly_share"] - round(0.95 / 9, 5)) < 1e-9


def _log(tmp, rows):
    p = tmp / "usage_log.jsonl"
    for r in rows:
        U.append(r, p)
    return p


def _r(run, phase, at, five, week, kind=None):
    return {"at": at.isoformat(), "task": "review", "run": run, "phase": phase, "kind": kind, **reading(five, week)}


def test_item_costs_are_learned_per_group_from_consecutive_readings():
    t = NOW
    rows = [_r("a", "start", t, 0.10, 0.20)]
    five, week = 0.10, 0.20
    for _ in range(3):
        rows.append(_r("a", "item", t, five, week, "first_study"))
        five, week = five + 0.04, week + 0.005
    rows.append(_r("a", "end", t, five, week))
    c = U.costs(rows)
    assert abs(c["first_study"]["five_hour"] - 0.04) < 1e-9 and abs(c["first_study"]["seven_day"] - 0.005) < 1e-9
    assert U.cost_of("first_study", c)["five_hour"] == c["first_study"]["five_hour"]
    assert U.cost_of("price_break", c) == U.DEFAULT_COST  # fewer than MIN_SAMPLES: the default


def test_a_window_that_resets_counts_from_zero():
    a = reading(0.90, 0.5)
    b = reading(0.03, 0.5, five_reset=FIVE_RESET + 18000)
    assert U._rise(a, b, "five_hour") == 0.03


def test_other_jobs_are_measured_between_research_runs_and_reserved_until_the_weekly_reset():
    h = 3600
    t0 = NOW.timestamp()
    rows = []
    week = 0.20
    for i in range(4):  # runs 1 hour long, 2 hours apart; other jobs add 0.01 of the week in each 1-hour gap
        s = datetime.fromtimestamp(t0 + i * 2 * h, IST)
        e = datetime.fromtimestamp(t0 + i * 2 * h + h, IST)
        rows += [_r(f"r{i}", "start", s, 0.1, week), _r(f"r{i}", "end", e, 0.1, week + 0.02)]
        week += 0.03
    rate, gaps = U.other_rate(rows)
    assert gaps == 3 and abs(rate - 0.01) < 1e-9
    b = U.budget(reading(0.1, 0.5), NOW, rows)
    hours = (WEEK_RESET - NOW.timestamp()) / 3600
    assert abs(b["others_reserve"] - round(0.01 * hours, 5)) < 1e-6


def test_go_until_the_runs_weekly_share_is_spent_then_stop(tmp_path):
    p = tmp_path / "usage_log.jsonl"
    seq = iter([reading(0.25, 0.80), reading(0.27, 0.801), reading(0.29, 0.81), reading(0.31, 0.818)])

    def read():
        return next(seq), None
    s = U.check("review", "run1", "start", now=NOW, read=read, path=p)
    assert s["go"] and abs(s["weekly_share"] - round(0.15 / 9, 5)) < 1e-9
    assert U.check("review", "run1", "item", "first_study", "A", now=NOW, read=read, path=p)["go"]  # spent 0.001 + 0.003
    assert U.check("review", "run1", "item", "first_study", "B", now=NOW, read=read, path=p)["go"]  # spent 0.010 + 0.003
    d = U.check("review", "run1", "item", "first_study", "C", now=NOW, read=read, path=p)  # spent 0.018 > share 0.0167
    assert not d["go"] and d["reason"] == "this run's weekly share is spent"
    phases = [r["phase"] for r in U.read_log(p)]
    assert phases == ["start", "item", "item", "stop"]


def test_the_5_percent_reserve_of_the_5_hour_window_is_never_used(tmp_path):
    p = tmp_path / "usage_log.jsonl"
    seq = iter([reading(0.10, 0.10), reading(0.94, 0.11)])

    def read():
        return next(seq), None
    U.check("review", "run2", "start", now=NOW, read=read, path=p)
    d = U.check("review", "run2", "item", "recheck", now=NOW, read=read, path=p)
    assert not d["go"] and d["reason"].startswith("5-hour window")


def test_without_a_usage_reading_every_answer_is_go_and_the_minute_rule_applies(tmp_path):
    p = tmp_path / "usage_log.jsonl"
    d = U.check("catalyst", "run3", "item", "recheck", now=NOW, read=lambda: (None, "claude not found"), path=p)
    assert d["go"] and d["reason"].startswith(U.NOT_AVAILABLE)
    assert U.read_log(p)[0]["unavailable"] == "claude not found"


def test_wall_clock_cap(tmp_path):
    p = tmp_path / "usage_log.jsonl"
    seq = iter([reading(0.1, 0.1), reading(0.11, 0.1)])

    def read():
        return next(seq), None
    U.check("review", "run4", "start", now=NOW, read=read, path=p)
    later = datetime.fromtimestamp(NOW.timestamp() + 2.5 * 3600, IST)
    d = U.check("review", "run4", "item", "recheck", now=later, read=read, path=p)
    assert not d["go"] and d["reason"].startswith("wall-clock cap")



def test_run_log_line_is_rewritten_in_place_after_every_item(tmp_path):
    from narrativ.runlog import put
    p = tmp_path / "research_runs.jsonl"
    p.write_text('{"task": "catalyst", "start": "old"}\n')
    assert put({"task": "review", "start": "S", "done": ["A"]}, p) == "added"
    assert put({"task": "review", "start": "S", "done": ["A", "B"]}, p) == "replaced"
    lines = p.read_text().splitlines()
    assert lines == ['{"task": "catalyst", "start": "old"}', '{"task": "review", "start": "S", "done": ["A", "B"]}']


def test_one_file_per_run_and_all_runs_read(tmp_path):
    """Overlapping runs write separate files (no rebase conflict); readings are read from every run's file."""
    d = tmp_path / "usage"
    t = datetime(2026, 12, 1, 9, 5, tzinfo=U.IST)
    reading = {"five_hour": {"used": 0.1, "resets": 1}, "seven_day": {"used": 0.2, "resets": 2}, "overage": False}
    U.check("review", "2026-12-01T09:05+05:30", "start", now=t, read=lambda: (reading, None), path=d)
    U.check("catalyst", "2026-12-01T07:05+05:30", "item", kind="first_study", now=t, read=lambda: (reading, None), path=d)
    names = sorted(f.name for f in d.iterdir())
    assert names == ["catalyst-2026-12-01T07-05-05-30.jsonl", "review-2026-12-01T09-05-05-30.jsonl"]
    assert len(U.read_log(d)) == 2


def test_guard_stops_inside_the_reserve_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ok = {"five_hour": {"used": 0.5, "resets": 1}, "seven_day": {"used": 0.94, "resets": 2}, "overage": False}
    full = {"five_hour": {"used": 0.5, "resets": 1}, "seven_day": {"used": 0.95, "resets": 2}, "overage": False}
    assert U.guard("watch", read=lambda: (ok, None))["go"] is True
    r = U.guard("watch", read=lambda: (full, None))
    assert r["go"] is False and "weekly" in r["reason"]
    assert U.guard("tprm", read=lambda: (None, "claude not found"))["go"] is True
    assert list(tmp_path.iterdir()) == []
