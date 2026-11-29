"""Factor test of the replay scores with alphalens-reloaded: does a higher score at a month end mean a higher return after it?

    python scripts/factor_report.py build --ohlc data/study_cache/ohlc_winners.pkl   # scores table from the Yahoo OHLC cache
    python scripts/factor_report.py report --prices data/study_cache/prices_10y.pkl   # the report

Earlier period with delisted stocks (BENCHMARK.md "Earlier period"): `build --first 2022-11-01 --last 2024-12-31 --fin merged`
(the history backfill's older quarters) plus `--extra / --extra-fin / --extra-meta` from scripts/delisted_history.py, and
`report --extra-prices ... --out data/replay/2022_2024/factor_delisted`.

`build` replays the code rules at each month end (narrativ/replay.py `_score`, the same function the monthly replay runs)
and writes data/replay/scores.csv.gz with narrativ/replay.py `scores_table`. The monthly replay workflow writes the same
file from the exchange-close store, so in Actions only `report` is needed (`--prices data/source_cache/prices.pkl`).
`build` is for a local run with the Yahoo OHLC cache narrativ/benchmark.py keeps (data/study_cache/, never in git); it
downloads nothing: a stock missing from the cache is left out.

`report` reads the scores table and a price store (pickle: symbol -> daily DataFrame; "Adj Close" when present, else
"Close") and runs alphalens (get_clean_factor_and_forward_returns, factor_information_coefficient,
mean_return_by_quantile, compute_mean_returns_spread, quantile_turnover, factor_rank_autocorrelation) for:
  - priority: funnel.priority (`pr`) over every scored stock
  - priority, liquid: the same over stocks with turnover of Rs 1 crore a day or more
  - readiness blend: the Top 10 ranking blend (`blend`) over every scored stock
  - readiness rank: the readiness order among Buy candidates only (factor = minus the rank, so higher is better)
at 1, 3 and 6 months (21 / 63 / 126 trading days from the month-end close). Quintiles per month end; IC = Spearman rank
correlation of the score with the forward return across stocks, per month end. Writes data/replay/factor_report.json and
data/replay/factor_report.md. Research only: nothing in the pipeline or the app reads them.

Needs `pip install alphalens-reloaded` (not in requirements.txt).
"""
import argparse
import json
import pickle
import sys
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SCORES = ROOT / "data/replay/scores.csv.gz"
OUT_JSON = ROOT / "data/replay/factor_report.json"  # and .md beside it
HORIZONS = {"1m": 21, "3m": 63, "6m": 126}
SURVIVOR_NOTE = "today's listed stocks only (delisted stocks missing: survivor bias)"
Q = 5
MIN_SECTOR_NAMES = 20  # per-sector IC only for sectors with at least this many scored stocks per month end (median)


def log(*a):
    print(*a, flush=True)


