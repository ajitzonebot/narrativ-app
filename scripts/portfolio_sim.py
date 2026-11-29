"""The monthly Top 10 as a portfolio, simulated with bt (https://github.com/pmorissette/bt, MIT): what would buying each
month's Top 10 and rebalancing every month have done, net of costs, against the Nifty 50?

    python scripts/portfolio_sim.py build --ohlc /path/to/data/study_cache/ohlc_winners.pkl  # month-end lists, current rules
    python scripts/portfolio_sim.py sim --prices /path/to/data/study_cache/prices_10y.pkl     # the simulation and report

Earlier period with delisted stocks (BENCHMARK.md "Earlier period"): `build` takes the same `--last / --fin / --extra*` options
as scripts/factor_report.py build plus `--lists`; `sim` takes `--extra-prices`, `--out` and `--universe-note`.

`build` replays the code rules at each month end (narrativ/replay.py `_score`, via scripts/factor_report.py
`replay_months`, the same run `factor_report.py build` makes, no look-ahead) and keeps, per month end, the candidates in
readiness order with industry, sector and market cap (for the Top 10 caps, portfolio.top10) and every scored stock. Writes
data/replay/portfolio_lists.json.gz. Downloads nothing: a stock missing from the price cache is left out.

`sim` builds target weights from those lists and runs bt (WeighTarget + Rebalance, commissions as a share of traded value):
  - Top N (5 / 10 / 20): the month's Top N, equal weight. Top 10 = portfolio.top10 (RULES.md P1-P3: candidates in readiness
    order, at most 2 per industry, 3 per sector, 6 small caps; fewer than 10 candidates: fewer names, still fully invested).
    Top 5 = the first 5 of the Top 10. Top 20 = the same caps doubled (4 / 6 / 12), a choice of this script.
  - All candidates, equal weight ("the gates" without "the ranking").
  - All scored stocks, equal weight (the universe the gates choose from).
  - Nifty 50 (^NSEI, price index, no dividends), bought once and held.
Equal weight: RULES.md sizes live Buys by conviction (High full, Medium half, Low a quarter), but the replay cannot rebuild
the conviction score (review, story and shareholding proofs), so every name gets the same weight.
Trades at the close `--lag` trading days after the month end (default 1: the list is known after the month-end close).
Each holding period runs from one rebalance to the next; the last month end's list is held only in a partial period
(reported apart, outside the stats). Prices: "Adj Close" (dividends reinvested) on the Nifty's trading days, forward-filled
over gaps (a stock that stops trading keeps its last price until the next rebalance).

Stats: CAGR, total return, annualised daily volatility, Sharpe (daily, risk-free `--rf`, default 6.5%), max drawdown (all
from ffn, bt's stats library), plus per holding period: hit rate vs the Nifty, worst period, and turnover (bt: the lesser
of buys and sells over NAV, one way, at each rebalance after the first). Writes data/replay/portfolio_sim.json and .md.
Research only: nothing in the pipeline or the app reads them.

Needs `pip install bt` (not in requirements.txt).
"""
import argparse
import gzip
import importlib.util
import json
import pickle
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LISTS = ROOT / "data/replay/portfolio_lists.json.gz"
OUT_JSON = ROOT / "data/replay/portfolio_sim.json"
BENCH = "^NSEI"
CAPITAL = 1e8


def log(*a):
    print(*a, flush=True)


# ---- build ------------------------------------------------------------------------------------------------------------
def build(ohlc: Path, first: str, workers: int | None, last: str | None = None, fin: str = "daily",
          extra: Path | None = None, extra_fin: Path | None = None, extra_meta: Path | None = None, lists: Path = LISTS) -> None:
    spec = importlib.util.spec_from_file_location("factor_report", ROOT / "scripts/factor_report.py")
    assert spec and spec.loader
    fr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fr)
    from narrativ import replay as RP
    res = fr.replay_months(ohlc, first, workers, last, fin, extra, extra_fin, extra_meta)
    out = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ohlc": ohlc.name, "fin": fin,
           "extra": extra.name if extra else None, "months": {}}
    for r in res:
        rows = r["rows"]
        ranked = RP._ranked(rows, RP.CUR, RP.BASE_W)
        out["months"][r["T"]] = {"ranked": [[s, rows[s]["i"], rows[s]["sec"], rows[s]["mc"]] for s in ranked],
                                 "top10": RP._pick(rows, RP.CUR, RP.BASE_W), "scored": sorted(rows)}
    lists.write_bytes(gzip.compress(json.dumps(out).encode()))
    log(f"[build] {len(out['months'])} month ends -> {lists.relative_to(ROOT)}")


