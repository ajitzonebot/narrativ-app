"""Chart jumps found on 29 Nov 2026 that came from the Yahoo seed, not from the market (each checked against NSE / BSE end-of-day
files, corporate actions and eod2_data)."""
import pandas as pd

from narrativ import prices
from narrativ.prices import SPLIT_CANDIDATES, cut_prelisting, prelisting_cut, repair_splits


def _df(days, close, volume=None):
    close = [float(x) for x in close]
    vol = volume if volume is not None else [1e4] * len(close)
    return pd.DataFrame({"Open": close, "High": [c * 1.01 for c in close], "Low": close, "Close": close, "Volume": vol},
                        index=pd.DatetimeIndex(days))


def _padded(days, close, untraded):
    """Bars `untraded` (positions) are Yahoo's padding: volume 0, open = high = low = close."""
    df = _df(days, close)
    for i in untraded:
        df.iloc[i, df.columns.get_loc("High")] = df["Close"].iloc[i]
        df.iloc[i, df.columns.get_loc("Volume")] = 0
    return df


def test_padding_before_the_first_day_on_nse_is_dropped():  # RAJPALAYAM.NS: 314.26 x3, then 794.01 on 20 Apr 2026 (NSE's first day)
    days = ["2026-04-15", "2026-04-16", "2026-04-17", "2026-04-20", "2026-04-21", "2026-04-22"]
    df = _padded(days, [314.26, 314.26, 314.26, 794.01, 794.51, 793.21], [0, 1, 2])
    assert prelisting_cut(df) == 3
    store = {"RAJPALAYAM.NS": df, "OK.NS": _df(days, [10, 10.1, 10.2, 10.1, 10.0, 10.3])}
    assert cut_prelisting(store) == [["RAJPALAYAM.NS", "2026-04-20"]]
    assert store["RAJPALAYAM.NS"].index[0] == pd.Timestamp("2026-04-20") and len(store["OK.NS"]) == 6
    assert cut_prelisting(store) == []                                              # nothing left to drop


def test_old_rows_before_a_listing_gap_are_dropped_only_when_the_level_breaks():
    # GOODYEAR.NS: rows to 6 Dec 2023, no row until 15 Apr 2026, padding at 1234.96, NSE's first day 20 Apr 2026 at 773.20
    days = ["2023-10-24", "2023-10-25", "2023-10-26", "2023-12-06", "2026-04-15", "2026-04-17", "2026-04-20", "2026-04-21"]
    good = _padded(days, [1230, 1234.96, 1234.96, 1234.96, 1234.96, 1234.96, 773.2, 780], [2, 3, 4, 5])
    assert prelisting_cut(good) == 6
    # FORCEMOT.NS: the same padding and a 63-day hole in Yahoo's rows from 26 Oct 2023, then trading within the band: kept
    days2 = ["2023-10-24", "2023-10-25", "2023-10-26", "2023-12-06", "2024-02-07", "2024-02-13", "2024-02-14", "2024-02-15"]
    force = _padded(days2, [3300, 3327.52, 3327.52, 3327.52, 3327.52, 3327.52, 3400, 3420], [2, 3, 4, 5])
    assert prelisting_cut(force) == 0
    # a suspension inside a traded history (no gap in the rows) stays, however far the price moves on resumption
    days3 = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
    assert prelisting_cut(_padded(days3, [50, 50, 50, 20, 21], [1, 2])) == 0
    # the Nifty has no volume at all and no flat bars: untouched
    nifty = _df(days3, [26000, 26100, 26050, 26200, 26300], volume=[0] * 5)
    assert prelisting_cut(nifty) == 0


def test_download_drops_the_padding(monkeypatch):  # a new seed never stores it
    days = ["2026-08-10", "2026-08-11", "2026-08-12", "2026-08-13", "2026-08-14", "2026-08-17", "2026-08-18", "2026-08-19"]
    kse = _padded(days, [640.04] * 5 + [187.06, 191.24, 190.16], [0, 1, 2, 3, 4])
    monkeypatch.setattr(prices.yf, "download", lambda *a, **k: kse)
    got = prices.download(["KSE.NS"], min_rows=1)
    assert got["KSE.NS"].index[0] == pd.Timestamp("2026-08-17") and len(got["KSE.NS"]) == 3


