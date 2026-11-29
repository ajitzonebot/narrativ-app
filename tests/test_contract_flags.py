"""Data errors the JSON contract check flagged on 29 Nov 2026 (schema-valid, values wrong)."""
import json
from datetime import date

import pandas as pd

from narrativ import corpfil
from narrativ.corpfil import split_ratio
from narrativ.prices import cut_relisted, repair_splits


def _fake_bse(monkeypatch, upcoming, per_stock):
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
            return upcoming if scripcode is None else per_stock.get(scripcode, [])
    monkeypatch.setattr(bse, "BSE", FakeBSE)
    return calls


def test_split_ratio_bse_wording_and_consolidation():
    assert split_ratio("Stock  Split From Rs.10/- to Rs.2/-") == 5           # BSE
    assert split_ratio("Bonus issue 1:1") == 2 and abs(split_ratio("Bonus issue 5:9") - 14 / 9) < 1e-9
    assert split_ratio("Consolidation Of Equity Shares From Re 1 Per Share To Rs 10 Per Share") == 0.1   # NSE VERTOZ, 25 Jun 2025
    assert split_ratio("Consolidation of Shares ") is None                    # BSE gives no ratio
    assert split_ratio("Scheme Of Arrangement - Bonus NCRPS 1:1") is None     # preference shares: equity count unchanged
    assert split_ratio("Resolution Plan -Suspension ") is None
    assert split_ratio("From Rs 10 To Rs 2 dividend") == 5 and split_ratio("Rights From Rs 2 To Rs 10") is None


def test_repair_splits_handles_a_consolidation():
    idx = pd.DatetimeIndex(["2026-06-23", "2026-06-24", "2026-06-25"])
    df = pd.DataFrame({"Open": [10.0, 101, 102], "High": [10.5, 103, 104], "Low": [9.8, 99, 100], "Close": [10.2, 102.0, 103.0],
                       "Volume": [10000, 1000, 1100]}, index=idx)
    store = {"X.NS": df}
    assert repair_splits(store, {"X.NS": [["2026-06-24", 0.1]]}, set()) == [["X.NS", "2026-06-24", 0.1]]
    assert abs(store["X.NS"]["Close"].iloc[0] - 102.0) < 1e-6 and abs(store["X.NS"]["Volume"].iloc[0] - 1000) < 1e-6
    assert repair_splits(store, {"X.NS": [["2026-06-24", 0.1]]}, set()) == []   # adjusted now: no jump left


def test_bse_actions_feed_splits_for_bo_symbols(monkeypatch, tmp_path):  # LORDSMARK.BO: .BO stocks were never repaired
    lords = [{"scrip_code": 501261, "Ex_date": "02 Aug 2002", "Purpose": "General "},
             {"scrip_code": 501261, "Ex_date": "20 Nov 2025", "Purpose": "Resolution Plan -Suspension "}]
    old = [{"scrip_code": 500002, "Ex_date": "15 Oct 2025", "Purpose": "Stock  Split From Rs.10/- to Rs.2/-"},
           {"scrip_code": 500002, "Ex_date": "15 Aug 2025", "Purpose": "Final Dividend - Rs. - 1.0000"}]
    upcoming = [{"scrip_code": 500003, "Ex_date": "30 Nov 2026", "Purpose": "Bonus issue 1:1"}]
    calls = _fake_bse(monkeypatch, upcoming, {"501261": lords, "500002": old})
    st = {"ca_bse": {"loaded": ["Y.BO"]}}                       # loaded for dividends before splits were kept: read once more
    corpfil._bse_dividends(st, date(2026, 11, 29), {"LORDSMARK.BO": "501261", "Y.BO": "500002", "Z.BO": "500003"})
    rows = st["sb"]["rows"]
    assert rows["LORDSMARK.BO"] == [["2025-11-20", "Resolution Plan -Suspension"]]
    assert rows["Y.BO"] == [["2025-10-15", "Stock  Split From Rs.10/- to Rs.2/-"]] and rows["Z.BO"] == [["2026-11-30", "Bonus issue 1:1"]]
    assert set(st["ca_bse"]["loaded_sb"]) == {"LORDSMARK.BO", "Y.BO", "Z.BO"} and "500002" in calls
    monkeypatch.setattr(corpfil, "STORE", tmp_path / "corpfil.json")
    corpfil.STORE.write_text(json.dumps(st))
    assert corpfil.splits()["Y.BO"] == [["2025-10-15", 5.0]] and corpfil.splits()["Z.BO"] == [["2026-11-30", 2.0]]
    assert corpfil.relistings() == {"LORDSMARK.BO": ["2025-11-20"]}
    calls.clear()
    corpfil._bse_dividends(st, date(2026, 11, 30), {"LORDSMARK.BO": "501261", "Y.BO": "500002", "Z.BO": "500003"})
    assert calls == [None]                                       # all loaded: only the upcoming list


