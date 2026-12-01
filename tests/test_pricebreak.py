"""Why the price is down (owner, 30 Nov 2026; RULES.md "Why the price is down"; narrativ/pricebreak.py)."""
import copy
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from narrativ import funnel as FN
from narrativ import next as NX
from narrativ import pricebreak as PB
from narrativ import requeue as RQ

TODAY = date(2026, 11, 27)
IDX = pd.bdate_range(end="2026-11-27", periods=300)
HI = 150  # the 52-week high sits on bar 150 (IDX[150])


def path(fall: float, rise: float = 0.3, hi: int = HI) -> pd.Series:
    """Rises `rise` to bar `hi`, then falls to (1 + fall) of the high by the last bar (smooth, no one-day jumps)."""
    up = np.linspace(100, 100 * (1 + rise), hi + 1)
    down = np.linspace(up[-1], up[-1] * (1 + fall), len(IDX) - hi)[1:]
    return pd.Series(np.concatenate([up, down]), index=IDX)


def market(stock: pd.Series, peers: float, others: float, nifty: float, n_peers: int = 4, n_others: int = 25) -> PB.Moves:
    closes = {"X.NS": stock} | {f"P{i}.NS": path(peers) for i in range(n_peers)} | {f"U{i}.NS": path(others) for i in range(n_others)}
    ind = {s: ("Ind" if s.startswith(("X", "P")) else "Other") for s in closes}
    return PB.Moves(closes, ind, path(nifty, 0.1))


def run(stock, mv, **kw):
    return PB.explain(stock, moves=mv, sym="X.NS", today=TODAY, **kw)


# ------------------------------------------------------------------ when it applies
def test_not_broken_gives_no_item():
    up = pd.Series(np.linspace(100, 160, len(IDX)), index=IDX)
    assert PB.broken(up) is None
    assert run(up, market(up, 0.1, 0.1, 0.1)) is None


def test_each_broken_test():
    assert any("below its 200-day average" in w for w in PB.broken(path(-0.12))["why"])
    assert any("52-week high" in w for w in PB.broken(path(-0.35))["why"])
    flat = pd.Series(np.r_[np.full(299, 100.0), 104.0], index=IDX)  # range 100-104: within 10% of the low, above the average
    assert PB.broken(flat)["why"] == ["within 10% of its 52-week low"]


# ------------------------------------------------------------------ classes
def test_market_driven():
    s = path(-0.22)
    r = run(s, market(s, -0.20, -0.20, -0.18), large=True)
    assert r["cls"] == "market-driven" and r["line"].startswith("Mostly the market: down 22% since its 52-week high close")
    assert r["parts"]["market_is"] == "Nifty 50" and r["parts"]["industry"] == -20.0 and r["parts"]["specific"] == -2.0


def test_industry_driven():
    s = path(-0.28)
    r = run(s, market(s, -0.24, -0.03, -0.06))
    assert r["cls"] == "industry-driven"
    assert r["line"] == (f"Mostly its industry: down 28% since its 52-week high close ({PB.fd(IDX[HI])}); industry -24% across 4 peers, "
                         "Nifty 50 -6%, typical stock -3%.")


def test_company_specific_results():
    s = path(-0.35)
    quarterly = [["2025-09-30", 500, 50, 10], ["2025-12-31", 520, 52, 10], ["2026-03-31", 530, 53, 10], ["2026-06-30", 540, 54, 10],
                 ["2026-09-30", 490, 30, 6]]
    r = run(s, market(s, -0.05, -0.02, -0.01), ctx={"quarterly": quarterly, "filed": {"2026-09-30": "2026-11-12"}})
    assert r["cls"] == "company-specific: weak results" and r["cause"] == "results"
    assert "30 points more than its industry" in r["line"]
    assert "Q2 FY27 profit down 40% year on year (₹30 cr vs ₹50 cr) (results 12 Nov 2026)" in r["line"]


def test_company_specific_filing_and_holdings_cite_dates():
    s = path(-0.35)
    ctx = {"events": [{"date": "2026-10-05", "type": "Rating downgrade", "sev": "red", "text": "x", "url": "https://n/x.pdf"},
                      {"date": "2026-10-06", "type": "Auditor resigned", "sev": "red", "text": "y", "url": "https://n/f.pdf"}],
           "false_alarms": {"https://n/f.pdf"},
           "shp": {"2026-03-31": {"fii": 12.0, "mf": 8.0, "pledge": 0.0}, "2026-09-30": {"fii": 9.5, "mf": 8.2, "pledge": 0.0}}}
    r = run(s, market(s, -0.05, -0.02, -0.01), ctx=ctx)
    assert r["cls"] == "company-specific: rating downgrade" and r["u"] == "https://n/x.pdf"
    assert "Rating downgrade filed 5 Oct 2026" in r["line"] and "Auditor" not in r["line"]  # a false alarm is not evidence
    assert "Foreign investors cut their stake 12.0% to 9.5% (quarters to 31 Mar 2026 and 30 Sep 2026)" in r["line"]


