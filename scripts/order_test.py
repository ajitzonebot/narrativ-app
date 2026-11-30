"""Top 10 order test (BENCHMARK.md "Top 10 order test", owner 30 Nov 2026): the Buy gates fix each month's candidates;
which order of those candidates, if any, picks a better Top 10 than holding all of them?

    python scripts/order_test.py build --ohlc .../ohlc_winners_fixed.pkl --check data/replay/2022_2024/recheck_2025_2026_lists.json.gz \
        --out data/replay/order_test/cands_2025_2026.json.gz
    python scripts/order_test.py sim --cands data/replay/order_test/cands_2025_2026.json.gz --prices .../prices_10y_fixed.pkl \
        --out data/replay/order_test/result_2025_2026
    python scripts/order_test.py report   # both periods -> data/replay/order_test/order_test.md

`build` runs the same month-end replay as scripts/portfolio_sim.py build (scripts/factor_report.py `replay_months`, same
`--first / --last / --fin / --extra*` options) and keeps, per month end, every candidate with the scores an order can use:
the seven level scores and tiers, entry-setup tier, readiness blend, readiness rank, priority and the conviction points code
can rebuild. `--check` compares the candidates and the current Top 10 with an earlier lists file and stops on any
difference (the candidates are fixed; only the order changes).

`sim` builds each pre-registered order (ORDERS), cuts it to a Top 10 with the RULES.md P1-P3 caps
(scripts/portfolio_sim.py `top_n`), and compounds it like scripts/portfolio_sim.py: equal weight, bought at the close
`--lag` trading days after the month end, held to the next rebalance, Adj Close, a cost per side on traded value. It also
draws `--draws` random orders (same caps) and checks every named order against bt (`run_bt`). Writes `<out>.json`.
`report` reads both periods' results, applies the winner criteria and writes order_test.md (and .json).

Research only: nothing in the pipeline or the app reads these files. Needs `pip install bt` (not in requirements.txt).
"""
import argparse
import gzip
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT_DIR = ROOT / "data/replay/order_test"
LEVELS = ["surv", "qual", "val", "mgmt", "mom", "disc", "out"]
COLS = ["s", "i", "sec", "mc", "rk", "setup", "blend", "pr", "cvp"] + [f"s_{k}" for k in LEVELS] + [f"t_{k}" for k in LEVELS]
PERIODS = {"2022_2024": "Dec 2022 - Feb 2025, delisted included", "2025_2026": "Feb 2025 - Nov 2026"}


def log(*a):
    print(*a, flush=True)


def _mod(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PS = _mod("portfolio_sim")


# ---- build ------------------------------------------------------------------------------------------------------------
def build(ohlc: Path, first: str, workers: int | None, last: str | None, fin: str, extra: Path | None,
          extra_fin: Path | None, extra_meta: Path | None, check: Path | None, out: Path) -> None:
    from narrativ import replay as RP
    fr = _mod("factor_report")
    res = fr.replay_months(ohlc, first, workers, last, fin, extra, extra_fin, extra_meta)
    ref = json.loads(gzip.decompress(check.read_bytes()))["months"] if check else None
    months = {}
    for r in res:
        rows, T = r["rows"], r["T"]
        ranked = RP._ranked(rows, RP.CUR, RP.BASE_W)
        top10 = RP._pick(rows, RP.CUR, RP.BASE_W)
        if ref is not None:
            want = ref.get(T)
            if want is None or [x[0] for x in want["ranked"]] != ranked or want["top10"] != top10:
                raise SystemExit(f"[build] {T}: candidates or Top 10 differ from {check.name}; the order test needs the same lists")
        cands = []
        for n, s in enumerate(ranked):
            w = rows[s]
            cands.append([s, w["i"], w["sec"], w["mc"], n + 1, w["setup"], round(RP._blend(w, RP.BASE_W), 2), w["pr"], w["cvp"]]
                         + [w["_s"].get(k) for k in LEVELS] + [w["_t"].get(k) for k in LEVELS])
        months[T] = {"scored": len(rows), "top10": top10, "cands": cands}
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ohlc": ohlc.name, "fin": fin,
            "extra": extra.name if extra else None, "checked_against": check.name if check else None, "cols": COLS}
    out.write_bytes(gzip.compress(json.dumps({**meta, "months": months}).encode()))
    log(f"[build] {len(months)} month ends, {sum(len(m['cands']) for m in months.values())} candidate-months"
        f"{' (same lists as ' + check.name + ')' if check else ''} -> {out.relative_to(ROOT)}")


