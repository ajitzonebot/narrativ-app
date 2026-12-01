"""Corporate actions in the stored price history (feedback #281 "we are not capturing stock split, bonus, right issue etc";
issue log a947efcc17 TCC.NS, af42218549 DHRUVCA.BO, 1 Dec 2026). Synthetic series only."""
import json
from datetime import date

import numpy as np
import pandas as pd

from narrativ import corpfil
from narrativ import pricebreak as PB
from narrativ.prices import SEAM_BAND, WINDOW_DAYS, repair_demergers, repair_splits


def _df(days, close, volume=None):
    close = [float(x) for x in close]
    vol = [float(v) for v in volume] if volume is not None else [1e4] * len(close)
    return pd.DataFrame({"Open": close, "High": [c * 1.01 for c in close], "Low": [c * 0.99 for c in close], "Close": close,
                         "Volume": vol}, index=pd.DatetimeIndex(days))


def _jumps(df) -> list:
    r = (df["Close"].shift(1) / df["Close"]).dropna()
    return [str(d.date()) for d, x in r.items() if not SEAM_BAND[0] <= x <= SEAM_BAND[1]]


# ------------------------------------------------------------------ demergers in the stored history
def test_demerger_fall_is_rebased_once_and_volume_kept():
    # VEDL.NS-like: 773.60 on 29 Apr, 271.55 on the ex-date 30 Apr 2026 (NSE's file and Yahoo both unadjusted)
    days = ["2026-04-27", "2026-04-28", "2026-04-29", "2026-04-30", "2026-05-04"]
    store = {"V.NS": _df(days, [750.0, 739.30, 773.60, 271.55, 294.65], [100, 200, 300, 400, 500])}
    applied: set = set()
    out = repair_demergers(store, {"V.NS": ["2026-04-30"]}, applied)
    assert out == [["V.NS", "2026-04-30", round(773.60 / 271.55, 4)]] and applied == {"V.NS|2026-04-30|dm"}
    s = store["V.NS"]
    assert abs(s["Close"].iloc[2] - 271.55) < 1e-9 and abs(s["Close"].iloc[0] - 750.0 * 271.55 / 773.60) < 1e-9
    assert list(s["Volume"]) == [100, 200, 300, 400, 500]  # the share count does not change in a demerger
    assert _jumps(s) == []
    assert repair_demergers(store, {"V.NS": ["2026-04-30"]}, set()) == []  # adjusted: no fall left, never applied twice


def test_small_demerger_and_rise_and_missing_bars_are_left_alone():
    days = ["2026-07-20", "2026-07-21", "2026-07-22", "2026-07-23"]
    small = {"S.NS": _df(days, [100.0, 100.0, 90.0, 91.0])}  # a 10% fall cannot be told from a day's trading
    assert repair_demergers(small, {"S.NS": ["2026-07-22"]}, set()) == [] and small["S.NS"]["Close"].iloc[0] == 100.0
    up = {"U.NS": _df(days, [100.0, 100.0, 150.0, 151.0])}    # a rise on the ex-date is no spun-off value
    assert repair_demergers(up, {"U.NS": ["2026-07-22"]}, set()) == []
    assert repair_demergers(up, {"U.NS": ["2027-01-05"], "X.NS": ["2026-07-22"]}, set()) == []  # ex-date ahead; no prices


def test_window_reread_does_not_double_the_demerger():
    # Run 1 re-bases the history; run 2 re-reads the exchange window (raw bars before the ex-date again) while the older
    # history keeps run 1's re-base. The result must equal run 1's, with no seam where the window starts.
    days = list(pd.bdate_range("2026-04-01", "2026-05-08"))
    close = list(np.linspace(700, 773.6, 20)) + list(np.linspace(271.55, 290, len(days) - 20))
    ex = str(days[20].date())
    raw = _df(days, close)
    run1 = {"V.NS": raw.copy()}
    assert repair_demergers(run1, {"V.NS": [ex]}, set())
    w0 = days[20] - pd.Timedelta(days=WINDOW_DAYS)  # the window began 10 days before the ex-date
    old = run1["V.NS"][run1["V.NS"].index < w0]
    win = raw[raw.index >= w0]
    run2 = {"V.NS": pd.concat([old, win])}
    first = str(win.index[0].date())
    assert _jumps(run2["V.NS"]) == [first, ex]                 # the window's raw bars: a rise where it starts, the fall on the ex-date
    assert repair_demergers(run2, {"V.NS": [ex]}, set())
    assert _jumps(run2["V.NS"]) == []
    assert np.allclose(run2["V.NS"]["Close"].to_numpy(), run1["V.NS"]["Close"].to_numpy())


