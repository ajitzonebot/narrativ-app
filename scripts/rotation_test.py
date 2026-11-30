"""Industry rotation test (BENCHMARK.md "Industry rotation test", owner 30 Nov 2026): does the industry-rotation step, the
first sort key of the live Top 10 order, help the Top 10? The replay has no rotation step; this rebuilds it per month end.

    python scripts/rotation_test.py quads --ohlc .../ohlc_winners_fixed.pkl --extra-ohlc .../delisted_ohlc.pkl
    python scripts/rotation_test.py check --ohlc ... --extra-ohlc ...        # rebuild vs stored live rotation.json versions
    python scripts/rotation_test.py sim --period 2022_2024 --prices .../prices_10y_fixed.pkl --extra-prices .../delisted_prices.pkl
    python scripts/rotation_test.py sim --period 2025_2026 --prices .../prices_10y_fixed.pkl
    python scripts/rotation_test.py report

`quads` calls narrativ/rotation.py `industries` (unchanged) at every month end of both order-test periods with each stock's
daily Close up to that date: today's universe (docs/data/picks.json) in the OHLC cache plus the delisted stocks, each only
if it traded in the 7 days up to the month end; today's industry classification. Writes data/replay/rotation_test/quads.json.
`sim` adds each candidate's rotation tier to the order test's candidate file and runs scripts/order_test.py `sim` (same
engine, caps, costs, random orders, tie-breaks) on the pre-registered orders, then the paired comparisons (each rotation
order against the same order without rotation) and the per-tier candidate returns. `report` writes rotation_test.md / .json.
Research only: nothing in the pipeline or the app reads these files.
"""
import argparse
import gzip
import json
import pickle
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
OUT_DIR = ROOT / "data/replay/rotation_test"
OT_DIR = ROOT / "data/replay/order_test"
TIER = {"Leading": 0, "Improving": 0, "Weakening": 2, "Lagging": 3}  # anything else (no quadrant) = 1, as run.py readiness
POINTS = {0: 10, 1: 0, 2: -5, 3: -10}  # order e, fixed in the pre-registration
STALE_DAYS = 7


def log(*a):
    print(*a, flush=True)


def _ot():
    import order_test as OT
    return OT


# ---- quads ------------------------------------------------------------------------------------------------------------
def _universe(ohlc: Path, extra_ohlc: Path | None, extra_meta: Path) -> tuple[dict, dict]:
    px = pickle.loads(ohlc.read_bytes())
    uni = json.loads((ROOT / "docs/data/picks.json").read_text())["picks"]
    members = {r["s"]: r.get("i") for r in uni if px.get(r["s"]) is not None and len(px[r["s"]])}
    closes = {s: px[s]["Close"].astype("float64").dropna() for s in members}
    if extra_ohlc:
        xp = pickle.loads(extra_ohlc.read_bytes())
        xm = json.loads(extra_meta.read_text())
        for s, d in xp.items():
            if s in members or d is None or not len(d):
                continue
            members[s] = (xm.get(s) or {}).get("i")
            closes[s] = d["Close"].astype("float64").dropna()
    for s in closes:
        closes[s].index = pd.DatetimeIndex(closes[s].index).tz_localize(None)
    return closes, members


def quads_at(T: str, closes: dict, members: dict) -> dict:
    from narrativ import rotation
    Ts = pd.Timestamp(T)
    px = {}
    for s, c in closes.items():
        c = c[c.index <= Ts]
        if len(c) and (Ts - c.index[-1]).days <= STALE_DAYS:
            px[s] = pd.DataFrame({"Close": c})
    return rotation.industries(px, {s: members[s] for s in px})