# ---- orders -----------------------------------------------------------------------------------------------------------
def _pct(x: pd.Series, valid: pd.Series | None = None) -> pd.Series:
    """Percentile rank among the month's candidates, higher = better; missing (or not valid) = 0.5."""
    v = x.where(valid) if valid is not None else x
    return v.rank(pct=True).fillna(0.5)


def _lvl(df: pd.DataFrame, k: str) -> pd.Series:
    """A level's percentile: its score `s` when the level has a tier (tier 0 = "Not enough data": missing)."""
    return _pct(df[f"s_{k}"].astype(float), df[f"t_{k}"].fillna(0) != 0)


ORDERS = {  # name -> value (higher first) from the month's candidate frame. Pre-registered in BENCHMARK.md.
    "Current readiness order": lambda d: -d["rk"].astype(float),
    "Quality": lambda d: _lvl(d, "qual"),
    "Valuation": lambda d: _lvl(d, "val"),
    "Momentum": lambda d: _lvl(d, "mom"),
    "Entry-setup tier": lambda d: -d["setup"].astype(float),
    "Outlook": lambda d: _lvl(d, "out"),
    "Discovery": lambda d: _lvl(d, "disc"),
    "Stability": lambda d: _lvl(d, "surv"),
    "Management": lambda d: _lvl(d, "mgmt"),
    "Quality + valuation": lambda d: (_lvl(d, "qual") + _lvl(d, "val")) / 2,
    "Quality + momentum": lambda d: (_lvl(d, "qual") + _lvl(d, "mom")) / 2,
    "Valuation + momentum": lambda d: (_lvl(d, "val") + _lvl(d, "mom")) / 2,
    "Quality + valuation + momentum": lambda d: (_lvl(d, "qual") + _lvl(d, "val") + _lvl(d, "mom")) / 3,
    "All seven levels": lambda d: sum(_lvl(d, k) for k in LEVELS) / len(LEVELS),
    "Priority": lambda d: _pct(d["pr"].astype(float)),
    "Conviction (code part)": lambda d: _pct(d["cvp"].astype(float)),
    "Readiness blend without setup tier": lambda d: _pct(d["blend"].astype(float)),
}
# Post hoc (not pre-registered, never a winner): Outlook and Management sit at tier 0 for every candidate in the replay (no
# research), so the pre-registered rule counts them as missing; these use their raw score anyway.
POSTHOC = {
    "Outlook, raw score (post hoc)": lambda d: _pct(d["s_out"].astype(float)),
    "Management, raw score (post hoc)": lambda d: _pct(d["s_mgmt"].astype(float)),
}
SINGLE = {"Quality": "qual", "Valuation": "val", "Momentum": "mom", "Outlook": "out", "Discovery": "disc", "Stability": "surv",
          "Management": "mgmt"}


def _frame(m: dict) -> pd.DataFrame:
    return pd.DataFrame(m["cands"], columns=COLS)


def _tiebreak(T: str, n: int, k: int = 0) -> np.ndarray:
    """One fixed random order per month (seeded by the date), shared by every order. k > 0: another tie-break draw (the post
    hoc tie-break sensitivity); k = 0 is the pre-registered one."""
    return np.random.default_rng(int(T.replace("-", "")) + k * 10**8).permutation(n)


def ordered(T: str, df: pd.DataFrame, fn, k: int = 0, v: np.ndarray | None = None) -> list[list]:
    v = fn(df).to_numpy(dtype=float) if v is None else v
    tb = _tiebreak(T, len(df), k)
    idx = sorted(range(len(df)), key=lambda j: (-v[j], tb[j]))
    return [[df.at[j, "s"], df.at[j, "i"], df.at[j, "sec"], df.at[j, "mc"]] for j in idx]