def test_history_before_a_resolution_plan_relisting_is_dropped():  # LORDSMARK.BO 13354 frozen, trading again at ~63 on 10 Jul 2026
    idx = pd.DatetimeIndex(["2025-11-07", "2025-11-10", "2025-11-11", "2025-11-20", "2026-07-09", "2026-07-10", "2026-07-13"])
    df = pd.DataFrame({"Open": [667.72, 667.72, 13354.41, 13354.41, 13354.41, 60.0, 66.15],
                       "High": [667.72, 667.72, 13354.41, 13354.41, 13354.41, 63.0, 66.15],
                       "Low": [667.72, 667.72, 13354.41, 13354.41, 13354.41, 60.0, 66.15],
                       "Close": [667.72, 667.72, 13354.41, 13354.41, 13354.41, 63.0, 66.15],
                       "Volume": [0, 0, 0, 0, 0, 729556, 19066]}, index=idx)
    store = {"LORDSMARK.BO": df}
    assert cut_relisted(store, {"LORDSMARK.BO": ["2025-11-20"]}) == [["LORDSMARK.BO", "2025-11-20", "2026-07-10"]]
    s = store["LORDSMARK.BO"]
    assert s.index[0] == pd.Timestamp("2026-07-10") and s["Close"].max() == 66.15
    assert cut_relisted(store, {"LORDSMARK.BO": ["2025-11-20"]}) == []          # already cut
    still = {"S.BO": df.iloc[:5]}                                                # still suspended: nothing to cut yet
    assert cut_relisted(still, {"S.BO": ["2025-11-20"]}) == [] and len(still["S.BO"]) == 5


def _fin(revs: dict) -> dict:
    """Minimal NSE-filing store: {quarter end: revenue ₹ cr}."""
    def q(qe, r):
        return {"Consolidated": {"q": {"rev": r * 1e7, "income": r * 1e7, "exp": 1e7, "fin": 0.0, "dep": 0.0, "pat": r * 0.7e7,
                                       "pat_owners": r * 0.7e7, "share_cap": 1e8, "fv": 10.0, "eps": 1.0},
                                 "ytd": {}, "bs": {}, "end": qe, "shares": 1e7, "flags": [], "url": "u", "filed": qe,
                                 "src": "NSE integrated filing", "kind": "general"}}
    return {"symbol": "X.NS", "basis": "Consolidated", "quarters": {k: q(k, v) for k, v in sorted(revs.items(), reverse=True)}}


def test_revenue_growth_on_a_negative_quarter_is_none():  # SILINV.NS: Q4 FY26 revenue -5.64 cr vs 0.58 cr, YoY was -1072.4%
    from narrativ import metrics as MX
    assert MX._rev_growth(-5.64, 0.58) is None and MX._rev_growth(5.0, 0.0) is None and MX._rev_growth(0.0, 4.0) == -100.0
    assert MX._growth(-5.64, 0.58) is not None          # profit growth keeps its sign (turnarounds are handled separately)
    M = MX.compute(_fin({"2025-03-31": 0.58, "2025-06-30": 13.67, "2025-09-30": 28.65, "2025-12-31": 27.2, "2026-03-31": -5.64,
                         "2026-06-30": 23.75, "2026-09-30": 39.35}), 100.0)
    assert "rev_yoy_prev2_pct" not in M and abs(M["rev_yoy_pct"]["v"] - 37.3) < 0.1