def quads(ohlc: Path, extra_ohlc: Path | None, extra_meta: Path, out: Path) -> None:
    closes, members = _universe(ohlc, extra_ohlc, extra_meta)
    Ts = sorted({T for k in ("2022_2024", "2025_2026")
                 for T in json.loads(gzip.decompress((OT_DIR / f"cands_{k}.json.gz").read_bytes()))["months"]})
    res = {}
    for T in Ts:
        r = quads_at(T, closes, members)
        res[T] = {i: {"q": v["q"], "ratio": v["ratio"], "mom": v["mom"], "n": v["n"]} for i, v in r.items()}
        cnt = pd.Series([v["q"] for v in r.values()]).value_counts().to_dict()
        log(f"[quads] {T}: {len(r)} industries {cnt}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ohlc": ohlc.name,
                               "extra_ohlc": extra_ohlc.name if extra_ohlc else None, "stale_days": STALE_DAYS,
                               "months": res}, indent=0))
    log(f"[quads] {len(res)} month ends -> {out.relative_to(ROOT)}")


def check(ohlc: Path, extra_ohlc: Path | None, extra_meta: Path, n: int, out: Path) -> None:
    """Rebuild at the dates of stored live rotation.json versions and compare quadrants (method check)."""
    closes, members = _universe(ohlc, extra_ohlc, extra_meta)
    last = max(c.index[-1] for c in closes.values())
    revs = subprocess.run(["git", "log", "--all", "--format=%H", "--", "docs/data/rotation.json"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.split()
    seen, rows = set(), []
    for h in revs:
        try:
            live = json.loads(subprocess.run(["git", "show", f"{h}:docs/data/rotation.json"], cwd=ROOT, capture_output=True,
                                             text=True, check=True).stdout)
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        ind = live.get("industries") or {}
        asof = {v.get("asof") for v in ind.values() if v.get("asof")}
        if len(asof) != 1:
            continue
        d = asof.pop()
        if d in seen or pd.Timestamp(d) > last:
            continue
        seen.add(d)
        mine = quads_at(d, closes, members)
        both = sorted(set(ind) & set(mine))
        same = sum(ind[i]["q"] == mine[i]["q"] for i in both)
        tier_same = sum(TIER.get(ind[i]["q"], 1) == TIER.get(mine[i]["q"], 1) for i in both)
        rows.append({"date": d, "live": len(ind), "rebuilt": len(mine), "both": len(both), "same_quadrant": same,
                     "same_tier": tier_same, "only_live": sorted(set(ind) - set(mine)), "only_rebuilt": sorted(set(mine) - set(ind))})
        log(f"[check] {d}: live {len(ind)}, rebuilt {len(mine)}, both {len(both)}, same quadrant {same}, same tier {tier_same}")
        if len(rows) >= n:
            break
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "dates": rows}, indent=1))
    log(f"[check] -> {out.relative_to(ROOT)}")


# ---- sim --------------------------------------------------------------------------------------------------------------
def _orders(OT) -> dict:
    pct, lvl = OT._pct, OT._lvl
    qm = lambda d: (lvl(d, "qual") + lvl(d, "mom")) / 2  # noqa: E731
    bl = lambda d: pct(d["blend"].astype(float))  # noqa: E731
    rot = lambda d: d["rot"].astype(float)  # noqa: E731
    return {  # pre-registered in BENCHMARK.md "Industry rotation test"; a tier step of 2 keeps any percentile (0-1) inside its tier
        "Current readiness order": OT.ORDERS["Current readiness order"],  # reference only (setup tier first; the engine checks it)
        "a. Blend only": bl,
        "b. Rotation tier, then blend": lambda d: -2 * rot(d) + bl(d),
        "c. Quality + momentum": qm,
        "d. Rotation tier, then quality + momentum": lambda d: -2 * rot(d) + qm(d),
        "e. Blend with rotation points": lambda d: pct(d["blend"].astype(float) + d["rot"].map(POINTS).astype(float)),
    }


PAIRS = [("b. Rotation tier, then blend", "a. Blend only"), ("d. Rotation tier, then quality + momentum", "c. Quality + momentum"),
         ("e. Blend with rotation points", "a. Blend only")]