def coverage(months: dict) -> dict:
    """Share of candidate-months with a usable score per single level (missing or tier 0 = not usable)."""
    out = {}
    for name, k in SINGLE.items():
        ok = tot = 0
        for m in months.values():
            df = _frame(m)
            ok += int(((df[f"t_{k}"].fillna(0) != 0) & df[f"s_{k}"].notna()).sum())
            tot += len(df)
        out[name] = round(ok / tot, 3) if tot else None
    return out


# ---- engine -----------------------------------------------------------------------------------------------------------
class Book:
    """Period returns of every stock between consecutive trade dates, and the daily price path for NAVs."""

    def __init__(self, px: pd.DataFrame, td: dict, starts: list[str], Ts: list[str]):
        self.px, self.td, self.starts = px, td, starts
        self.nxt = dict(zip(starts, Ts[1:]))
        self.ret = {}
        for T in starts:
            a, b = px.loc[td[T]], px.loc[td[self.nxt[T]]]
            self.ret[T] = (b / a - 1).dropna().to_dict()

    def run(self, sel: dict[str, list[str]], cost: float, daily: bool = False) -> dict:
        """Equal weight in each month's list at its trade date (names without a price that day left out, as run_bt), held to
        the next trade date. Cost = `cost` x traded value (target vs drifted holdings); turnover as bt: the lesser of buys
        and sells over NAV, one way, rebalances after the first."""
        V, hold, pr, to, held, paths = 1.0, {}, [], [], {}, []
        for k, T in enumerate(self.starts):
            names = [s for s in sel[T] if s in self.ret[T]]
            held[T] = names
            tgt = {s: V / len(names) for s in names} if names else {}
            keys = set(tgt) | set(hold)
            buys = sum(max(tgt.get(s, 0) - hold.get(s, 0), 0) for s in keys)
            sells = sum(max(hold.get(s, 0) - tgt.get(s, 0), 0) for s in keys)
            if k:
                to.append(min(buys, sells) / V)
            V0 = V
            V = V - cost * (buys + sells)
            hold = {s: V / len(names) * (1 + self.ret[T][s]) for s in names} if names else {}
            if daily:
                a, b = self.td[T], self.td[self.nxt[T]]
                seg = self.px.loc[a:b, names]
                path = (seg / seg.iloc[0]).mean(axis=1) * V if names else pd.Series(V, index=self.px.loc[a:b].index)
                path.iloc[0] = V0  # the NAV on the trade date before costs, as bt marks it
                paths.append(path if not paths else path.iloc[1:])
            Vn = sum(hold.values()) if names else V
            pr.append(Vn / V0 - 1)
            V = Vn
        out = {"total": V - 1, "periods": pr, "turnover": to, "held": held}
        if daily:
            out["nav"] = pd.concat(paths)
        return out


def _summary(r: dict, base: dict, bench: pd.Series, periods: list, rf: float) -> dict:
    st = PS._stats(r["nav"], bench, periods, rf)
    ahead = [a > b for a, b in zip(r["periods"], base["periods"])]
    diff = np.array(r["periods"]) - np.array(base["periods"])
    return {"cagr_pct": st["cagr_pct"], "total_pct": round(100 * r["total"], 2), "vol_pct": st["vol_pct"], "sharpe": st["sharpe"],
            "max_drawdown_pct": st["max_drawdown_pct"], "worst_month_pct": st["worst_month_pct"], "worst_month": st["worst_month"][:7],
            "turnover_monthly_pct": round(100 * float(np.mean(r["turnover"])), 1) if r["turnover"] else 0.0,
            "months_ahead_of_candidates": int(sum(ahead)), "months": len(ahead),
            "mean_monthly_vs_candidates_pct": round(100 * float(diff.mean()), 2),
            "t_vs_candidates": round(float(diff.mean() / diff.std(ddof=1) * np.sqrt(len(diff))), 2) if diff.std(ddof=1) > 0 else None,
            "periods_pct": [round(100 * x, 2) for x in r["periods"]]}