def test_previous_quarter_growth_outside_the_cap_is_not_meaningful():  # SPARC.NS: Q4 FY26 1853.22 cr vs 27.19 cr, +6715.8%
    from narrativ import metrics as MX
    M = MX.compute(_fin({"2025-03-31": 27.19, "2025-06-30": 9.64, "2025-09-30": 7.86, "2025-12-31": 8.45, "2026-03-31": 1853.22,
                         "2026-06-30": 39.92, "2026-09-30": 30.03}), 100.0)
    p2 = M["rev_yoy_prev2_pct"]
    assert abs(p2["v"] - 6715.8) < 0.1 and p2["nm"] is True and MX.val(M, "rev_yoy_prev2_pct") is None
    assert p2["in"] == {"quarter": "2026-03-31", "this_q_cr": 1853.22, "year_ago_cr": 27.19}
    assert M["rev_yoy_prev_pct"].get("nm") is True and "nm" not in M["rev_yoy_pct"]   # 314% vs 282% (cap 300%)


def test_negative_ttm_revenue_is_flagged_not_used():  # DHENUBUILD.BO: Yahoo quarters summed to -0.4 cr
    from narrativ import metrics as MX
    y = {"sharesOutstanding": 5933792940, "quarters": [
        {"date": "2025-09-30", "revenue": 5163000.0, "net_income": 2428000.0},
        {"date": "2025-12-31", "revenue": 0.0, "net_income": 8121000.0},
        {"date": "2026-03-31", "revenue": -9390000.0, "net_income": -26508000.0},     # filed: (93.90) lakh, a reversal
        {"date": "2026-06-30", "revenue": 0.0, "net_income": 8437000.0}]}
    b = {"q": {"2026-06-30": {"rev": 1.19, "pat": 0.84}, "2026-09-30": {"rev": 0.09, "pat": -0.04}}, "url": "u"}
    M = MX.compute({}, 3.43, y, None, b)
    r = M["revenue_ttm_cr"]
    assert r["v"] == -0.4 and r["nm"] is True and MX.val(M, "revenue_ttm_cr") is None
    assert any("below zero" in f for f in M["flags"])
    assert any("2026-06-30 differs from BSE by -100%" in f for f in M["flags"])     # Yahoo's 0 against BSE's 1.19 cr
    # NSE path: a negative TTM is n/m and no ratio is built on it; the quarter's margin needs revenue above zero too
    revs = {"2025-06-30": 0.5, "2025-09-30": 0.4, "2025-12-31": 0.84, "2026-03-31": -0.94, "2026-06-30": 0.1, "2026-09-30": -0.5}
    N = MX.compute(_fin(revs), 3.43)
    assert N["revenue_ttm_cr"]["nm"] is True and "ebitda_margin_pct" not in N and "ebitda_margin_q_pct" not in N
    P = MX.compute(_fin({**revs, "2026-09-30": 2.0}), 3.43)
    assert "nm" not in P["revenue_ttm_cr"] and "ebitda_margin_pct" in P