def _augment(period: str, qs: dict, out: Path) -> Path:
    data = json.loads(gzip.decompress((OT_DIR / f"cands_{period}.json.gz").read_bytes()))
    for T, m in data["months"].items():
        q = qs[T]
        for c in m["cands"]:
            c.append(TIER.get((q.get(c[1]) or {}).get("q") if isinstance(c[1], str) else None, 1))
    data["cols"] = data["cols"] + ["rot"]
    data["rotation"] = "quads.json (scripts/rotation_test.py)"
    out.write_bytes(gzip.compress(json.dumps(data).encode()))
    return out


def sim(period: str, prices: Path, extra_prices: Path | None, draws: int, tb_draws: int, bt_check: bool) -> None:
    OT = _ot()
    qs = json.loads((OUT_DIR / "quads.json").read_text())["months"]
    cands = _augment(period, qs, OUT_DIR / f"cands_{period}.json.gz")
    OT.COLS = OT.COLS + ["rot"]
    OT.ORDERS = _orders(OT)
    OT.POSTHOC = {}
    out = OUT_DIR / f"result_{period}"
    res = OT.sim(cands, prices, extra_prices, 0.002, 0.005, 0.065, 1, draws, out, bt_check, tb_draws)
    # paired comparisons and per-tier candidate returns (unrounded, same engine)
    months = json.loads(gzip.decompress(cands.read_bytes()))["months"]
    Ts = sorted(months)
    starts = Ts[:-1]
    syms = {c[0] for m in months.values() for c in m["cands"]}
    px = OT.PS._prices(prices, syms, extra_prices)
    td = OT.PS._trade_dates(Ts, px.index, 1)
    book = OT.Book(px, td, starts, Ts)
    frames = {T: OT._frame(months[T]) for T in starts}
    lists = res["top10_lists"]
    paired = {}
    for x, y in PAIRS:
        p = {}
        for key, cost in (("cost", 0.002), ("cost_hi", 0.005)):
            rx, ry = book.run(lists[x], cost), book.run(lists[y], cost)
            diff = np.array(rx["periods"]) - np.array(ry["periods"])
            p[key] = {"total_rot_pct": round(100 * rx["total"], 2), "total_without_pct": round(100 * ry["total"], 2),
                      "months_ahead": int((diff > 0).sum()), "months_behind": int((diff < 0).sum()), "months_same": int((diff == 0).sum()),
                      "mean_monthly_diff_pct": round(100 * float(diff.mean()), 2),
                      "t": round(float(diff.mean() / diff.std(ddof=1) * np.sqrt(len(diff))), 2) if diff.std(ddof=1) > 0 else None}
        p["names_changed_per_month"] = round(float(np.mean([len(set(lists[x][T]) - set(lists[y][T])) for T in starts])), 2)
        p["months_list_changed"] = int(sum(set(lists[x][T]) != set(lists[y][T]) for T in starts))
        paired[f"{x} vs {y}"] = p
    tiers = {}
    allm = []
    for T in starts:
        f = frames[T]
        r = book.ret[T]
        allm.append(np.mean([r[s] for s in f["s"] if s in r]))
    for t in (0, 1, 2, 3):
        rs, n, ahead, months_with = [], 0, 0, 0
        for k, T in enumerate(starts):
            f = frames[T]
            names = [s for s, rt in zip(f["s"], f["rot"]) if rt == t and s in book.ret[T]]
            n += len(names)
            if names:
                m = float(np.mean([book.ret[T][s] for s in names]))
                rs.append(m - allm[k])
                months_with += 1
                ahead += int(m > allm[k])
        tiers[t] = {"candidate_months": n, "share_pct": round(100 * n / sum(len(f) for f in frames.values()), 1),
                    "months_with": months_with, "months_ahead_of_all": ahead,
                    "mean_monthly_vs_all_pct": round(100 * float(np.mean(rs)), 2) if rs else None,
                    "t": round(float(np.mean(rs) / np.std(rs, ddof=1) * np.sqrt(len(rs))), 2) if len(rs) > 2 and np.std(rs, ddof=1) > 0 else None}
    qcount = {}
    for T in starts:
        for i in frames[T]["i"]:
            q = (qs[T].get(i) or {}).get("q") if isinstance(i, str) else None
            qcount[q or "no quadrant"] = qcount.get(q or "no quadrant", 0) + 1
    js = out.with_name(out.name + ".json")
    full = json.loads(js.read_text())
    full.update({"paired": paired, "tiers": tiers, "quadrant_count": qcount})
    js.write_text(json.dumps(full, indent=0, default=str))
    for k, v in paired.items():
        log(f"[paired] {k}: {v['cost']['total_rot_pct']}% vs {v['cost']['total_without_pct']}%, ahead {v['cost']['months_ahead']} "
            f"behind {v['cost']['months_behind']} same {v['cost']['months_same']}, t {v['cost']['t']}; names changed {v['names_changed_per_month']}")
    for t, v in tiers.items():
        log(f"[tier {t}] {v}")


