"""Forward shadow test of the Top 10 order (narrativ/shadow.py): one record per month end, append-only, report math, fail-soft."""
import json
from datetime import date

import pandas as pd
import pytest

from narrativ import shadow as SH

HOL: set[str] = set()  # weekdays only: 30 Nov 2026 (Mon) and 31 Dec 2026 (Thu) are the month ends


def row(s, rk, q=(60, 2), m=(60, 2), i=None, sec=None, mc=50000, dc="Buy", vf="pass"):
    t, sc = [1] * 7, [50] * 7
    sc[SH.QUAL], t[SH.QUAL] = q
    sc[SH.MOM], t[SH.MOM] = m
    return {"s": s, "rk": rk, "i": i or f"I{s}", "sec": sec or f"S{s}", "mc": mc, "dc": dc, "vf": vf, "t": t, "sc": sc}


PICKS = [row("A", 1, q=(40, 3), m=(40, 3)), row("B", 2, q=(90, 1), m=(90, 1)), row("C", 3, q=(70, 2), m=(80, 1)),
         row("H", 4, dc="Hold"), row("U", 5, vf="caution")]
DAYS = pd.bdate_range("2026-11-02", "2027-01-29")


def series(prices: dict[str, float]):
    return lambda s: pd.Series(prices[s], index=DAYS) if s in prices else None


def readiness(s):
    return (0, 0, -{"A": 90, "B": 80, "C": 70}.get(s, 0), 0)


def setup(s):
    return {"A": 2, "B": 1, "C": 0}.get(s, 1)


def rec(path, day, px=None, nifty=100.0, picks=PICKS):
    px = px or {"A": 100.0, "B": 100.0, "C": 100.0}
    return SH.record(picks, day, readiness, setup, series(px), pd.Series(nifty, index=DAYS), path, HOL)


def test_month_end_key():
    assert SH.month_end_key(date(2026, 11, 30), HOL) == "2026-11"
    assert SH.month_end_key(date(2026, 12, 1), HOL) == "2026-11"
    assert SH.month_end_key(date(2026, 12, 30), HOL) == "2026-11"
    assert SH.month_end_key(date(2026, 12, 31), HOL) == "2026-12"
    assert SH.month_end_key(date(2026, 12, 30), {"2026-12-31"}) == "2026-12"  # 31 Dec a holiday: 30 Dec is the month end


def test_record_once_per_month(tmp_path):
    f = tmp_path / "shadow.jsonl"
    r = rec(f, date(2026, 11, 30))
    assert r and r["month_end"] == "2026-11" and r["late_days"] == 0 and r["note"] is None and r["exit"] is None
    assert r["orders"]["live"] == ["A", "B", "C"]  # readiness order (rk), Hold and unverified rows left out
    assert r["orders"]["qm"] == ["B", "C", "A"]
    assert r["orders"]["setup_first"] == ["C", "B", "A"]  # setup tier 0, 1, 2
    assert [c["p"] for c in r["candidates"]] == [100.0, 100.0, 100.0]
    assert rec(f, date(2026, 11, 30)) is None  # a second run the same day
    assert rec(f, date(2026, 12, 1)) is None  # the Nov month end is recorded
    assert rec(f, date(2026, 12, 15)) is None
    r2 = rec(f, date(2026, 12, 31))
    assert r2 and r2["month_end"] == "2026-12" and r2["exit"]["from"] == "2026-11-30"
    assert rec(f, date(2027, 1, 4)) is None  # still the Dec month end
    assert [x["month_end"] for x in SH.load(f)] == ["2026-11", "2026-12"]


def test_first_record_late_says_so(tmp_path):
    f = tmp_path / "shadow.jsonl"
    r = rec(f, date(2026, 12, 3))
    assert r and r["month_end"] == "2026-11" and r["late_days"] == 3 and "first record" in r["note"]
    assert rec(f, date(2026, 12, 4)) is None


def test_append_only(tmp_path):
    f = tmp_path / "shadow.jsonl"
    rec(f, date(2026, 11, 30))
    first = f.read_bytes()
    rec(f, date(2026, 12, 31))
    after = f.read_bytes()
    assert after.startswith(first) and len(after.splitlines()) == 2
    assert rec(f, date(2026, 12, 31)) is None and f.read_bytes() == after


def test_exit_uses_exact_dates_and_never_fills_prices(tmp_path):
    f = tmp_path / "shadow.jsonl"
    rec(f, date(2026, 11, 30))
    s = pd.Series(100.0, index=DAYS).drop(pd.Timestamp("2026-12-31"))  # C has no bar on the record date
    px = {"A": pd.Series(100.0, index=DAYS), "B": pd.Series(100.0, index=DAYS), "C": s}
    r = SH.record(PICKS, date(2026, 12, 31), readiness, setup, lambda x: px.get(x), pd.Series(100.0, index=DAYS), f, HOL)
    assert r and r["exit"]["p"]["C"] == [100.0, None]
    assert next(c for c in r["candidates"] if c["s"] == "C")["p"] is None


