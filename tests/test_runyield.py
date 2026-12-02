"""narrativ/runyield.py: what each research run slot got done, and the alarm for a scheduled slot that keeps finding nothing."""
import json
from datetime import date

from narrativ import runyield as RY


def _runs(tmp_path, rows):
    p = tmp_path / "runs.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    return p


def test_runs_are_grouped_by_ist_start_hour_and_week(tmp_path):
    rows = [{"task": "review", "start": "2026-12-01T17:36+00:00", "done": ["A:pass", "B:pass"]},  # 23:06 IST
            {"task": "review", "start": "2026-12-02T23:05+05:30", "done": ["C:pass"]},
            {"task": "catalyst", "start": "2026-12-02T16:06+05:30", "done": []},
            {"task": "review", "start": "2026-11-24T23:05+05:30", "done": ["D:pass"]}]  # the week before
    usage = tmp_path / "usage"
    usage.mkdir()
    (usage / "review-2026-12-01T17-36-00-00.jsonl").write_text(
        "\n".join(json.dumps({"phase": p, "seven_day": {"used": u}}) for p, u in (("start", 0.24), ("item", 0.245), ("end", 0.25))))
    rep = RY.report(date(2026, 12, 3), _runs(tmp_path, rows), usage)
    assert rep["last7"]["review 23h"] == {"runs": 2, "items": 3, "idle": 0, "median": 1.5, "usage_pct": 1.0, "usage_per_item_pct": 0.5}
    assert rep["last7"]["catalyst 16h"]["idle"] == 1
    assert rep["prev7"] == {"review 23h": {"runs": 1, "items": 1, "idle": 0, "median": 1, "usage_pct": None, "usage_per_item_pct": None}}
    assert rep["alarms"] == []


def test_a_scheduled_slot_that_keeps_finding_nothing_is_an_alarm(tmp_path):
    rows = [{"task": "review", "start": f"2026-12-0{d}T09:05+05:30", "done": []} for d in range(1, 6)]
    rows += [{"task": "review", "start": f"2026-12-0{d}T14:05+05:30", "done": []} for d in range(1, 6)]  # not a slot any more
    rep = RY.report(date(2026, 12, 6), _runs(tmp_path, rows), tmp_path)
    assert rep["alarms"] == ["review 09:05 IST did nothing in 5 of its 5 runs in the last 7 days"]
    assert any("review 14h: 5 runs, 0 items" in x for x in RY.lines(rep))