# ---- build ------------------------------------------------------------------------------------------------------------
def replay_months(ohlc: Path, first: str, workers: int | None, last: str | None = None, fin: str = "daily",
                  extra: Path | None = None, extra_fin: Path | None = None, extra_meta: Path | None = None) -> list[dict]:
    """narrativ/replay.py `_score` at every month end from `first` to `last` (default: the last month that is over), on the
    Yahoo OHLC cache (also used by scripts/portfolio_sim.py).
    fin "daily": data/financials only (the daily store, quarters from about 2022-23). fin "merged": the daily store plus the
    history backfill (narrativ/histfin.merged, quarters from Mar 2019), for month ends before 2025.
    extra / extra_fin / extra_meta: stocks outside today's universe (delisted or otherwise gone; scripts/delisted_history.py):
    an OHLC store (symbol -> daily DataFrame), their quarterly results ({symbol: record}, gzip JSON) and their industry and
    sector ({symbol: {"i", "sec"}}, JSON). Today's universe wins for a symbol in both."""
    import gzip
    import os
    from multiprocessing import Pool

    from narrativ import config, histfin
    from narrativ import replay as RP
    os.chdir(ROOT)  # narrativ/filings.load and histfin.load read data/ relative to the working directory
    px = pickle.loads(ohlc.read_bytes())
    uni = json.loads((ROOT / "docs/data/picks.json").read_text())["picks"]
    cls = json.loads((ROOT / "data/classification.json").read_text())
    ue = json.loads((ROOT / "data/universe_exchange.json").read_text()).get("stocks", {})
    RP.META.update({r["s"]: {"i": r.get("i"), "sec": r.get("sec"), "b": (cls.get((ue.get(r["s"]) or [None])[0]) or {}).get("b")}
                    for r in uni})
    miss = 0
    for r in uni:
        s, f = r["s"], ROOT / f"data/financials/{r['s']}.json"
        if px.get(s) is not None and len(px[s]) and (f.exists() or (fin == "merged" and (ROOT / histfin._path(s)).exists())):
            RP.P[s] = px[s]
            RP.FIN[s] = histfin.merged(s) if fin == "merged" else json.loads(f.read_text())
        elif px.get(s) is None:
            miss += 1
    n_extra = 0
    if bool(extra) != bool(extra_fin):  # one without the other would silently drop the delisted stocks
        raise SystemExit("--extra and --extra-fin go together: pass both or neither")
    if extra and extra_fin:
        xp = pickle.loads(extra.read_bytes())
        xf = json.loads(gzip.decompress(extra_fin.read_bytes()))
        xm = json.loads(extra_meta.read_text()) if extra_meta else {}
        for s, rec in xf.items():
            if s in RP.P or xp.get(s) is None or not len(xp[s]) or not rec.get("quarters"):
                continue
            RP.P[s], RP.FIN[s] = xp[s], rec
            RP.META[s] = {"i": (xm.get(s) or {}).get("i"), "sec": (xm.get(s) or {}).get("sec"), "b": (xm.get(s) or {}).get("b")}
            n_extra += 1
    RP.P[config.BENCHMARK] = px[config.BENCHMARK]
    RP.SHP.update({s: v.get("hist") or [] for s, v in json.loads((ROOT / "data/shareholding.json").read_text()).items()})
    b = px[config.BENCHMARK]["Close"]
    b = b[b.index >= pd.Timestamp(first)]
    dates = [str(d.date()) for d in b.groupby(b.index.to_period("M")).apply(lambda x: x.index[-1])][:-1]  # last month not over
    if last:
        dates = [d for d in dates if d <= last]
    log(f"[build] {len(RP.P) - 1} stocks with prices and filings ({n_extra} from outside today's universe; {miss} universe "
        f"stocks not in the price cache), fundamentals {fin}, {len(dates)} month ends {dates[0]} to {dates[-1]}")
    t0 = time.time()
    with Pool(workers) as pool:
        res = pool.map(RP._score, dates)
    log(f"[build] replayed in {(time.time() - t0) / 60:.1f} min")
    return res


def build(ohlc: Path, first: str, workers: int | None, last: str | None = None, fin: str = "daily",
          extra: Path | None = None, extra_fin: Path | None = None, extra_meta: Path | None = None,
          out: Path = SCORES) -> None:
    from narrativ import replay as RP
    t0 = time.time()
    res = replay_months(ohlc, first, workers, last, fin, extra, extra_fin, extra_meta)
    df = pd.DataFrame(RP.scores_table(res))
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    log(f"[build] {len(df)} stock-months -> {out.relative_to(ROOT)} in {(time.time() - t0) / 60:.1f} min")


# ---- report -----------------------------------------------------------------------------------------------------------
def _prices(path: Path, syms: list[str], start: pd.Timestamp, extra: Path | None = None) -> tuple[pd.DataFrame, str]:
    """`extra`: a second store for symbols the first lacks (delisted stocks, scripts/delisted_history.py `prices`)."""
    store = pickle.loads(path.read_bytes())
    if extra:
        store = {**pickle.loads(extra.read_bytes()), **store}
    cols, used = {}, set()
    for s in syms:
        d = store.get(s)
        if d is None or not len(d):
            continue
        c = "Adj Close" if "Adj Close" in d.columns else "Close"
        used.add(c)
        cols[s] = d[c].astype("float64")
    px = pd.DataFrame(cols).sort_index()
    px = px[px.index >= start - pd.Timedelta(days=10)]
    px.index = pd.DatetimeIndex(px.index).tz_localize(None)
    return px, "/".join(sorted(used))