def test_compound_costs():
    assert SH.compound([["A"], ["A"]], [{"A": 0.1}, {"A": 0.0}], 0.01)["total"] == pytest.approx(0.99 * 1.1 - 1)
    # a full switch trades the whole value twice (sell A, buy B)
    t = SH.compound([["A"], ["B"]], [{"A": 0.1}, {"B": 0.0}], 0.01)["total"]
    assert t == pytest.approx(0.99 * 1.1 * (1 - 0.02) - 1)
    # a period without exit data is skipped, a name without a return left out
    r = SH.compound([["A", "B"], ["A"]], [{"A": 0.1}, None], 0.0)
    assert r["periods"] == [pytest.approx(0.1), None] and r["total"] == pytest.approx(0.1)


def test_report_math(tmp_path):
    f, out = tmp_path / "shadow.jsonl", tmp_path / "shadow.md"
    base = {"v": 1, "late_days": 0, "note": None, "recorded": "x", "nifty": 100.0}
    cands = [{"s": s, "p": 100.0} for s in "ABC"]
    recs = [{**base, "month_end": "2026-11", "date": "2026-11-30", "candidates": cands, "exit": None,
             "orders": {"live": ["A", "B"], "qm": ["A", "C"], "setup_first": ["B", "C"]}},
            {**base, "month_end": "2026-12", "date": "2026-12-31", "candidates": cands,
             "orders": {"live": ["A", "B"], "qm": ["A", "C"], "setup_first": ["B", "C"]},
             "exit": {"from": "2026-11-30", "p": {"A": [100, 110], "B": [100, 90], "C": [100, 120]}, "nifty": [100, 105]}},
            {**base, "month_end": "2027-01", "date": "2027-01-29", "candidates": cands,
             "orders": {"live": ["A", "B"], "qm": ["A", "C"], "setup_first": ["B", "C"]},
             "exit": {"from": "2026-12-31", "p": {"A": [110, 110], "B": [90, 90], "C": [120, None]}, "nifty": [105, None]}}]
    f.write_text("".join(json.dumps(r) + "\n" for r in recs))
    S = SH.summary(SH.load(f), 0.002)
    assert S["live"]["periods"][0] == pytest.approx(0.998 * 1.0 - 1)
    assert S["qm"]["periods"][0] == pytest.approx(0.998 * 1.15 - 1)
    assert S["all"]["periods"][0] == pytest.approx(0.998 * (1 + 0.2 / 3) - 1)
    assert S["nifty"]["periods"] == [pytest.approx(0.05), None] and S["nifty"]["missing"] == 1
    assert S["qm"]["missing"] == [[], ["C"]] and S["all"]["missing"] == [[], ["C"]] and S["live"]["missing"] == [[], []]
    assert S["qm"]["ahead_of_all"] == 1  # period 2: all candidates sell C (no close) and pay more in costs than live
    assert S["live"]["ahead_of_all"] == 1 and S["live"]["periods"][1] > S["all"]["periods"][1]
    # period 2: qm holds A only (C has no close): sells the drifted C, rebalances into A
    v1 = 0.998 * 1.15
    hold = {"A": 0.499 * 1.1, "C": 0.499 * 1.2}
    traded = abs(v1 - hold["A"]) + hold["C"]
    assert S["qm"]["total"] == pytest.approx((v1 - 0.002 * traded) - 1)
    text = SH.report(f, out, 0.002)
    assert out.read_text() == text and "Dropped (no price)" in text and "1: C" in text and "+14.77%" in text


def test_report_cli_and_empty(tmp_path, capsys):
    f, out = tmp_path / "none.jsonl", tmp_path / "r.md"
    SH.main(["--report", "--file", str(f), "--out", str(out)])
    assert "No record yet" in out.read_text() and "No record yet" in capsys.readouterr().out


def test_step_fails_soft(tmp_path):
    f, out = tmp_path / "shadow.jsonl", tmp_path / "r.md"

    def boom(_s):
        raise KeyError("no readiness")
    msg = SH.step(PICKS, date(2026, 11, 30), boom, setup, series({}), None, f, out, HOL)
    assert msg.startswith("failed:") and not f.exists() and not out.exists()
    assert SH.step(None, date(2026, 11, 30), readiness, setup, series({}), None, f, out, HOL).startswith("failed:")  # type: ignore[arg-type]
    ok = SH.step(PICKS, date(2026, 11, 30), readiness, setup, series({"A": 1.0, "B": 2.0, "C": 3.0}), None, f, out, HOL)
    assert ok.startswith("recorded 2026-11") and out.exists()
    assert SH.step(PICKS, date(2026, 11, 30), readiness, setup, series({}), None, f, out, HOL).startswith("not due")


def test_qm_tier0_counts_as_middle_and_caps_apply():
    rows = [row("X", 1, q=(99, 0), m=(99, 0)), row("Y", 2, q=(10, 4), m=(10, 4)), row("W", 3, q=(50, 3), m=(50, 3)),
            row("Z", 4, q=(80, 1), m=(80, 1))]
    assert [r["s"] for r in SH.qm_order(rows, date(2026, 11, 30))] == ["Z", "W", "X", "Y"]  # X: 0.5, not its 99
    same = [row(f"P{k}", k, i="Same", q=(100 - k, 1), m=(100 - k, 1)) for k in range(1, 5)]
    assert SH.capped(SH.qm_order(same, date(2026, 11, 30))) == ["P1", "P2"]  # 2 per industry