def test_panic_selling_needs_volume_and_no_filing():
    s = path(-0.30)
    vol = pd.Series(1000.0, index=IDX)
    for i in (220, 260):  # two 7% falls on 5x volume
        s.iloc[i:] = s.iloc[i:] * 0.93
        vol.iloc[i] = 5000.0
    mv = market(s, 0.0, 0.0, 0.0)
    r = run(s, mv, volume=vol, ctx={})
    assert r["cls"] == "panic selling (no filing)" and r["line"].startswith("Heavy selling with no filing:")
    assert "2 sharp fall(s)" in r["line"] and "the largest -7% on" in r["line"] and "times its usual volume" in r["line"]
    filed = {"events_all": [{"date": str(IDX[220].date()), "type": "Other", "sev": "info"}]}
    assert run(s, mv, volume=vol, ctx=filed)["cls"] == "unexplained"  # one day left, under 8%: not panic


def test_derating_earnings_intact():
    s = path(-0.30)
    q = [[f"{y}-{m}", 1000, 100, 15] for y in (2025, 2026) for m in ("03-31", "06-30", "09-30", "12-31")][:7]
    r = run(s, market(s, 0.0, 0.0, 0.0), ctx={"quarterly": q, "pe_now": 20.0})
    assert r["cls"] == "de-rating, earnings intact"
    assert r["derating"]["pe0"] > 25 and "P/E about 29 then and 20 now" in r["line"]


def test_unexplained_and_research_replaces_it():
    s = path(-0.30)
    mv = market(s, 0.0, 0.0, 0.0)
    r = run(s, mv, ctx={})
    assert r["cls"] == "unexplained"
    assert r["line"].startswith("Unexplained: down 30% since its 52-week high close") and r["line"].endswith(
        "with no filing, result or holding change we can see.")
    pb = {"date": "2026-11-20", "cause": "real problem", "why": "the US unit lost its largest customer", "quote": "q", "source": "https://s"}
    r2 = run(s, mv, ctx={}, research=pb)
    assert r2["cls"] == "researched: real problem" and r2["line"].startswith("Research (20 Nov 2026), real problem: the US unit lost")
    assert run(s, mv, ctx={}, research=pb | {"date": "2026-09-01"})["cls"] == "unexplained"  # older than 30 days


# ------------------------------------------------------------------ data error guard
def test_split_seam_is_a_possible_data_error_not_a_fall():
    s = path(-0.10)
    s.iloc[:200] = s.iloc[:200] * 2  # unadjusted 2-for-1 split: a one-day halving on bar 200
    r = run(s, market(s, 0.0, 0.0, 0.0), actions=[["2026-06-01", 2.0]])
    assert r["cls"] == "possible price-data error" and r["seam"]["ratio"] == 2.0
    assert r["line"].startswith(f"Possible price-data error: a one-day move of -50% on {PB.fd(IDX[200])} matches its split or bonus ratio")
    assert run(s, market(s, 0.0, 0.0, 0.0), ctx={})["cls"] != "possible price-data error"  # no action, not a year's first bar


def test_year_seam_and_real_crash():
    s = path(-0.10, hi=20)
    first = next(i for i in range(21, len(IDX)) if IDX[i].year != IDX[i - 1].year)
    s.iloc[:first] = s.iloc[:first] * 2
    assert run(s, market(s, 0.0, 0.0, 0.0))["cls"] == "possible price-data error"
    crash = path(-0.10)
    crash.iloc[250:] = crash.iloc[250:] * 0.85  # a 15% one-day fall is inside the band: never a data error
    assert run(crash, market(crash, 0.0, 0.0, 0.0), ctx={})["cls"] != "possible price-data error"


# ------------------------------------------------------------------ information only
def _levels():
    mom = FN._level("mom", [FN.it("P1", "Price stage", 0, "Downtrend", pts=[0, 15]), FN.it("P2", "Relative strength vs universe", 1, "40th",
                                                                                            pts=[6, 15])], 4, 40, "Downtrend")
    L = {k: FN._level(k, [FN.it(f"{k}1", "x", 2, "good")], 2, 70, "ok") for k in FN.LEVELS if k != "mom"}
    L["mom"] = mom | {"rs_pct": 0.4}
    L["val"] |= {"type": "Steady", "metric": "P/E", "mkey": "pe", "cheap": 1, "exp": 1}
    L["out"] |= {"researched": True, "nlive": 0}
    return L


