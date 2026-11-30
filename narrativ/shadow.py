"""Forward shadow test of the Top 10 order (owner, 30 Nov 2026: "run both paralelly"). Research only: nothing in the
pipeline, the app or the data the app reads uses these files; no decision, rank or Top 10 changes.

BENCHMARK.md "Top 10 order test": no order met every test in Dec 2022-Feb 2025 and Feb 2025-Nov 2026; quality + momentum
came closest. The months from Nov 2026 are the third period (RULES.md "Ranking"): this records, once a month, the capped
Top 10 of three orders of the same candidates (every Buy gate passed, `portfolio.candidates`), so the owner can choose an
order on returns nobody could see when the order was chosen.

  live         today's Top 10 (`portfolio.top10` of picks.json: run.py `readiness`, setup tier off)
  qm           quality + momentum: mean of the Quality and Momentum level-score percentiles among the candidates (a level at
               tier 0 counts as the middle, 0.5), ties by one fixed random order seeded by the date, as scripts/order_test.py
  setup_first  the order before 30 Nov 2026: industry rotation, then the entry-setup tier (`funnel.setup_tier`), then the blend

Every list uses the RULES.md P1-P3 caps (`portfolio.top10`).

When: the first daily run whose data date is on or after a month's last trading day records that month end (`month_end`),
once. The very first record is the month end it represents when the run is on it; a later first run is still keyed to the
latest month end but the test starts from its own date, and `note` says so. Each record holds every candidate with that
day's close (`p`, None when the stock has no bar on that date), the Nifty 50 close, and `exit`: for every name of the
previous record, its close on the previous record's date and today, both from today's price history (splits and bonus
issues are re-based in that history, so a split between records does not show as a loss). Append-only: one JSON line a
record, earlier lines never rewritten.

    python -m narrativ.shadow --report [--file data/shadow_top10.jsonl] [--out data/shadow_top10.md] [--cost 0.002]

The report compounds each order equal weight from record to record (0.2% per side on traded value at each rebalance, the
first purchase included, no final sale; price return, dividends not added), next to holding every candidate and the Nifty
50. A name without both closes is dropped from that period and counted; no price is ever filled in.
"""
import argparse
import json
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import funnel as FN
from . import holidays as HOL
from . import portfolio as PF

FILE = Path("data/shadow_top10.jsonl")
REPORT = Path("data/shadow_top10.md")
COST = 0.002
ORDERS = {"live": "Live order", "qm": "Quality + momentum", "setup_first": "Setup tier first (old order)"}
QUAL, MOM = FN.LEVELS.index("qual"), FN.LEVELS.index("mom")


# ---- dates ------------------------------------------------------------------------------------------------------------
def last_trading_day(year: int, month: int, hol: set[str]) -> date:
    d = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    while not HOL.is_trading_day(d, hol):
        d -= timedelta(days=1)
    return d


def month_end_key(d: date, hol: set[str]) -> str:
    """'YYYY-MM' of the latest month end on or before data date d: d's month when d is its last trading day, else the month before."""
    if HOL.nth_trading_day_after(d, 1, hol).month != d.month:
        return f"{d:%Y-%m}"
    p = d.replace(day=1) - timedelta(days=1)
    return f"{p:%Y-%m}"


def trading_days_between(a: date, b: date, hol: set[str]) -> int:
    """Trading days after a up to and including b (0 when b <= a)."""
    n, x = 0, a
    while x < b:
        x += timedelta(days=1)
        n += HOL.is_trading_day(x, hol)
    return n


# ---- prices -----------------------------------------------------------------------------------------------------------
def close_on(series: pd.Series | None, day: date | str) -> float | None:
    """The close on exactly `day` (no earlier bar stands in); None when there is none or it is not a positive number."""
    if series is None or not len(series):
        return None
    d = date.fromisoformat(day) if isinstance(day, str) else day
    try:
        dates = pd.DatetimeIndex(series.index).date
    except (TypeError, ValueError):
        return None
    pos = np.flatnonzero(dates == d)
    if not len(pos):
        return None
    try:
        v = float(series.iloc[int(pos[-1])])
    except (TypeError, ValueError):
        return None
    return round(v, 4) if v == v and v > 0 else None