def _r(x, n=4):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), n)


def _one(al, factor: pd.Series, groups: pd.Series, prices: pd.DataFrame, n: int) -> tuple[dict, pd.DataFrame]:
    from scipy import stats
    perf = al.performance
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fd = al.utils.get_clean_factor_and_forward_returns(factor, prices, groupby=groups, quantiles=Q, periods=(n,),
                                                           max_loss=1.0)
    col = al.utils.get_forward_returns_columns(fd.columns)[0]
    ic = perf.factor_information_coefficient(fd)[col].dropna()
    t, p = stats.ttest_1samp(ic, 0.0) if len(ic) > 1 else (np.nan, np.nan)
    mq, se = perf.mean_return_by_quantile(fd, demeaned=False)
    mqd, _ = perf.mean_return_by_quantile(fd, demeaned=True)
    mqt, set_ = perf.mean_return_by_quantile(fd, by_date=True, demeaned=False)
    spread, _ = perf.compute_mean_returns_spread(mqt[col], Q, 1, set_[col])
    spread = spread.dropna()
    means = mq[col].reindex(range(1, Q + 1))
    mono = bool(np.all(np.diff(means.values) > 0))
    out = {
        "months": int(fd.index.get_level_values("date").nunique()), "stock_months": int(len(fd)),
        "first": str(fd.index.get_level_values("date").min().date()), "last": str(fd.index.get_level_values("date").max().date()),
        "ic": {"mean": _r(ic.mean()), "std": _r(ic.std()), "t_stat": _r(t, 2), "p_value": _r(p, 4),
               "hit_rate": _r((ic > 0).mean(), 3), "n": int(len(ic)), "by_month": {str(k.date()): _r(v) for k, v in ic.items()}},
        "quintiles": {str(q): {"mean_pct": _r(100 * means[q], 2), "se_pct": _r(100 * se[col].get(q), 2),
                               "vs_universe_pct": _r(100 * mqd[col].get(q), 2),
                               "n": int((fd["factor_quantile"] == q).sum())} for q in range(1, Q + 1)},
        "spread_q5_q1": {"mean_pct": _r(100 * spread.mean(), 2),
                         "t_stat": _r(spread.mean() / spread.std() * np.sqrt(len(spread)), 2) if len(spread) > 1 else None,
                         "months_positive": _r((spread > 0).mean(), 3), "n": int(len(spread))},
        "monotonic": mono,
        "quintile_rank_corr": _r(stats.spearmanr(range(1, Q + 1), means.values)[0], 2),
    }
    return out, fd


def _sector(al, fd: pd.DataFrame) -> dict:
    col = al.utils.get_forward_returns_columns(fd.columns)[0]
    g = al.performance.factor_information_coefficient(fd, by_group=True)[col]
    names = fd.groupby([fd.index.get_level_values("date"), "group"]).size().groupby(level="group").median()
    out = {}
    for sec, s in g.groupby(level="group"):
        s = s.dropna()
        if names.get(sec, 0) < MIN_SECTOR_NAMES or len(s) < 3:
            continue
        out[str(sec)] = {"ic_mean": _r(s.mean()), "hit_rate": _r((s > 0).mean(), 3), "months": int(len(s)),
                         "names_per_month": int(names[sec])}
    return dict(sorted(out.items(), key=lambda kv: -(kv[1]["ic_mean"] or 0)))