def _offline_prices(monkeypatch, tmp_path, yahoo):
    """download_cached() with the exchange files, NSE session, Yahoo and the corporate-actions store replaced."""
    from narrativ import bhav, filings, prices
    days = [date(2026, 11, d) for d in (23, 24, 25, 26, 27)]
    hm = {d: (13.5, 13.7, 13.1, 13.2 + i / 100, 1e5, 13.2 + (i - 1) / 100 if i else 13.3) for i, d in enumerate(days)}

    class NS:
        s = None
    monkeypatch.setattr(filings, "NSESession", NS)
    monkeypatch.setattr(bhav, "nse", lambda ns, d: {"_date": d.isoformat()} if d in hm else {})
    monkeypatch.setattr(bhav, "bse", lambda d: {"_date": d.isoformat(), "500500": hm[d]} if d in hm else {})
    monkeypatch.setattr(bhav, "index", lambda ns, d: (d.isoformat(), (1, 1, 1, 1, 0, None)) if d in hm else None)
    monkeypatch.setattr(prices, "STORE", tmp_path / "prices.pkl")
    monkeypatch.setattr(prices, "META", tmp_path / "meta.json")
    monkeypatch.setattr(prices, "_ist_today", lambda: date(2026, 11, 29))
    monkeypatch.setattr(prices, "_bse_codes", lambda: {"HINDMOTORS.BO": "500500"})
    monkeypatch.setattr(prices, "download", lambda syms, period="5y": {s: yahoo[s] for s in syms if s in yahoo})
    monkeypatch.setattr(corpfil, "STORE", tmp_path / "corpfil.json")
    corpfil.STORE.write_text(json.dumps({"sb": {"asof": "2026-11-28", "rows": {}}}))
    return prices


def test_bse_stock_without_yahoo_history_is_priced_from_the_exchange_file(monkeypatch, tmp_path):  # HINDMOTORS.BO, 29 Nov 2026
    prices = _offline_prices(monkeypatch, tmp_path, {})
    out = prices.download_cached(["HINDMOTORS.BO"])
    hm = out["HINDMOTORS.BO"]
    assert len(hm) == 5 and abs(hm["Close"].iloc[-1] - 13.24) < 1e-4    # the BSE file's close, Yahoo had nothing
    meta = json.loads(prices.META.read_text())
    assert meta["miss"]["HINDMOTORS.BO"] == "2026-11-29"                 # Yahoo is asked again in a week for the long history
    # a week later Yahoo has only a short series: the exchange history is kept; a longer one replaces it
    meta["miss"]["HINDMOTORS.BO"] = "2026-11-20"
    prices.META.write_text(json.dumps(meta))
    one = pd.DataFrame({"Open": [13.49], "High": [13.49], "Low": [13.05], "Close": [13.26], "Volume": [69899.0]},
                       index=pd.DatetimeIndex(["2026-11-27"]))
    monkeypatch.setattr(prices, "download", lambda syms, period="5y": {"HINDMOTORS.BO": one})
    assert len(prices.download_cached(["HINDMOTORS.BO"])["HINDMOTORS.BO"]) == 5
    meta = json.loads(prices.META.read_text())
    meta["miss"]["HINDMOTORS.BO"] = "2026-11-20"
    prices.META.write_text(json.dumps(meta))
    idx = pd.bdate_range("2021-12-01", "2026-11-27")
    long = pd.DataFrame({"Open": 13.0, "High": 13.5, "Low": 12.5, "Close": 13.0, "Volume": 1e5}, index=idx)
    monkeypatch.setattr(prices, "download", lambda syms, period="5y": {"HINDMOTORS.BO": long})
    got = prices.download_cached(["HINDMOTORS.BO"])["HINDMOTORS.BO"]
    assert len(got) > 1000 and "HINDMOTORS.BO" not in json.loads(prices.META.read_text())["miss"]


def test_split_jump_at_the_window_seam_is_repaired():  # BANSALWIRE.NS: ex 16 Oct 2026, stored fall 323.05 -> 65.14 on 5 -> 6 Oct
    days = ["2026-10-01", "2026-10-05", "2026-10-06", "2026-10-07", "2026-10-14", "2026-10-15", "2026-10-16", "2026-10-19"]
    close = [323.05, 323.05, 65.14, 64.8, 62.8, 63.12, 61.65, 62.7]                # the published chart's closes
    df = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": [1e4] * 8}, index=pd.DatetimeIndex(days))
    store = {"BANSALWIRE.NS": df}
    assert repair_splits(store, {"BANSALWIRE.NS": [["2026-10-16", 5.0]]}, set()) == [["BANSALWIRE.NS", "2026-10-16", 5.0]]
    s = store["BANSALWIRE.NS"]["Close"]
    assert abs(s.iloc[0] - 64.61) < 0.01 and abs(s.iloc[1] - 64.61) < 0.01 and s.iloc[2] == 65.14 and s.iloc[-1] == 62.7
    assert repair_splits(store, {"BANSALWIRE.NS": [["2026-10-16", 5.0]]}, set()) == []        # continuous now