def sim(cands: Path, prices: Path, extra_prices: Path | None, cost: float, cost_hi: float, rf: float, lag: int, draws: int,
        out: Path, bt_check: bool = True, tb_draws: int = 200) -> dict:
    data = json.loads(gzip.decompress(cands.read_bytes()))
    months = data["months"]
    Ts = sorted(months)
    syms = {c[0] for m in months.values() for c in m["cands"]}
    px = PS._prices(prices, syms, extra_prices)
    td = PS._trade_dates(Ts, px.index, lag)
    starts = Ts[:-1]
    end = td[Ts[-1]]
    periods = [(td[a], td[b]) for a, b in zip(starts, Ts[1:])]
    bench = px[PS.BENCH]
    book = Book(px, td, starts, Ts)
    frames = {T: _frame(months[T]) for T in starts}
    log(f"[sim] {cands.name}: {len(starts)} periods {td[starts[0]].date()} to {end.date()}, candidates "
        f"{min(len(f) for f in frames.values())}-{max(len(f) for f in frames.values())} a month")
    allc = {T: list(frames[T]["s"]) for T in starts}
    base = {c: book.run(allc, c, daily=True) for c in (cost, cost_hi)}
    res = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cands": str(cands.relative_to(ROOT)),
           "cands_generated": data["generated"], "prices": prices.name + (f" + {extra_prices.name}" if extra_prices else ""),
           "first_list": starts[0], "last_list": starts[-1], "first_trade": str(td[starts[0]].date()), "end": str(end.date()),
           "lag_days": lag, "cost_pct": 100 * cost, "cost_hi_pct": 100 * cost_hi, "draws": draws,
           "candidates_per_month": {"min": int(min(len(f) for f in frames.values())),
                                    "median": float(np.median([len(f) for f in frames.values()])),
                                    "max": int(max(len(f) for f in frames.values()))},
           "coverage": coverage({T: months[T] for T in starts}), "orders": {}, "top5_top20": {}, "bt_check": {}}
    res["all_candidates"] = {"cost": _summary(base[cost], base[cost], bench, periods, rf),
                             "cost_hi": _summary(base[cost_hi], base[cost_hi], bench, periods, rf)}
    # current Top 10 must match the stored one (portfolio.top10)
    for T in starts:
        t10 = PS.top_n(ordered(T, frames[T], ORDERS["Current readiness order"]), 10)
        assert t10 == months[T]["top10"], f"{T}: current order's Top 10 differs from portfolio.top10"
    # random draws
    rnd_tot, rnd_hi, rnd_ahead = [], [], []
    for d in range(draws):
        rng = np.random.default_rng(d)
        sel = {}
        for T in starts:
            f = frames[T]
            p = rng.permutation(len(f))
            sel[T] = PS.top_n([[f.at[j, "s"], f.at[j, "i"], f.at[j, "sec"], f.at[j, "mc"]] for j in p], 10)
        r = book.run(sel, cost)
        rnd_tot.append(r["total"])
        rnd_ahead.append(sum(a > b for a, b in zip(r["periods"], base[cost]["periods"])))
        rnd_hi.append(book.run(sel, cost_hi)["total"])
    rnd_tot_a = np.array(rnd_tot)
    res["random"] = {"total_pct": {q: round(100 * float(np.percentile(rnd_tot_a, q)), 2) for q in (5, 25, 50, 75, 95)},
                     "total_hi_pct": {q: round(100 * float(np.percentile(rnd_hi, q)), 2) for q in (5, 50, 95)},
                     "share_beating_candidates": round(float(np.mean(rnd_tot_a > base[cost]["total"])), 3),
                     "months_ahead": {q: float(np.percentile(rnd_ahead, q)) for q in (5, 50, 95)}}
    log(f"[sim] random ({draws}): total median {res['random']['total_pct'][50]}%, 5-95% {res['random']['total_pct'][5]}% to "
        f"{res['random']['total_pct'][95]}%; all candidates {100 * base[cost]['total']:.2f}%")
    sels = {}
    res["tiebreak"] = {}
    for name, fn in {**ORDERS, **POSTHOC}.items():
        ords = {T: ordered(T, frames[T], fn) for T in starts}
        sel = {T: PS.top_n(ords[T], 10) for T in starts}
        sels[name] = (ords, sel)
        r = book.run(sel, cost, daily=True)
        rh = book.run(sel, cost_hi, daily=True)
        s = _summary(r, base[cost], bench, periods, rf)
        s["total_hi_pct"] = round(100 * rh["total"], 2)
        s["months_ahead_hi"] = int(sum(a > b for a, b in zip(rh["periods"], base[cost_hi]["periods"])))
        s["random_pctile"] = round(100 * float(np.mean(rnd_tot_a < r["total"])), 1)
        s["names_per_month"] = round(float(np.mean([len(v) for v in r["held"].values()])), 1)
        res["orders"][name] = s
        log(f"[sim] {name}: total {s['total_pct']}% (0.5%: {s['total_hi_pct']}%), ahead {s['months_ahead_of_candidates']}/"
            f"{s['months']}, random pctile {s['random_pctile']}, turnover {s['turnover_monthly_pct']}%")
        # post hoc: the same order with `tb_draws` other tie-break draws (ties decide most of a coarse score's order)
        vals = {T: fn(frames[T]).to_numpy(dtype=float) for T in starts}
        tt = np.array([book.run({T: PS.top_n(ordered(T, frames[T], fn, k, vals[T]), 10) for T in starts}, cost)["total"]
                       for k in range(1, tb_draws + 1)]) if tb_draws else np.array([])
        if len(tt):
            rp = np.array([100 * np.mean(rnd_tot_a < x) for x in tt])
            res["tiebreak"][name] = {"draws": int(len(tt)),
                                     "total_pct": {q: round(100 * float(np.percentile(tt, q)), 2) for q in (5, 50, 95)},
                                     "random_pctile": {q: round(float(np.percentile(rp, q)), 1) for q in (5, 50, 95)},
                                     "share_beating_candidates": round(float(np.mean(tt > base[cost]["total"])), 3),
                                     "share_ge_95": round(float(np.mean(rp >= 95)), 3)}
        if bt_check:
            b = PS.run_bt(name, sel, px, td, end, cost)
            res["bt_check"][name] = round(100 * (float(b["nav"].iloc[-1] / b["nav"].iloc[0]) - 1) - s["total_pct"], 3)
    if bt_check:
        b = PS.run_bt("All candidates", allc, px, td, end, cost)
        res["bt_check"]["All candidates"] = round(100 * (float(b["nav"].iloc[-1] / b["nav"].iloc[0]) - 1)
                                                  - res["all_candidates"]["cost"]["total_pct"], 3)
        log(f"[sim] bt check: largest difference {max(abs(v) for v in res['bt_check'].values()):.3f} points")
    out.parent.mkdir(parents=True, exist_ok=True)
    # Top 5 / Top 20 for every order (the report picks the best two after both periods are in)
    for name, (ords, sel) in sels.items():
        t5 = {T: sel[T][:5] for T in starts}
        t20 = {T: PS.top_n(ords[T], 20) for T in starts}
        res["top5_top20"][name] = {k: _summary(book.run(v, cost, daily=True), base[cost], bench, periods, rf)
                                   for k, v in (("Top 5", t5), ("Top 20", t20))}
    res["top10_lists"] = {name: sel for name, (_, sel) in sels.items()}
    js = out.with_name(out.name + ".json")
    js.write_text(json.dumps(res, indent=0, default=str))
    log(f"[sim] -> {js.relative_to(ROOT)}")
    return res