ANALYSES = {  # name -> (column, row filter, sign, description)
    "priority": ("pr", lambda d: d["pr"].notna(), 1, "funnel.priority (`pr`), every scored stock"),
    "priority, liquid": ("pr", lambda d: d["pr"].notna() & (d["liq1"] == 1), 1,
                         "funnel.priority, stocks with turnover >= Rs 1 crore a day"),
    "readiness blend": ("blend", lambda d: d["blend"].notna(), 1,
                        "Top 10 ranking blend (0.45 momentum pct + 0.15 near 52w high + 0.40 valuation score, +5 multibagger), every scored stock"),
    "readiness rank": ("rk", lambda d: d["cand"] == 1, -1, "readiness order among Buy candidates (factor = minus the rank)"),
}


def report(prices_path: Path, scores_path: Path, extra_prices: Path | None = None, out: Path = OUT_JSON.with_suffix(""),
           universe_note: str | None = None) -> dict:
    import alphalens as al
    out_json, out_md = out.with_name(out.name + ".json"), out.with_name(out.name + ".md")
    sc = pd.read_csv(scores_path)
    sc["date"] = pd.to_datetime(sc["date"])
    sc["sec"] = sc["sec"].fillna("Unknown")
    prices, pcol = _prices(prices_path, sorted(sc["s"].unique()), sc["date"].min(), extra_prices)
    sc = sc[sc["s"].isin(prices.columns) & sc["date"].isin(prices.index)]
    log(f"[report] {len(sc)} stock-months with prices, {sc['date'].nunique()} month ends, prices to {prices.index.max().date()}")
    res = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "scores": str(scores_path.relative_to(ROOT)),
           "prices": prices_path.name + (f" + {extra_prices.name}" if extra_prices else ""), "price_column": pcol,
           "prices_last": str(prices.index.max().date()), "horizons_trading_days": HORIZONS, "quantiles": Q,
           "universe_note": universe_note, "analyses": {}}
    for name, (col, filt, sign, desc) in ANALYSES.items():
        d = sc[filt(sc)]
        idx = pd.MultiIndex.from_arrays([d["date"], d["s"]], names=["date", "asset"])
        factor = pd.Series(sign * d[col].astype(float).values, index=idx)
        groups = pd.Series(d["sec"].values, index=idx)
        a = {"description": desc, "horizons": {}}
        fd1 = None
        for h, n in HORIZONS.items():
            try:
                a["horizons"][h], fd = _one(al, factor, groups, prices, n)
            except Exception as e:  # noqa: BLE001  (too few months with forward prices, or too few names to bin)
                a["horizons"][h] = {"error": str(e)[:200]}
                continue
            if h == "1m":
                fd1 = fd
            if name == "priority":
                a["horizons"][h]["by_sector"] = _sector(al, fd)
        if fd1 is not None:  # turnover on the month-end grid (period 1 = from one month end to the next)
            perf = al.performance
            a["turnover"] = {f"q{q}_mean": _r(perf.quantile_turnover(fd1["factor_quantile"], q, period=1).mean(), 3) for q in (1, Q)}
            a["turnover"]["rank_autocorrelation_mean"] = _r(perf.factor_rank_autocorrelation(fd1, period=1).mean(), 3)
        res["analyses"][name] = a
        for h, v in a["horizons"].items():
            if "ic" in v:
                log(f"[report] {name} {h}: IC {v['ic']['mean']} t {v['ic']['t_stat']} hit {v['ic']['hit_rate']} (n {v['ic']['n']}), "
                    f"Q1..Q5 {[v['quintiles'][str(q)]['mean_pct'] for q in range(1, Q + 1)]}, spread {v['spread_q5_q1']['mean_pct']}")
    out_json.write_text(json.dumps(res, indent=1))
    out_md.write_text(markdown(res))
    log(f"[report] -> {out_json.relative_to(ROOT)}, {out_md.relative_to(ROOT)}")
    return res