def test_item_changes_no_score_tier_or_decision_input():
    L = _levels()
    before = copy.deepcopy(L)
    s = path(-0.30)
    res = run(s, market(s, 0.0, 0.0, 0.0), ctx={})
    PB.apply(L, res)
    pb = L["mom"]["items"][-1]
    assert pb["id"] == "PB" and pb["m"] is None and pb["v"] == res["line"] and pb["cls"] == "unexplained"
    assert pb["note"].startswith("Information only, not scored")
    assert {k: v for k, v in L["mom"].items() if k != "items"} == {k: v for k, v in before["mom"].items() if k != "items"}
    assert L["mom"]["items"][:-1] == before["mom"]["items"]
    assert FN.compact(L) == FN.compact(before) and FN.priority(L) == FN.priority(before) and FN.verdict(L) == FN.verdict(before)
    assert FN.statement("Watchlist", L) == FN.statement("Watchlist", before) and FN.rs_pct_of(L) == FN.rs_pct_of(before)
    assert FN.buy_gates({}, False, L, {}, TODAY) == FN.buy_gates({}, False, before, {}, TODAY)
    for mark in (0, 1, 2):
        assert FN._first(L["mom"]["items"], mark) is not pb
    L["mom"]["t"] = before["mom"]["t"] = 0  # a grey level: PB is not named as a data gap
    for k in ("surv", "qual"):
        L[k]["t"] = before[k]["t"] = 0
    assert FN.not_rated_reason(L, "Not enough data", None) == FN.not_rated_reason(before, "Not enough data", None)


# ------------------------------------------------------------------ research queue: no cap, good stocks first
def test_queue_has_no_cap_and_puts_good_stocks_first():
    res = {f"S{i}.NS": {"cls": "unexplained", "line": "Unexplained: x.", "window": ["2026-03-02", "2026-11-27"]} for i in range(9)}
    res["M.NS"] = {"cls": "market-driven"}
    res["R.NS"] = {"cls": "researched: market"}
    lv = {s: {"qual": {"t": 1 if s in ("S0.NS", "S3.NS", "S6.NS") else 3}, "surv": {"t": 1}} for s in res}
    lv["S3.NS"]["surv"]["out"] = True  # removed at Stability: not a good stock
    pr = {f"S{i}.NS": i for i in range(9)}
    out = PB.to_research(res, lv, pr)
    assert len(out) == 9 and [s for s, _ in out] == ["S6.NS", "S0.NS", "S8.NS", "S7.NS", "S5.NS", "S4.NS", "S3.NS", "S2.NS", "S1.NS"]
    assert [g for _, g in out] == [True, True] + [False] * 7
    assert PB.reason(res["S0.NS"], True).startswith("price broken with no visible cause (a good stock")


def test_feed_serves_price_breaks_after_rechecks_and_before_first_studies():
    now = datetime(2026, 11, 28, 9, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    items = [{"symbol": "F.NS", "task": "enrich", "pos": "first_study"},
             {"symbol": "B.NS", "task": "enrich", "pos": "price_break_other", "first_study": True, "reason": "price broken with no visible cause: x"},
             {"symbol": "A.NS", "task": "recheck", "pos": "price_break", "reason": "price broken with no visible cause (a good stock ...): x"},
             {"symbol": "C.NS", "task": "recheck", "pos": "stale"}]
    out, _ = NX.ladder({"date": "2026-11-28", "items": items}, {}, {"A.NS": {}, "C.NS": {}}, {}, lambda s: {"docs_checked": True, "readable_docs": 1, "documents": [{"url": "https://x/d.pdf"}]},
                       "catalyst", "2026-11-28", now)
    assert [x["symbol"] for x in out] == ["C.NS", "A.NS", "B.NS", "F.NS"]
    assert RQ.pos_group({"reason": "price broken with no visible cause: x"}) == "price_break_other"  # no "(a good stock" marker: the other group
    assert RQ.why_pos(items[2]).startswith("The price is broken and our data shows no cause, in a good stock")


# ------------------------------------------------------------------ research field validation
def test_verify_price_break():
    ok = lambda it, keys: None  # noqa: E731
    bad = lambda it, keys: "quote not found in source"  # noqa: E731
    pb = {"date": "2026-11-20", "cause": "sentiment", "why": "sector selling after a peer's fraud", "quote": "q", "source": "https://s"}
    assert PB.verify(pb, ok) == (pb, None)
    assert PB.verify(pb, bad) == (None, "quote not found in source")
    assert PB.verify(pb | {"cause": "guess"}, ok)[1].startswith("cause must be one of")
    unk = {"date": "2026-11-20", "cause": "still unknown", "why": "nothing filed or reported explains it"}
    assert PB.verify(unk, bad)[1] == "read must list the documents searched (urls)"
    assert PB.verify(unk | {"read": ["https://a"]}, bad)[0]["read"] == ["https://a"]