# ---- report -----------------------------------------------------------------------------------------------------------
def report(out: Path) -> None:
    OT = _ot()
    R = {k: json.loads((OUT_DIR / f"result_{k}.json").read_text()) for k in OT.PERIODS}
    a, b = R["2022_2024"], R["2025_2026"]
    OT.POSTHOC = {}
    v = {n: x for n, x in OT.verdict(a, b).items() if n != "Current readiness order"}
    for n in v:
        v[n]["testable"] = True
        v[n]["winner"] = all(all(c.values()) for c in v[n]["criteria"].values())
    helps = {}
    for x, y in PAIRS:
        key = f"{x} vs {y}"
        def ok(p, rot):  # noqa: E306
            s = 1 if rot else -1
            return all(s * (p[c]["total_rot_pct"] - p[c]["total_without_pct"]) > 0 for c in ("cost", "cost_hi")) and \
                (p["cost"]["months_ahead"] if rot else p["cost"]["months_behind"]) > (sum(p["cost"][m] for m in ("months_ahead", "months_behind", "months_same")) / 2)
        h = all(ok(r["paired"][key], True) for r in (a, b))
        hu = all(ok(r["paired"][key], False) for r in (a, b))
        helps[key] = "helps" if h else "hurts" if hu else "no consistent effect"
    head = ["| Order | Total | Total at 0.5% | Months ahead of candidates | Mean monthly vs candidates, pts (t) | Random percentile | "
            "Turnover / month | Max drawdown | Worst month |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    L = ["# Industry rotation test", "", f"Generated {datetime.now(timezone.utc).date()} by `scripts/rotation_test.py`. "
         "Pre-registered design: BENCHMARK.md \"Industry rotation test\". Engine, candidates, caps, costs and random orders as "
         "the Top 10 order test. Research only.", ""]
    for key, r in (("2022_2024", a), ("2025_2026", b)):
        c, ra = r["all_candidates"], r["random"]
        L += [f"## {OT.PERIODS[key]}", "", f"All candidates {c['cost']['total_pct']:+.1f}% ({c['cost_hi']['total_pct']:+.1f}% at 0.5%); "
              f"random median {ra['total_pct']['50']:+.1f}% (5th-95th {ra['total_pct']['5']:+.1f}% to {ra['total_pct']['95']:+.1f}%).", ""] + head
        L += [f"| {n} | " + " | ".join(OT._cell(o, c)) + " |" for n, o in r["orders"].items()]
        L += ["", "| Pair | Total, rotation vs without | At 0.5% | Months ahead / behind / same | Mean monthly diff, pts (t) | "
              "Names changed / month | Months list changed |", "|---|---:|---:|---:|---:|---:|---:|"]
        for k, p in r["paired"].items():
            L.append(f"| {k} | {p['cost']['total_rot_pct']:+.1f}% vs {p['cost']['total_without_pct']:+.1f}% | "
                     f"{p['cost_hi']['total_rot_pct']:+.1f}% vs {p['cost_hi']['total_without_pct']:+.1f}% | "
                     f"{p['cost']['months_ahead']} / {p['cost']['months_behind']} / {p['cost']['months_same']} | "
                     f"{p['cost']['mean_monthly_diff_pct']:+.2f} ({p['cost']['t']}) | {p['names_changed_per_month']:.1f} | {p['months_list_changed']} |")
        L += ["", "| Rotation tier | Candidate-months (share) | Months ahead of all candidates | Mean monthly vs all, pts (t) |",
              "|---|---:|---:|---:|"]
        nm = {"0": "Leading / Improving", "1": "neutral / unknown", "2": "Weakening", "3": "Lagging"}
        for t, x in r["tiers"].items():
            L.append(f"| {nm[str(t)]} | {x['candidate_months']} ({x['share_pct']:.0f}%) | {x['months_ahead_of_all']}/{x['months_with']} | "
                     + (f"{x['mean_monthly_vs_all_pct']:+.2f} ({x['t']})" if x["mean_monthly_vs_all_pct"] is not None else "-") + " |")
        L += ["", "Quadrants of candidate-months: " + ", ".join(f"{k} {n}" for k, n in sorted(r["quadrant_count"].items())) + ".",
              f"bt check (bt total minus this engine's, points): largest {max(abs(x) for x in r['bt_check'].values()):.3f}.", ""]
    yn = lambda x: "yes" if x else "no"  # noqa: E731
    L += ["## Winner criteria", "", "| Order | Beats candidates (A / B) | At 0.5% (A / B) | >50% months (A / B) | "
          ">= 95% of random (A / B) | Winner |", "|---|---|---|---|---|---|"]
    for n, x in v.items():
        c = x["criteria"]
        L.append(f"| {n} | " + " | ".join(f"{yn(c['A'][k])} / {yn(c['B'][k])}" for k in
                                           ("beats_candidates", "beats_at_hi_cost", "more_than_half_months", "beats_95pct_random"))
                 + f" | {'**yes**' if x['winner'] else 'no'} |")
    L += ["", "## Does rotation help?", "", "| Pair | Verdict |", "|---|---|"] + [f"| {k} | {h} |" for k, h in helps.items()] + [""]
    out.with_suffix(".md").write_text("\n".join(L))
    summ = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "verdict": v, "rotation": helps,
            "winners": [n for n, x in v.items() if x["winner"]]}
    out.with_suffix(".json").write_text(json.dumps(summ, indent=1))
    log(f"[report] winners: {summ['winners'] or 'none'}; rotation: {helps} -> {out.with_suffix('.md').relative_to(ROOT)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("quads", "check"):
        q = sub.add_parser(name)
        q.add_argument("--ohlc", type=Path, required=True)
        q.add_argument("--extra-ohlc", type=Path, default=None)
        q.add_argument("--extra-meta", type=Path, default=ROOT / "data/replay/2022_2024/delisted_meta.json")
        if name == "check":
            q.add_argument("--n", type=int, default=12, help="how many stored live dates to compare")
    s = sub.add_parser("sim")
    s.add_argument("--period", choices=("2022_2024", "2025_2026"), required=True)
    s.add_argument("--prices", type=Path, required=True)
    s.add_argument("--extra-prices", type=Path, default=None)
    s.add_argument("--draws", type=int, default=1000)
    s.add_argument("--tiebreak-draws", type=int, default=200)
    s.add_argument("--no-bt", action="store_true")
    sub.add_parser("report")
    a = ap.parse_args()
    for k, x in vars(a).items():
        if isinstance(x, Path):
            setattr(a, k, x.resolve())
    if a.cmd == "quads":
        quads(a.ohlc, a.extra_ohlc, a.extra_meta, OUT_DIR / "quads.json")
    elif a.cmd == "check":
        check(a.ohlc, a.extra_ohlc, a.extra_meta, a.n, OUT_DIR / "check_live.json")
    elif a.cmd == "sim":
        sim(a.period, a.prices, a.extra_prices, a.draws, a.tiebreak_draws, not a.no_bt)
    else:
        report(OUT_DIR / "rotation_test")


if __name__ == "__main__":
    main()