def markdown(res: dict) -> str:
    L = ["# Factor report: do the replay scores separate future winners?", "",
         f"Generated {res['generated'][:10]} by `scripts/factor_report.py` (alphalens-reloaded). Scores: `{res['scores']}` "
         f"(narrativ/replay.py, code rules only, no look-ahead). Prices: `{res['prices']}` ({res['price_column']}, to "
         f"{res['prices_last']}). Forward returns from the month-end close over 21 / 63 / 126 trading days. Quintile 1 = lowest "
         "score. IC = Spearman correlation of score and forward return across stocks, per month end; t-stat is a one-sample "
         "t-test of the monthly ICs against 0. Q1-Q5 = mean forward return of all stock-months in the quintile; Q5-Q1 = the "
         "average over month ends of that month's top-minus-bottom quintile return. Research only.", "",
         f"Caveats: {res.get('universe_note') or SURVIVOR_NOTE}; "
         "one short sample period; costs and "
         "slippage ignored; 3m and 6m windows overlap month to month (consecutive 6m windows share 5 of their 6 months), "
         "so their t-stats overstate the evidence; alphalens drops "
         "forward returns more than 20 standard deviations from the mean (its default).", ""]
    for name, a in res["analyses"].items():
        L += [f"## {name}", "", a["description"], "",
              "| Horizon | Months | Stock-months | IC mean | IC t | IC hit rate | Q1 | Q2 | Q3 | Q4 | Q5 | Q5-Q1 | Q5>Q1 months | Monotonic |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        for h, v in a["horizons"].items():
            if "ic" not in v:
                L.append(f"| {h} | {v.get('error', '')} |" + " |" * 12)
                continue
            qs = " | ".join(f"{v['quintiles'][str(q)]['mean_pct']:+.2f}%" for q in range(1, Q + 1))
            sp = v["spread_q5_q1"]
            L.append(f"| {h} | {v['months']} | {v['stock_months']:,} | {v['ic']['mean']:+.4f} | {v['ic']['t_stat']} | "
                     f"{100 * v['ic']['hit_rate']:.0f}% | {qs} | {sp['mean_pct']:+.2f}% | {100 * sp['months_positive']:.0f}% | "
                     f"{'yes' if v['monotonic'] else 'no'} |")
        if a.get("turnover"):
            t = a["turnover"]
            L += ["", f"Turnover, month to month: top quintile {100 * t[f'q{Q}_mean']:.0f}% new names, bottom quintile "
                      f"{100 * t['q1_mean']:.0f}%; factor rank autocorrelation {t['rank_autocorrelation_mean']}."]
        sec = (a["horizons"].get("6m") or {}).get("by_sector") or (a["horizons"].get("3m") or {}).get("by_sector")
        if sec:
            h = "6m" if (a["horizons"].get("6m") or {}).get("by_sector") else "3m"
            L += ["", f"By sector ({h} IC, sectors with {MIN_SECTOR_NAMES}+ scored stocks per month end):", "",
                  "| Sector | IC mean | Hit rate | Months | Stocks per month |", "|---|---:|---:|---:|---:|"]
            L += [f"| {s} | {v['ic_mean']:+.4f} | {100 * v['hit_rate']:.0f}% | {v['months']} | {v['names_per_month']} |" for s, v in sec.items()]
        L.append("")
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
    b.add_argument("--out", type=Path, default=SCORES)
    r = sub.add_parser("report")
    r.add_argument("--prices", type=Path, default=ROOT / "data/source_cache/prices.pkl")
    r.add_argument("--scores", type=Path, default=SCORES)
    r.add_argument("--extra-prices", type=Path, default=None, help="price store for symbols missing from --prices (delisted)")
    r.add_argument("--out", type=Path, default=OUT_JSON.with_suffix(""), help="output path without extension (.json and .md)")
    r.add_argument("--universe-note", default=None, help="replaces the survivor-bias caveat in the .md")
    a = ap.parse_args()
    for k, v in vars(a).items():  # outputs are logged relative to the repo root
        if isinstance(v, Path):
            setattr(a, k, v.resolve())
    if a.cmd == "build":
        build(a.ohlc, a.first, a.workers, a.last, a.fin, a.extra, a.extra_fin, a.extra_meta, a.out)
    else:
        report(a.prices, a.scores, a.extra_prices, a.out, a.universe_note)


if __name__ == "__main__":
    main()