# ---- orders -----------------------------------------------------------------------------------------------------------
def _lvl(rows: list[dict], k: int) -> np.ndarray:
    """A level's percentile among the candidates (higher = better); missing score or tier 0 = 0.5 (scripts/order_test.py `_lvl`)."""
    vals = []
    for r in rows:
        t, sc = (r.get("t") or [])[k:k + 1], (r.get("sc") or [])[k:k + 1]
        ok = bool(t and t[0]) and bool(sc) and sc[0] is not None
        vals.append(float(sc[0]) if ok else np.nan)
    return pd.Series(vals, dtype=float).rank(pct=True).fillna(0.5).to_numpy(dtype=float)


def qm_order(cands: list[dict], day: date) -> list[dict]:
    """Candidates (in readiness order) sorted by quality + momentum, ties by the date-seeded order of scripts/order_test.py."""
    if not cands:
        return []
    v = (_lvl(cands, QUAL) + _lvl(cands, MOM)) / 2
    tb = np.random.default_rng(int(day.isoformat().replace("-", ""))).permutation(len(cands))
    return [cands[j] for j in sorted(range(len(cands)), key=lambda j: (-v[j], tb[j]))]


def setup_first_order(cands: list[dict], readiness: Callable[[str], tuple], setup: dict[str, int]) -> list[dict]:
    """run.py `readiness` (rotation tier, setup tier slot, -blend, -score) with the entry-setup tier put back in its slot."""
    def key(r):
        k = readiness(r["s"])
        return (k[0], setup[r["s"]], *k[2:], r.get("rk") or 10 ** 9)
    return sorted(cands, key=key)


def capped(order: list[dict]) -> list[str]:
    """The RULES.md P1-P3 Top 10 of rows in this order (`portfolio.top10` on copies ranked by position)."""
    return PF.top10([{**r, "rk": n + 1} for n, r in enumerate(order)])


# ---- record -----------------------------------------------------------------------------------------------------------
def load(path: Path = FILE) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def build(picks: list[dict], day: date, readiness: Callable[[str], tuple], setup_tier: Callable[[str], int],
          series: Callable[[str], pd.Series | None], nifty: pd.Series | None, prev: dict | None) -> dict:
    """This data date's record (not written)."""
    cands = PF.candidates(picks)
    live = PF.top10(picks)
    if capped(cands) != live:  # same input, same function: a difference means the candidates were read wrongly
        raise ValueError("candidates do not rebuild the published Top 10")
    setup = {r["s"]: int(setup_tier(r["s"])) for r in cands}
    orders = {"live": live, "qm": capped(qm_order(cands, day)), "setup_first": capped(setup_first_order(cands, readiness, setup))}

    def lvl(r, k):
        return [(r.get("sc") or [None] * 7)[k], (r.get("t") or [None] * 7)[k]]
    rows = [{"s": r["s"], "rk": r.get("rk"), "p": close_on(series(r["s"]), day), "q": lvl(r, QUAL), "m": lvl(r, MOM),
             "st": setup[r["s"]]} for r in cands]
    exit_ = None
    if prev:
        names = sorted({c["s"] for c in prev.get("candidates") or []} | {s for v in (prev.get("orders") or {}).values() for s in v})
        exit_ = {"from": prev["date"], "p": {s: [close_on(series(s), prev["date"]), close_on(series(s), day)] for s in names},
                 "nifty": [close_on(nifty, prev["date"]), close_on(nifty, day)]}
    return {"orders": orders, "candidates": rows, "nifty": close_on(nifty, day), "exit": exit_}


def record(picks: list[dict], day: date, readiness: Callable[[str], tuple], setup_tier: Callable[[str], int],
           series: Callable[[str], pd.Series | None], nifty: pd.Series | None, path: Path = FILE,
           hol: set[str] | None = None, now: datetime | None = None) -> dict | None:
    """Append this month end's record when it is due; None when not due. Never rewrites earlier lines."""
    hol = HOL.load() if hol is None else hol
    recs = load(path)
    key = month_end_key(day, hol)
    if any(r.get("month_end") == key for r in recs) or (recs and recs[-1]["date"] >= day.isoformat()):
        return None
    rec = build(picks, day, readiness, setup_tier, series, nifty, recs[-1] if recs else None)
    me = last_trading_day(int(key[:4]), int(key[5:]), hol)
    late = trading_days_between(me, day, hol)
    note = None
    if late and not recs:
        note = (f"first record: taken {late} trading day(s) after the {key} month end ({me}); the test starts from {day}, "
                "not from the month end")
    elif late:
        note = f"taken {late} trading day(s) after the {key} month end ({me}): no daily run recorded on the month end"
    rec = {"v": 1, "month_end": key, "date": day.isoformat(), "late_days": late, "note": note,
           "recorded": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), **rec}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:  # append-only
        f.write(json.dumps(rec, separators=(",", ":"), ensure_ascii=False) + "\n")
    return rec