# ---- report -----------------------------------------------------------------------------------------------------------
def verdict(a: dict, b: dict) -> dict:
    """Winner criteria (BENCHMARK.md, pre-registered), for every order in both periods."""
    out = {}
    for name in a["orders"]:
        crit = {}
        for key, r in (("A", a), ("B", b)):
            o, c = r["orders"][name], r["all_candidates"]
            crit[key] = {"beats_candidates": o["total_pct"] > c["cost"]["total_pct"],
                         "beats_at_hi_cost": o["total_hi_pct"] > c["cost_hi"]["total_pct"],
                         "more_than_half_months": o["months_ahead_of_candidates"] > o["months"] / 2,
                         "beats_95pct_random": o["random_pctile"] >= 95}
        k = SINGLE.get(name)
        testable = all((r["coverage"].get(name) or 0) > 0.5 for r in (a, b)) if k else name not in POSTHOC
        out[name] = {"criteria": crit, "testable": testable, "post_hoc": name in POSTHOC,
                     "winner": testable and all(all(v.values()) for v in crit.values()),
                     "min_random_pctile": min(a["orders"][name]["random_pctile"], b["orders"][name]["random_pctile"])}
    return out


def _cell(o: dict, c: dict) -> list[str]:
    return [f"{o['total_pct']:+.1f}%", f"{o['total_hi_pct']:+.1f}%", f"{o['months_ahead_of_candidates']}/{o['months']}",
            f"{o['mean_monthly_vs_candidates_pct']:+.2f} ({o['t_vs_candidates']})", f"{o['random_pctile']:.0f}",
            f"{o['turnover_monthly_pct']:.0f}%", f"{o['max_drawdown_pct']:.1f}%", f"{o['worst_month_pct']:+.1f}% ({o['worst_month']})"]