def test_splits_still_repaired_alongside_a_demerger():
    days = ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-07"]
    store = {"T.NS": _df(days, [233.0, 227.4, 233.3, 44.1, 41.08])}  # 1-into-5 split on 4 Sep, unadjusted
    assert repair_splits(store, {"T.NS": [["2026-09-04", 5.0]]}, set()) == [["T.NS", "2026-09-04", 5.0]]
    assert repair_demergers(store, {}, set()) == [] and _jumps(store["T.NS"]) == []


# ------------------------------------------------------------------ the exchange list keeps demergers
def test_corporate_actions_keep_demergers(monkeypatch, tmp_path):
    rows = {"V.NS": [["2026-04-30", "Demerger"]], "I.NS": [["2026-09-02", "Hive Off"]],
            "B.NS": [["2026-06-04", "Bonus 1:2"]], "D.BO": [["2026-03-01", "Scheme of Arrangement - Demerger"]]}
    monkeypatch.setattr(corpfil, "STORE", tmp_path / "corpfil.json")
    corpfil.STORE.write_text(json.dumps({"sb": {"asof": "2026-11-30", "v": corpfil.SB_VERSION, "rows": rows}}))
    assert corpfil.demergers() == {"V.NS": ["2026-04-30"], "I.NS": ["2026-09-02"], "D.BO": ["2026-03-01"]}
    assert corpfil.splits() == {"B.NS": [["2026-06-04", 1.5]]}  # a demerger gives no split ratio


class _NS:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def get(self, url, params=None):
        self.calls.append(params)
        return self.rows if len(self.calls) == 1 else []


def test_older_split_list_is_read_in_full_once_for_demergers():
    today = date(2026, 12, 1)
    ns = _NS([{"subject": "Demerger", "symbol": "VEDL", "exDate": "30-Apr-2026"},
              {"subject": "Dividend - Rs 5 Per Share", "symbol": "VEDL", "exDate": "14-Oct-2026"}])
    st = {"sb": {"asof": "2026-11-30", "rows": {"X.NS": [["2026-06-04", "Bonus 1:2"]]}}}  # version 1: no demergers kept
    corpfil._splits(ns, st, today)
    assert ns.calls[0]["from_date"] == "02-11-2021" and len(ns.calls) == 6  # five years again, a year per call
    assert st["sb"]["rows"]["VEDL.NS"] == [["2026-04-30", "Demerger"]] and st["sb"]["v"] == corpfil.SB_VERSION
    ns2 = _NS([])
    corpfil._splits(ns2, st, date(2026, 12, 2))
    assert ns2.calls[0]["from_date"] == "21-11-2026"  # current version: from the last read (1 Dec) less 10 days


def test_bse_stocks_are_read_again_for_demergers(monkeypatch):
    import bse
    calls = []

    class FakeBSE:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def actions(self, scripcode=None):
            calls.append(scripcode)
            return [] if scripcode is None else [{"scrip_code": 500001, "Ex_date": "01 Mar 2026", "Purpose": "Demerger"}]
    monkeypatch.setattr(bse, "BSE", FakeBSE)
    st = {"ca_bse": {"loaded": ["D.BO"], "loaded_sb": ["D.BO"]}}  # loaded before demergers were kept
    corpfil._bse_dividends(st, date(2026, 12, 1), {"D.BO": "500001"})
    assert "500001" in calls and st["sb"]["rows"]["D.BO"] == [["2026-03-01", "Demerger"]]
    calls.clear()
    corpfil._bse_dividends(st, date(2026, 12, 2), {"D.BO": "500001"})
    assert calls == [None]  # read once: only the upcoming list after that