def step(picks: list[dict], day: date, readiness: Callable[[str], tuple], setup_tier: Callable[[str], int],
         series: Callable[[str], pd.Series | None], nifty: pd.Series | None, path: Path = FILE, out: Path = REPORT,
         hol: set[str] | None = None) -> str:
    """run.py's call: record when due and refresh the report. Never raises (the daily run must not stop for a research file)."""
    try:
        rec = record(picks, day, readiness, setup_tier, series, nifty, path, hol)
        if rec is None:
            return "not due (this month end is recorded)"
        report(path, out)
        return (f"recorded {rec['month_end']} on {rec['date']}: {len(rec['candidates'])} candidates, "
                + ", ".join(f"{k} {len(v)}" for k, v in rec["orders"].items()) + (f"; {rec['note']}" if rec["note"] else ""))
    except Exception as e:  # noqa: BLE001
        return f"failed: {type(e).__name__}: {e}"


# ---- report -----------------------------------------------------------------------------------------------------------
def _returns(prev: dict, cur: dict) -> dict[str, float] | None:
    """Price return of each name of `prev` to `cur`, from cur's exit closes; None when cur has no exit for prev."""
    ex = cur.get("exit") or {}
    if ex.get("from") != prev["date"]:
        return None
    return {s: b / a - 1 for s, (a, b) in (ex.get("p") or {}).items() if a and b}


def compound(sel: list[list[str]], rets: list[dict[str, float] | None], cost: float = COST) -> dict[str, Any]:
    """Equal weight in each period's list, held to the next record (scripts/order_test.py Book.run): cost x traded value
    (target vs drifted holdings); names without a return that period are left out. A period with no exit data is skipped
    (value unchanged, holdings bought again in full next period)."""
    V: float = 1.0
    hold: dict[str, float] = {}
    pr: list[float | None] = []
    for names_all, ret in zip(sel, rets):
        if ret is None:
            pr.append(None)
            hold = {}
            continue
        names = [s for s in names_all if s in ret]
        tgt = {s: V / len(names) for s in names} if names else {}
        keys = set(tgt) | set(hold)
        traded = sum(abs(tgt.get(s, 0) - hold.get(s, 0)) for s in keys)
        V0 = V
        V -= cost * traded
        hold = {s: V / len(names) * (1 + ret[s]) for s in names} if names else {}
        Vn = sum(hold.values()) if names else V
        pr.append(Vn / V0 - 1)
        V = Vn
    return {"total": V - 1, "periods": pr}


def summary(recs: list[dict], cost: float = COST) -> dict:
    """Per-period and cumulative returns of each order, all candidates and the Nifty 50; missing prices counted."""
    pairs = list(zip(recs, recs[1:]))
    rets = [_returns(a, b) for a, b in pairs]
    out: dict[str, Any] = {"periods": [{"from": a["date"], "to": b["date"], "exit_data": r is not None} for (a, b), r in zip(pairs, rets)]}
    sels = {k: [a["orders"].get(k) or [] for a, _ in pairs] for k in ORDERS}
    sels["all"] = [[c["s"] for c in a.get("candidates") or []] for a, _ in pairs]
    for k, sel in sels.items():
        out[k] = compound(sel, rets, cost)
        out[k]["missing"] = [sorted(s for s in names if r is None or s not in r) for names, r in zip(sel, rets)]
    nif: list[float | None] = []
    v = 1.0
    for a, b in pairs:
        ex = b.get("exit") or {}
        n0, n1 = (ex.get("nifty") or [None, None]) if ex.get("from") == a["date"] else (None, None)
        x = n1 / n0 - 1 if n0 and n1 else None
        nif.append(x)
        v *= 1 + (x or 0)
    out["nifty"] = {"periods": nif, "total": v - 1 if any(x is not None for x in nif) else None,
                    "missing": sum(x is None for x in nif)}
    for k in ORDERS:
        out[k]["ahead_of_all"] = sum(1 for x, y in zip(out[k]["periods"], out["all"]["periods"]) if x is not None and y is not None and x > y)
    return out