def test_split_seam_on_a_year_boundary_is_taken_at_any_distance():
    # REDTAPE.NS: bonus 3:1 ex 4 Feb 2025; Yahoo's 2025 rows adjusted, 2024 not: 856.87 -> 215.75 on 31 Dec 2024 -> 1 Jan 2025
    days = ["2024-12-30", "2024-12-31", "2025-01-01", "2025-01-02", "2025-02-03", "2025-02-04", "2025-02-05"]
    df = _df(days, [850.0, 856.87, 215.75, 216.0, 220.0, 221.0, 219.0])
    store = {"REDTAPE.NS": df}
    assert repair_splits(store, {"REDTAPE.NS": [["2025-02-04", 4.0]]}, set()) == [["REDTAPE.NS", "2025-02-04", 4.0]]
    c = store["REDTAPE.NS"]["Close"]
    assert abs(c.iloc[1] - 214.22) < 0.01 and c.iloc[2] == 215.75 and abs(store["REDTAPE.NS"]["Volume"].iloc[0] - 4e4) < 1e-6
    assert repair_splits(store, {"REDTAPE.NS": [["2025-02-04", 4.0]]}, set()) == []  # level now
    # the same fall on any other day that far back is a crash until checked: listed, not repaired
    df2 = _df(["2024-12-27", "2024-12-30", "2025-01-01", "2025-01-02", "2025-02-03", "2025-02-04"], [850.0, 215.0, 215.75, 216.0, 220.0, 221.0])
    assert repair_splits({"X.NS": df2}, {"X.NS": [["2025-02-04", 4.0]]}, set()) == []
    assert SPLIT_CANDIDATES == ["X.NS 2024-12-30 x3.95 (ex 2025-02-04)"]
    # inside the band (a bonus 1:4 is a 20% fall, as a trading day can be) a year boundary is not enough either
    df3 = _df(["2024-12-30", "2024-12-31", "2025-01-01", "2025-01-02", "2025-02-03", "2025-02-04"], [100.0, 100.0, 80.0, 81.0, 82.0, 82.5])
    assert repair_splits({"X.NS": df3}, {"X.NS": [["2025-02-04", 1.25]]}, set()) == []


def test_every_year_chunk_of_a_seed_is_brought_to_one_level():
    # SILVERTUC.NS (bonus 1:1 and Rs 10 -> Rs 2, ex 6 Mar 2026): Yahoo's 2023 rows adjusted, 2022 and 2024-25 not, 2026 adjusted
    days = ["2022-12-29", "2022-12-30", "2023-01-02", "2023-01-03", "2023-12-28", "2023-12-29", "2024-01-01", "2024-01-02",
            "2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02", "2026-03-05", "2026-03-06", "2026-03-09"]
    close = [347.1, 346.55, 35.36, 35.34, 68.29, 69.41, 700.09, 706.3, 1010.54, 1094.73, 110.3, 124.69, 150.0, 151.0, 149.0]
    store = {"SILVERTUC.NS": _df(days, close)}
    assert repair_splits(store, {"SILVERTUC.NS": [["2026-03-06", 10.0]]}, set()) == [["SILVERTUC.NS", "2026-03-06", 10.0]]
    c = store["SILVERTUC.NS"]["Close"]
    eod2 = {"2022-12-30": 34.7, "2023-01-02": 35.4, "2023-12-29": 69.5, "2024-01-01": 70.1, "2025-12-31": 109.6, "2026-01-01": 110.45}
    for d, v in eod2.items():                                                        # eod2_data's adjusted closes
        assert abs(c[pd.Timestamp(d)] / v - 1) < 0.02, d
    for a, b in (("2022-12-30", "2023-01-02"), ("2023-12-29", "2024-01-01"), ("2025-12-31", "2026-01-01")):
        assert 0.9 < c[pd.Timestamp(a)] / c[pd.Timestamp(b)] < 1.1, a              # no seam left at any year boundary


def test_unadjusted_days_between_a_rise_and_a_fall_are_rescaled():
    # A1L.BO: bonus 3:1 ex 31 Dec 2025, split Rs 10 -> Re 1 ex 8 Jan 2026 (BSE). Yahoo: 50.31 on 31 Dec, 478.01 .. 453.02 on 1-6 Jan
    # (BSE's raw 482.05 .. 456.85, not adjusted for the split), 43.04 on 7 Jan (raw 434.05 / 10), 40.90 on 8 Jan
    days = ["2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
    close = [47.92, 50.31, 478.01, 454.11, 431.45, 453.02, 43.04, 40.9, 38.87]
    store = {"A1L.BO": _df(days, close)}
    assert repair_splits(store, {"A1L.BO": [["2025-12-31", 4.0], ["2026-01-08", 10.0]]}, set()) == [["A1L.BO", "2026-01-08", 10.0]]
    c = store["A1L.BO"]["Close"]
    assert abs(c.iloc[0] - 47.92) < 1e-9 and abs(c.iloc[1] - 50.31) < 1e-9 and abs(c.iloc[2] - 47.801) < 1e-3 and c.iloc[6] == 43.04
    assert (c.shift(1) / c).dropna().between(0.75, 1.33).all()