def report(paths: dict[str, Path], out: Path) -> dict:
    R = {k: json.loads(p.with_name(p.name + ".json").read_text()) for k, p in paths.items()}
    a, b = R["2022_2024"], R["2025_2026"]
    v = verdict(a, b)
    best = sorted([n for n in v if v[n]["testable"]], key=lambda n: (-v[n]["min_random_pctile"], n))[:2]
    head = ["| Order | Total | Total at 0.5% | Months ahead of candidates | Mean monthly vs candidates, pts (t) | Random percentile | "
            "Turnover / month | Max drawdown | Worst month |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    L = ["# Top 10 order test", "", f"Generated {datetime.now(timezone.utc).date()} by `scripts/order_test.py`. Pre-registered "
         "design: BENCHMARK.md \"Top 10 order test\". Candidates fixed per month (current code rules); only the order changes. "
         "Top 10 with the RULES.md P1-P3 caps, equal weight, bought one trading day after the month end, held a month, "
         "Yahoo Adj Close with the repaired seams, 0.2% per side (0.5% where stated). Random percentile: share of 1,000 random "
         "orders (same caps) with a lower total. Research only.", ""]
    for key, r in (("2022_2024", a), ("2025_2026", b)):
        c, ra = r["all_candidates"], r["random"]
        L += [f"## {PERIODS[key]}", "",
              f"Lists {r['first_list']} to {r['last_list']}, held {r['first_trade']} to {r['end']}; candidates "
              f"{r['candidates_per_month']['min']}-{r['candidates_per_month']['max']} a month (median "
              f"{r['candidates_per_month']['median']:.0f}). All candidates: {c['cost']['total_pct']:+.1f}% "
              f"({c['cost_hi']['total_pct']:+.1f}% at 0.5%), turnover {c['cost']['turnover_monthly_pct']:.0f}% a month, max "
              f"drawdown {c['cost']['max_drawdown_pct']:.1f}%, worst month {c['cost']['worst_month_pct']:+.1f}% "
              f"({c['cost']['worst_month']}). Random orders: median {ra['total_pct']['50']:+.1f}%, 5th-95th percentile "
              f"{ra['total_pct']['5']:+.1f}% to {ra['total_pct']['95']:+.1f}%; {100 * ra['share_beating_candidates']:.0f}% of "
              f"draws beat all candidates. Score coverage (share of candidate-months with a usable score): "
              + ", ".join(f"{k} {100 * x:.0f}%" for k, x in r["coverage"].items()) + ".", ""] + head
        L += [f"| {n} | " + " | ".join(_cell(o, c)) + " |" for n, o in r["orders"].items()]
        L += ["", f"bt check (bt total minus this engine's, points): largest {max(abs(x) for x in r['bt_check'].values()):.3f}.", ""]
    L += ["## Winner criteria", "", "| Order | Beats candidates (A / B) | At 0.5% (A / B) | >50% months (A / B) | "
          ">= 95% of random (A / B) | Winner |", "|---|---|---|---|---|---|"]
    yn = lambda x: "yes" if x else "no"  # noqa: E731
    for n, x in v.items():
        c = x["criteria"]
        L.append(f"| {n} | " + " | ".join(f"{yn(c['A'][k])} / {yn(c['B'][k])}" for k in
                                           ("beats_candidates", "beats_at_hi_cost", "more_than_half_months", "beats_95pct_random"))
                 + f" | {'**yes**' if x['winner'] else 'post hoc' if x['post_hoc'] else 'no' if x['testable'] else 'not testable'} |")
    L += ["", "## Tie-break sensitivity (post hoc)", "",
          "Each order re-run with other tie-break draws (ties are broken by one fixed random order per month; coarse scores "
          "leave most of the order to it). Median total, random percentile 5th / 50th / 95th over the draws, and the share of "
          "draws at or above the 95th random percentile.", "",
          "| Order | A: median total | A: random pctile 5 / 50 / 95 | A: share >= 95 | B: median total | "
          "B: random pctile 5 / 50 / 95 | B: share >= 95 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for n in a.get("tiebreak", {}):
        x, y = a["tiebreak"][n], b["tiebreak"][n]
        L.append(f"| {n} | " + " | ".join(f"{z['total_pct']['50']:+.1f}% | {z['random_pctile']['5']:.0f} / {z['random_pctile']['50']:.0f} / "
                                          f"{z['random_pctile']['95']:.0f} | {100 * z['share_ge_95']:.0f}%" for z in (x, y)) + " |")
    L += ["", f"Best two by the weaker period's random percentile: {best[0]}, {best[1]}.", "",
          "## Top 5 and Top 20 for the best two", "", "| Order | List | Period | Total | Months ahead of candidates | "
          "Turnover / month | Max drawdown | Worst month |", "|---|---|---|---:|---:|---:|---:|---:|"]
    for n in best + ["Current readiness order"]:
        for key, r in (("2022_2024", a), ("2025_2026", b)):
            for lst in ("Top 5", "Top 20"):
                o = r["top5_top20"][n][lst]
                L.append(f"| {n} | {lst} | {PERIODS[key]} | {o['total_pct']:+.1f}% | {o['months_ahead_of_candidates']}/{o['months']} | "
                         f"{o['turnover_monthly_pct']:.0f}% | {o['max_drawdown_pct']:.1f}% | {o['worst_month_pct']:+.1f}% ({o['worst_month']}) |")
    L.append("")
    out.with_suffix(".md").write_text("\n".join(L))
    summ = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "verdict": v, "best_two": best,
            "winners": [n for n, x in v.items() if x["winner"]]}
    out.with_suffix(".json").write_text(json.dumps(summ, indent=1))
    log(f"[report] winners: {summ['winners'] or 'none'}; best two {best} -> {out.with_suffix('.md').relative_to(ROOT)}")
    return summ


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--ohlc", type=Path, required=True)
    b.add_argument("--first", default="2025-01-31")
    b.add_argument("--last", default=None)
    b.add_argument("--workers", type=int, default=None)
    b.add_argument("--fin", choices=("daily", "merged"), default="daily")
    b.add_argument("--extra", type=Path, default=None)
    b.add_argument("--extra-fin", type=Path, default=None)
    b.add_argument("--extra-meta", type=Path, default=None)
    b.add_argument("--check", type=Path, default=None, help="lists file (portfolio_sim build) the candidates must match")
    b.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("sim")
    s.add_argument("--cands", type=Path, required=True)
    s.add_argument("--prices", type=Path, required=True)
    s.add_argument("--extra-prices", type=Path, default=None)
    s.add_argument("--cost", type=float, default=0.002)
    s.add_argument("--cost-hi", type=float, default=0.005)
    s.add_argument("--rf", type=float, default=0.065)
    s.add_argument("--lag", type=int, default=1)
    s.add_argument("--draws", type=int, default=1000)
    s.add_argument("--no-bt", action="store_true", help="skip the bt cross-check")
    s.add_argument("--tiebreak-draws", type=int, default=200, help="post hoc: other tie-break draws per order")
    s.add_argument("--out", type=Path, required=True, help="output path without extension")
    r = sub.add_parser("report")
    r.add_argument("--dir", type=Path, default=OUT_DIR)
    a = ap.parse_args()
    for k, x in vars(a).items():
        if isinstance(x, Path):
            setattr(a, k, x.resolve())
    if a.cmd == "build":
        build(a.ohlc, a.first, a.workers, a.last, a.fin, a.extra, a.extra_fin, a.extra_meta, a.check, a.out)
    elif a.cmd == "sim":
        sim(a.cands, a.prices, a.extra_prices, a.cost, a.cost_hi, a.rf, a.lag, a.draws, a.out, not a.no_bt, a.tiebreak_draws)
    else:
        report({k: a.dir / f"result_{k}" for k in PERIODS}, a.dir / "order_test")


if __name__ == "__main__":
    main()