def _f(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:+.2f}%"


def report(path: Path = FILE, out: Path = REPORT, cost: float = COST) -> str:
    recs = load(path)
    L = ["# Top 10 order shadow test (forward)", "",
         f"Generated {datetime.now(timezone.utc).date()} by `python -m narrativ.shadow --report` from `{path}` ({len(recs)} "
         "record(s)). Owner, 30 Nov 2026: \"run both paralelly\". Research only: nothing the app shows reads this. Same "
         "candidates for every order (every Buy gate passed), RULES.md P1-P3 caps, equal weight, bought at the record's close, "
         f"held to the next record, {100 * cost:.1f}% per side on traded value (first purchase included, no final sale), price "
         "return (exchange closes, splits and bonus re-based, dividends not added). Nifty 50: index closes, no costs. A name "
         "without both closes is dropped from that period and counted below; no price is filled in. Design and the earlier "
         "periods: BENCHMARK.md \"Top 10 order test\".", ""]
    notes = [f"- {r['month_end']} ({r['date']}): {r['note']}" for r in recs if r.get("note")]
    if notes:
        L += ["Notes:", "", *notes, ""]
    if not recs:
        L += ["No record yet: the first daily run on or after a month end writes one.", ""]
    elif len(recs) == 1:
        L += [f"One record so far ({recs[0]['date']}): the first holding period closes at the next month end's record.", ""]
    else:
        S = summary(recs, cost)
        cols = [*ORDERS, "all"]
        names = {**ORDERS, "all": "All candidates"}
        L += ["## Holding periods", "", "| Period | " + " | ".join(names[k] for k in cols) + " | Nifty 50 | Dropped (no price) |",
              "|---|" + "---:|" * (len(cols) + 1) + "---|"]
        for i, p in enumerate(S["periods"]):
            miss = sorted({s for k in cols for s in S[k]["missing"][i]})
            drop = "no exit prices recorded: period skipped" if not p["exit_data"] else \
                (f"{len(miss)}: {', '.join(miss)}" if miss else "0")
            L.append(f"| {p['from']} to {p['to']} | " + " | ".join(_f(S[k]["periods"][i]) for k in cols)
                     + f" | {_f(S['nifty']['periods'][i])} | {drop} |")
        n = len(S["periods"])
        L += ["", "## Cumulative", "", "| Order | Total | Periods ahead of all candidates | Names dropped (name-periods) |",
              "|---|---:|---:|---:|"]
        for k in cols:
            ahead = f"{S[k]['ahead_of_all']}/{n}" if k in ORDERS else "-"
            L.append(f"| {names[k]} | {_f(S[k]['total'])} | {ahead} | {sum(len(m) for m in S[k]['missing'])} |")
        L.append(f"| Nifty 50 | {_f(S['nifty']['total'])} | - | {S['nifty']['missing']} period(s) without both closes |")
        L.append("")
    if recs:
        last = recs[-1]
        L += [f"## Latest lists ({last['date']}, {len(last.get('candidates') or [])} candidates)", "",
              "| # | " + " | ".join(ORDERS.values()) + " |", "|---:|" + "---|" * len(ORDERS)]
        lists = [last["orders"].get(k) or [] for k in ORDERS]
        for i in range(max((len(x) for x in lists), default=0)):
            L.append(f"| {i + 1} | " + " | ".join(x[i] if i < len(x) else "" for x in lists) + " |")
        live = set(lists[0])
        L += ["", "In the live list: " + ", ".join(f"{ORDERS[k]} {len(live & set(x))} of {len(x)}" for k, x in zip(ORDERS, lists)
                                                   if k != "live") + ".", ""]
    text = "\n".join(L)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    return text


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--report", action="store_true", help="write the markdown summary and print it")
    ap.add_argument("--file", type=Path, default=FILE)
    ap.add_argument("--out", type=Path, default=REPORT)
    ap.add_argument("--cost", type=float, default=COST, help="cost per side on traded value (0.002 = 0.2%%)")
    a = ap.parse_args(argv)
    if not a.report:
        ap.print_help()
        return
    print(report(a.file, a.out, a.cost))


if __name__ == "__main__":
    main()