# ---- lists ------------------------------------------------------------------------------------------------------------
def top_n(ranked: list, n: int) -> list[str]:
    """portfolio.top10's caps (RULES.md P2, P3) for a list of n: caps scale with n / 10 (Top 20: 4 per industry, 6 per sector,
    12 small caps). n <= 10 is the Top 10 cut to n."""
    from narrativ import portfolio as PF
    k = max(1, n // 10)
    out, ind, sec, small = [], {}, {}, 0
    for s, i_, sec_, mc in ranked:
        s_ = sec_ or f"stock:{s}"
        i = i_ or (f"sector:{sec_}" if sec_ else f"stock:{s}")
        is_small = (mc or 0) < PF.SMALL_CR
        if ind.get(i, 0) >= PF.MAX_IND * k or sec.get(s_, 0) >= PF.MAX_SEC * k or (is_small and small >= PF.MAX_SMALL * k):
            continue
        out.append(s)
        ind[i] = ind.get(i, 0) + 1
        sec[s_] = sec.get(s_, 0) + 1
        small += is_small
        if len(out) == max(n, 10):
            break
    return out[:n]


def selections(months: dict) -> dict[str, dict[str, list[str]]]:
    sel: dict[str, dict[str, list[str]]] = {"Top 5": {}, "Top 10": {}, "Top 20": {}, "All candidates": {}, "All scored": {}}
    for T, m in months.items():
        t10 = top_n(m["ranked"], 10)
        assert t10 == m["top10"], f"{T}: top_n(10) differs from portfolio.top10"
        sel["Top 5"][T], sel["Top 10"][T], sel["Top 20"][T] = t10[:5], t10, top_n(m["ranked"], 20)
        sel["All candidates"][T] = [r[0] for r in m["ranked"]]
        sel["All scored"][T] = m["scored"]
    return sel


# ---- sim --------------------------------------------------------------------------------------------------------------
def _prices(path: Path, syms: set[str], extra: Path | None = None) -> pd.DataFrame:
    """`extra`: a second store for symbols the first lacks (delisted stocks, scripts/delisted_history.py `prices`)."""
    store = pickle.loads(path.read_bytes())
    if extra:
        store = {**pickle.loads(extra.read_bytes()), **store}
    cal = pd.DatetimeIndex(store[BENCH].index).tz_localize(None)
    cols = {}
    for s in sorted(syms | {BENCH}):
        d = store.get(s)
        if d is None or not len(d):
            continue
        c = d["Adj Close"] if "Adj Close" in d.columns else d["Close"]
        c = c.astype("float64")
        c.index = pd.DatetimeIndex(c.index).tz_localize(None)
        cols[s] = c[~c.index.duplicated()]
    px = pd.DataFrame(cols).reindex(cal)
    return px.ffill()


def _trade_dates(months: list[str], cal: pd.DatetimeIndex, lag: int) -> dict[str, pd.Timestamp]:
    out = {}
    for T in months:
        i = cal.searchsorted(pd.Timestamp(T), side="right") - 1  # the month-end close
        if cal[i] != pd.Timestamp(T):
            raise ValueError(f"month end {T} not a trading day in the price calendar")
        if i + lag < len(cal):
            out[T] = cal[i + lag]
    return out


def _cost_fn(rate: float):
    return lambda q, p: abs(q) * p * rate


def run_bt(name: str, sel: dict[str, list[str]], px: pd.DataFrame, td: dict[str, pd.Timestamp], end: pd.Timestamp,
           cost: float) -> dict:
    """One bt backtest: equal weight in each month's list at its trade date, held to the next trade date, up to `end`."""
    import bt
    starts = [T for T in td if td[T] < end]
    names = sorted({s for T in starts for s in sel[T] if s in px.columns and pd.notna(px.at[td[T], s])})
    data = px.loc[td[starts[0]]:end, names]
    w = pd.DataFrame(0.0, index=[td[T] for T in starts], columns=names)
    missing, held = 0, {}
    for T in starts:
        ok = [s for s in sel[T] if s in data.columns and pd.notna(data.at[td[T], s])]
        missing += len(sel[T]) - len(ok)
        held[T] = ok
        if ok:
            w.loc[td[T], ok] = 1.0 / len(ok)
    strat = bt.Strategy(name, [bt.algos.WeighTarget(w), bt.algos.Rebalance()])
    test = bt.Backtest(strat, data, initial_capital=CAPITAL, commissions=_cost_fn(cost), integer_positions=False)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = bt.run(test)
    nav = res.prices[name]
    nav = nav[nav.index >= td[starts[0]]]
    to = test.turnover.reindex(w.index).fillna(0.0)
    return {"nav": nav, "turnover": to.iloc[1:], "held": held, "missing": missing, "starts": starts}


def _stats(nav: pd.Series, bench: pd.Series, periods: list[tuple[pd.Timestamp, pd.Timestamp]], rf: float) -> dict:
    import ffn
    ps = ffn.calc_stats(nav)
    ps.set_riskfree_rate(rf)
    pr = [(a, b, nav[b] / nav[a] - 1, bench[b] / bench[a] - 1) for a, b in periods]
    worst = min(pr, key=lambda x: x[2])
    return {"cagr_pct": round(100 * ps.cagr, 2), "total_return_pct": round(100 * ps.total_return, 2),
            "vol_pct": round(100 * ps.daily_vol, 2), "sharpe": round(ps.daily_sharpe, 2),
            "max_drawdown_pct": round(100 * ps.max_drawdown, 2),
            "hit_rate_vs_nifty_pct": round(100 * np.mean([p > b for _, _, p, b in pr]), 1),
            "months_beat_nifty": int(sum(p > b for _, _, p, b in pr)), "months": len(pr),
            "worst_month_pct": round(100 * worst[2], 2), "worst_month": f"{worst[0].date()} to {worst[1].date()}",
            "worst_month_nifty_pct": round(100 * worst[3], 2),
            "periods": [{"from": str(a.date()), "to": str(b.date()), "ret_pct": round(100 * p, 2), "nifty_pct": round(100 * b_, 2)}
                        for a, b, p, b_ in pr]}


def sim(prices: Path, lists: Path, cost: float, slippage: float, rf: float, lag: int, out: bool = True,
        extra_prices: Path | None = None, out_path: Path = OUT_JSON.with_suffix(""), universe_note: str | None = None) -> dict:
    months = json.loads(gzip.decompress(lists.read_bytes()))["months"]
    sel = selections(months)
    syms = {s for v in sel.values() for lst in v.values() for s in lst}
    px = _prices(prices, syms, extra_prices)
    cal = px.index
    td = _trade_dates(sorted(months), cal, lag)
    Ts = sorted(td)
    end = td[Ts[-1]]  # the last month end's trade date closes the last full holding period
    starts = Ts[:-1]
    periods = [(td[a], td[b]) for a, b in zip(starts, Ts[1:])]
    bench = px[BENCH].loc[td[starts[0]]:end]
    log(f"[sim] {len(starts)} rebalances {starts[0]} to {starts[-1]} (trade +{lag}d), stats to {end.date()}; "
        f"prices to {cal.max().date()}")
    res = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "prices": prices.name + (f" + {extra_prices.name}" if extra_prices else ""), "universe_note": universe_note,
           "lists": str(lists.relative_to(ROOT)), "lists_generated": json.loads(gzip.decompress(lists.read_bytes()))["generated"],
           "prices_last": str(cal.max().date()), "first_list": starts[0], "last_list": starts[-1],
           "first_trade": str(td[starts[0]].date()), "end": str(end.date()), "lag_days": lag, "rf_pct": 100 * rf,
           "cost_per_side_pct": 100 * cost, "slippage_per_side_pct": 100 * slippage, "names_per_month": {}, "main": {},
           "sensitivity": {}}
    for k, v in sel.items():
        n = [len(v[T]) for T in starts]
        res["names_per_month"][k] = {"min": min(n), "median": float(np.median(n)), "max": max(n)}

    def one(name: str, c: float, td_: dict = td, end_: pd.Timestamp = end, periods_: list = periods) -> dict:
        r = run_bt(name, sel[name], px, td_, end_, c)
        st = _stats(r["nav"], px[BENCH], periods_, rf)
        st["turnover_monthly_pct"] = round(100 * r["turnover"].mean(), 1)
        st["turnover_annual_pct"] = round(100 * 12 * r["turnover"].mean(), 0)
        st["names_without_price"] = r["missing"]
        return st

    base = cost + slippage
    for name in ("Top 10", "All candidates", "All scored"):
        res["main"][name] = one(name, base)
        log(f"[sim] {name}: {_line(res['main'][name])}")
    res["main"]["Nifty 50"] = _stats(bench / bench.iloc[0], px[BENCH], periods, rf)
    res["main"]["Nifty 50"].update({"turnover_monthly_pct": 0.0, "turnover_annual_pct": 0.0, "hit_rate_vs_nifty_pct": None,
                                    "months_beat_nifty": None})
    log(f"[sim] Nifty 50: {_line(res['main']['Nifty 50'])}")
    for c in (0.0, 0.002, 0.005):
        for name in ("Top 10", "All candidates"):
            st = one(name, c + slippage)
            res["sensitivity"][f"{name}, cost {100 * c:.1f}%"] = {k: v for k, v in st.items() if k != "periods"}
            log(f"[sim] {name} cost {c}: {_line(st)}")
    for name in ("Top 5", "Top 20"):
        st = one(name, base)
        res["sensitivity"][f"{name}, cost {100 * cost:.1f}%"] = {k: v for k, v in st.items() if k != "periods"}
        log(f"[sim] {name}: {_line(st)}")
    # trade at the month-end close itself (lag 0): same months, periods shifted one day earlier
    td0 = _trade_dates(sorted(months), cal, 0)
    p0 = [(td0[a], td0[b]) for a, b in zip(starts, Ts[1:])]
    for name in ("Top 10", "All candidates"):
        st = one(name, base, td0, td0[Ts[-1]], p0)
        res["sensitivity"][f"{name}, cost {100 * cost:.1f}%, trade at the month-end close"] = {k: v for k, v in st.items() if k != "periods"}
        log(f"[sim] {name} lag 0: {_line(st)}")
    # the last month end's list in its partial period (outside the stats)
    last = Ts[-1]
    t10 = [s for s in sel["Top 10"][last] if s in px.columns]
    a, b = td[last], cal.max()
    if b > a:
        r = float((px.loc[b, t10] / px.loc[a, t10] - 1).mean())
        res["partial_last"] = {"list": last, "from": str(a.date()), "to": str(b.date()), "top10_pct": round(100 * r, 2),
                               "nifty_pct": round(100 * (px.at[b, BENCH] / px.at[a, BENCH] - 1), 2), "names": len(t10),
                               "note": "equal weight, no costs, not in the stats above"}
    res["top10_lists"] = {T: sel["Top 10"][T] for T in Ts}
    if out:
        oj, om = out_path.with_name(out_path.name + ".json"), out_path.with_name(out_path.name + ".md")
        oj.write_text(json.dumps(res, indent=1))
        om.write_text(markdown(res))
        log(f"[sim] -> {oj.relative_to(ROOT)}, {om.relative_to(ROOT)}")
    return res