def test_older_seam_and_same_day_bonus_and_split(monkeypatch, tmp_path):  # SILVERTUC.NS / TRENT.NS, eod2_data cross-check
    # SILVERTUC: bonus 1:1 and Rs 10 -> Rs 2 split, both ex 6 Mar 2026 (NSE): one move of 10
    monkeypatch.setattr(corpfil, "STORE", tmp_path / "corpfil.json")
    corpfil.STORE.write_text(json.dumps({"sb": {"rows": {"SILVERTUC.NS": [
        ["2026-03-06", "Bonus 1:1"], ["2026-03-06", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share"],
        ["2026-03-06", "Bonus 1:1"]]}}}))
    assert corpfil.splits() == {"SILVERTUC.NS": [["2026-03-06", 10.0]]}
    # the stored fall sits on 31 Dec 2025 -> 1 Jan 2026, two months before the ex-date: beyond the circuit band, so it is taken
    days = ["2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02", "2026-03-05", "2026-03-06", "2026-03-09"]
    close = [1010.54, 1094.73, 110.3, 124.69, 150.0, 151.0, 149.0]
    df = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": [1e4] * 7}, index=pd.DatetimeIndex(days))
    store = {"SILVERTUC.NS": df}
    assert repair_splits(store, {"SILVERTUC.NS": [["2026-03-06", 10.0]]}, set()) == [["SILVERTUC.NS", "2026-03-06", 10.0]]
    assert abs(store["SILVERTUC.NS"]["Close"].iloc[1] - 109.473) < 1e-3 and store["SILVERTUC.NS"]["Close"].iloc[2] == 110.3
    # an older move inside the band (a bonus 1:4 is a 20% fall, as a trading day can be) is not taken; inside the window it is
    c2 = [100.0, 100.0, 80.0, 81.0, 82.0, 82.5, 83.0]
    small = pd.DataFrame({"Open": c2, "High": c2, "Low": c2, "Close": c2, "Volume": [1e4] * 7}, index=pd.DatetimeIndex(days))
    assert repair_splits({"X.NS": small}, {"X.NS": [["2026-03-06", 1.25]]}, set()) == []
    near = small.copy()
    near.index = pd.DatetimeIndex(["2026-02-25", "2026-02-26", "2026-02-27", "2026-03-02", "2026-03-05", "2026-03-06", "2026-03-09"])
    assert repair_splits({"X.NS": near}, {"X.NS": [["2026-03-06", 1.25]]}, set()) == [["X.NS", "2026-03-06", 1.25]]


def test_older_crash_matching_a_ratio_is_listed_not_repaired():  # a real 33% fall years back must not be read as a bonus 1:2
    import pandas as pd
    from narrativ.prices import SPLIT_CANDIDATES, repair_splits
    idx = pd.DatetimeIndex(["2023-03-01", "2023-03-02", "2026-06-02", "2026-06-03", "2026-06-04"])
    df = pd.DataFrame({"Open": [150, 100, 98, 99, 99], "High": [150, 100, 99, 100, 100], "Low": [150, 100, 97, 98, 98],
                       "Close": [150.0, 100.0, 98.0, 99.0, 99.5], "Volume": [10, 30, 10, 10, 10]}, index=idx)
    store = {"XYZ.NS": df}
    assert repair_splits(store, {"XYZ.NS": [["2026-06-04", 1.5]]}, set()) == []  # history already adjusted at the ex-date
    assert store["XYZ.NS"]["Close"].iloc[0] == 150.0
    assert SPLIT_CANDIDATES == ["XYZ.NS 2023-03-02 x1.5 (ex 2026-06-04)"]