# ------------------------------------------------------------------ why the price is down
IDX = pd.bdate_range(end="2026-11-27", periods=300)
TODAY = date(2026, 11, 27)


def _moves(s):
    flat = pd.Series(np.linspace(100, 100, len(IDX)), index=IDX)
    closes = {"X.NS": s} | {f"P{i}.NS": flat for i in range(4)} | {f"U{i}.NS": flat for i in range(25)}
    return PB.Moves(closes, {k: "Ind" if k[0] in "XP" else "Other" for k in closes}, flat)


def test_price_break_does_not_read_a_demerger_as_a_fall():
    adj = pd.Series(np.linspace(100, 90, len(IDX)), index=IDX)  # adjusted: down 10% over the window, not broken by 30%
    raw = adj.copy()
    raw.iloc[:200] = raw.iloc[:200] * 2.85  # VEDL-like: the demerger day left in the history
    ex = str(IDX[200].date())
    r = PB.explain(raw, moves=_moves(raw), sym="X.NS", today=TODAY, ctx={}, demergers=[ex])
    assert r["cls"] == "possible price-data error" and r["seam"]["date"] == ex
    assert f"on its demerger ex-date ({PB.fd(IDX[200])})" in r["line"]
    # without the exchange's demerger the fall stays a fall (a real crash looks the same); after the re-base nothing is broken
    assert PB.explain(raw, moves=_moves(raw), sym="X.NS", today=TODAY, ctx={})["cls"] != "possible price-data error"
    df = pd.DataFrame({"Open": raw, "High": raw, "Low": raw, "Close": raw, "Volume": 1e4}, index=IDX)
    store = {"X.NS": df}
    assert repair_demergers(store, {"X.NS": [ex]}, set())
    fixed = store["X.NS"]["Close"]  # the ex-date's whole fall is taken as the value spun off: that day's return becomes zero
    assert abs(fixed.iloc[199] - fixed.iloc[200]) < 1e-9 and np.allclose(fixed.iloc[200:], adj.iloc[200:])
    assert np.allclose(fixed.iloc[:200], adj.iloc[:200] * adj.iloc[200] / adj.iloc[199])
    res = PB.explain(fixed, moves=_moves(fixed), sym="X.NS", today=TODAY, ctx={}, demergers=[ex])
    assert res is None or res["cls"] != "possible price-data error"


def test_demerger_far_from_the_move_is_not_a_data_error():
    raw = pd.Series(np.linspace(100, 90, len(IDX)), index=IDX)
    raw.iloc[:200] = raw.iloc[:200] * 2.85
    far = str((IDX[200] - pd.Timedelta(days=PB.DEMERGER_DAYS + 3)).date())
    r = PB.explain(raw, moves=_moves(raw), sym="X.NS", today=TODAY, ctx={}, demergers=[far])
    assert r["cls"] != "possible price-data error"


def test_a_run_of_lower_circuits_is_a_real_fall():
    # DHRUVCA.BO (af42218549): 445.50 on 5 Jun 2026, then about 5% lower circuits day after day to 80.15 in August (Yahoo's
    # series the same, no action listed). No single day is beyond the band, so nothing is re-based or called a data error.
    c = [440.0] * 150 + [445.5 * 0.95 ** i for i in range(35)]
    c += [c[-1]] * (len(IDX) - len(c))
    s = pd.Series(c, index=IDX)
    df = pd.DataFrame({"Open": s, "High": s, "Low": s, "Close": s, "Volume": 1e3}, index=IDX)
    store = {"D.BO": df}
    hi = str(IDX[150].date())
    assert repair_splits(store, {"D.BO": [[hi, 2.0]]}, set()) == [] and repair_demergers(store, {"D.BO": [hi]}, set()) == []
    r = PB.explain(s, moves=_moves(s), sym="X.NS", today=TODAY, ctx={}, actions=[[hi, 2.0]], demergers=[hi])
    assert r["cls"] != "possible price-data error" and r["parts"]["stock"] < -75