def _line(st: dict) -> str:
    return (f"CAGR {st['cagr_pct']}% total {st['total_return_pct']}% vol {st['vol_pct']}% Sharpe {st['sharpe']} "
            f"maxDD {st['max_drawdown_pct']}% hit {st.get('hit_rate_vs_nifty_pct')}% worst {st['worst_month_pct']}% "
            f"turnover {st.get('turnover_monthly_pct')}%/month")


def _row(name: str, st: dict) -> str:
    hit = "-" if st["months_beat_nifty"] is None else f"{st['months_beat_nifty']}/{st['months']} ({st['hit_rate_vs_nifty_pct']:.0f}%)"
    return (f"| {name} | {st['cagr_pct']:+.1f}% | {st['total_return_pct']:+.1f}% | {st['vol_pct']:.1f}% | {st['sharpe']:.2f} | "
            f"{st['max_drawdown_pct']:.1f}% | {hit} | "
            f"{st['worst_month_pct']:+.1f}% ({st['worst_month'][:7]}) | {st['turnover_monthly_pct']:.0f}% |")


def markdown(res: dict) -> str:
    head = ["| Portfolio | CAGR | Total return | Volatility | Sharpe | Max drawdown | Months beating Nifty | Worst month | "
            "Turnover / month |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    nm = res["names_per_month"]
    L = ["# The monthly Top 10 as a portfolio (bt)", "",
         f"Generated {res['generated'][:10]} by `scripts/portfolio_sim.py` (bt). Lists: `{res['lists']}` (narrativ/replay.py, "
         f"current code rules, no look-ahead, built {res['lists_generated'][:10]}). Prices: `{res['prices']}` (Yahoo Adj Close, "
         f"to {res['prices_last']}). Month-end lists {res['first_list']} to {res['last_list']}, each bought at the close "
         f"{res['lag_days']} trading day(s) after the month end and held to the next rebalance; stats from {res['first_trade']} "
         f"to {res['end']}. Equal weight. Costs {res['cost_per_side_pct']:.1f}% per side plus slippage "
         f"{res['slippage_per_side_pct']:.1f}% per side, on traded value. Sharpe: daily, risk-free {res['rf_pct']:.1f}%. "
         "Worst month: the worst holding period, labelled by the month it was bought. Turnover: one way (lesser of buys and sells "
         "over NAV) per rebalance, the first purchase excluded. Nifty 50: price "
         "index (no dividends), bought once, no costs. Research only.", "",
         f"Names per month: Top 10 {nm['Top 10']['min']}-{nm['Top 10']['max']} (median {nm['Top 10']['median']:.0f}), all "
         f"candidates {nm['All candidates']['min']}-{nm['All candidates']['max']} (median {nm['All candidates']['median']:.0f}), "
         f"all scored {nm['All scored']['min']}-{nm['All scored']['max']}.", "", "## Main run", ""] + head
    L += [_row(k, v) for k, v in res["main"].items()]
    L += ["", "## Sensitivity", ""] + head + [_row(k, v) for k, v in res["sensitivity"].items()]
    if res.get("partial_last"):
        p = res["partial_last"]
        L += ["", f"Partial month (not in the stats): the {p['list']} Top 10 from {p['from']} to {p['to']}: "
                  f"{p['top10_pct']:+.2f}% vs Nifty {p['nifty_pct']:+.2f}% (equal weight, no costs). The results depend on "
              "where the window ends."]
    L += ["", "## Month by month (main run)", "", "| Bought | Sold | Top 10 | All candidates | All scored | Nifty 50 |",
          "|---|---|---:|---:|---:|---:|"]
    m = res["main"]
    for i, p in enumerate(m["Top 10"]["periods"]):
        L.append(f"| {p['from']} | {p['to']} | {p['ret_pct']:+.2f}% | {m['All candidates']['periods'][i]['ret_pct']:+.2f}% | "
                 f"{m['All scored']['periods'][i]['ret_pct']:+.2f}% | {p['nifty_pct']:+.2f}% |")
    uni = res.get("universe_note") or ("today's listed stocks only (delisted stocks are missing: survivor bias, which flatters "
                                       "every equal-weight portfolio here, likely the all-scored universe most, since the gates "
                                       "screen for quality)")
    L += ["", f"Caveats: {uni}; one market phase of about two years; Yahoo prices, not exchange "
              "closes; costs are a flat share of traded value with no market-impact model (small caps in a list of 10 may cost "
              "more to trade); the replay rebuilds the code rules only, not Claude's review, so this is not the live Top 10; "
              "equal weight, not the live conviction sizing.", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--ohlc", type=Path, default=ROOT / "data/study_cache/ohlc_winners.pkl")
    b.add_argument("--first", default="2025-01-31", help="first month end (narrativ/replay.py START)")
    b.add_argument("--workers", type=int, default=None)
    b.add_argument("--last", default=None, help="last month end (default: the last month that is over)")
    b.add_argument("--fin", choices=("daily", "merged"), default="daily",
                   help="merged: add the history backfill (data/financials_hist) for month ends before 2025")
    b.add_argument("--extra", type=Path, default=None, help="OHLC store of stocks outside today's universe (delisted)")
    b.add_argument("--extra-fin", type=Path, default=None, help="their quarterly results, gzip JSON {symbol: record}")
    b.add_argument("--extra-meta", type=Path, default=None, help="their industry and sector, JSON {symbol: {i, sec}}")
    b.add_argument("--lists", type=Path, default=LISTS)
    s = sub.add_parser("sim")
    s.add_argument("--prices", type=Path, default=ROOT / "data/study_cache/prices_10y.pkl")
    s.add_argument("--lists", type=Path, default=LISTS)
    s.add_argument("--cost", type=float, default=0.002, help="transaction cost per side, share of traded value (0.002 = 0.2%%)")
    s.add_argument("--slippage", type=float, default=0.0, help="extra slippage per side, share of traded value")
    s.add_argument("--rf", type=float, default=0.065, help="risk-free rate for the Sharpe ratio (0.065 = 6.5%%)")
    s.add_argument("--lag", type=int, default=1, help="trading days from the month-end close to the trade")
    s.add_argument("--extra-prices", type=Path, default=None, help="price store for symbols missing from --prices (delisted)")
    s.add_argument("--out", type=Path, default=OUT_JSON.with_suffix(""), help="output path without extension (.json and .md)")
    s.add_argument("--universe-note", default=None, help="replaces the survivor-bias caveat in the .md")
    a = ap.parse_args()
    for k, v in vars(a).items():  # outputs are logged relative to the repo root
        if isinstance(v, Path):
            setattr(a, k, v.resolve())
    if a.cmd == "build":
        build(a.ohlc, a.first, a.workers, a.last, a.fin, a.extra, a.extra_fin, a.extra_meta, a.lists)
    else:
        sim(a.prices, a.lists, a.cost, a.slippage, a.rf, a.lag, extra_prices=a.extra_prices, out_path=a.out,
            universe_note=a.universe_note)


if __name__ == "__main__":
    main()
