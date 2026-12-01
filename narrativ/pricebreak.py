"""Why the price is down (owner, 30 Nov 2026: "there are many stocks which are good stocks but price is broken ... I would
like a commentry on why price is broken in the momentum section"). RULES.md "Why the price is down". Information only:
the line is a Momentum item (PB) that no score, tier, coverage count, statement, key risk, gate or decision reads.

1. Broken price (closing prices): below the 200-day average, within 10% of the 52-week low close, or more than 30% below
   the 52-week high close. Otherwise no item.
2. Window: from the 52-week high close (the highest close of the last 252 sessions) to the latest close.
3. Data error first: a one-day move in the window outside prices.SEAM_BAND that matches a split / bonus seam (the stock's
   split or bonus ratio from the exchanges' corporate actions, a move the split repair listed to check, or a standard ratio
   on the first trading day of a calendar year, where Yahoo's year-chunk seams sit), or a fall of more than 25% within
   DEMERGER_DAYS of a demerger ex-date the exchanges list (a re-base narrativ/prices.py repair_demergers() has not made yet)
   -> "possible price-data error".
4. Parts of the fall over the window: market (Nifty 50 for a Nifty 50 / Nifty 100 stock, else the typical stock we track:
   the median return of the whole universe, mostly small and mid caps; the repo holds no small / mid-cap index history),
   industry (median return of the stock's industry peers, at least 3), stock-specific (the rest).
5. Peers explain it (they fell 5% or more, and the stock fell no more than 10 points more with the peers' fall at least half
   of the stock's, or the peers' fall is two thirds of it): market-driven or industry-driven. Otherwise the stock-specific
   part is matched to dated evidence the run holds, in this order: strong facts (weak results, a missed promise, a red
   filing, a rating downgrade, promoter selling, institutions selling, pledging, a preferential allotment) ->
   company-specific; heavy-volume falls with no filing -> panic selling; P/E down with trailing profit held -> de-rating;
   weaker facts (a watch filing, a share-issue filing, net bulk sales) -> company-specific; nothing -> unexplained
   (Claude's recent `price_break` research replaces it when present).
6. Research: every unexplained fall is queued, no cap, good stocks first (run.py, narrativ/requeue.py price_break groups).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, cast

import numpy as np
import pandas as pd

ID, NAME = "PB", "Why the price is down"
INFO = "Information only, not scored"
YEAR, AVG = 252, 200
NEAR_LOW, FAR_HIGH = 0.10, 0.30        # within 10% of the 52-week low; more than 30% below the 52-week high
SEAM_BAND = (0.75, 1.33)               # = prices.SEAM_BAND (previous close / close); prices imports yfinance, so copied here
SPLIT_TOL = 0.15                       # = prices.SPLIT_TOL
STD_RATIOS = (1.5, 2.0, 3.0, 4.0, 5.0, 10.0)  # bonus 1:2, splits 2/5/10 for 1, bonus 1:1 + more
DEMERGER_DAYS = 5                      # calendar days from a demerger ex-date (= scripts/split_crosscheck.py DEMERGER_DAYS)
PEER_FALL = -5.0                       # peers (industry, else market) fell at least this much (%)
GAP_PTS = 10.0                         # the stock fell at most this many points more than its peers: peers explain it
PEER_SHARE = 2 / 3                     # or the peers' fall is at least two thirds of the stock's (and at least half with the 10 points)
MIN_PEERS = 3
RESULT_PAT, RESULT_REV = -20.0, -10.0  # quarterly profit / revenue year on year (%) that counts as weak results
HOLD_PTS, PLEDGE_PTS = 1.0, 2.0        # promoter, foreign or mutual-fund stake cut (points); pledge rise (points)
PROM_SELL_CR = 1.0                     # promoter open-market sales in the window (Rs crore)
PANIC_DAY, PANIC_BIG, PANIC_VOL = -5.0, -8.0, 3.0  # a down day of 5%+ on 3x the 50-day volume; 2 days, or one of 8%+
DERATE, EARN_HELD = 0.80, 0.95         # P/E down 20%+ while trailing 4-quarter profit is at least 95% of the start's
RESEARCH_DAYS = 30                     # Claude's price_break research shown (and the stock not re-queued) this long
CAUSES = ("real problem", "sentiment", "market", "still unknown")
NO_REASON_CLS = "no reason found"      # still unknown after the looks of narrativ/pblooks.py (7, 14 and 30 days)
CLASSES = ("market-driven", "industry-driven", "company-specific: <cause>", "panic selling (no filing)", "de-rating, earnings intact",
           "unexplained", "possible price-data error", "no reason found")
_DILUTE = re.compile(r"\bqip\b|qualified institution|preferential (issue|allot)|allotment of (equity )?shares on (a )?preferential|"
                     r"rights issue|allotment of warrants", re.I)


def fd(d) -> str:
    """12 Mar 2026."""
    d = pd.Timestamp(d)
    return f"{d.day} {d:%b %Y}"


def pc(x: float) -> str:
    return f"{x:+.0f}%"


def _lower(t: str) -> str:
    """'Top management exit' -> 'top management exit'; 'KMP / senior ...' stays."""
    return t if t[:2].isupper() else t[:1].lower() + t[1:]


def fq(qe: str) -> str:
    """Quarter end -> Indian fiscal quarter label: 2026-09-30 -> Q2 FY27."""
    d = date.fromisoformat(str(qe)[:10])
    fy = d.year + 1 if d.month >= 4 else d.year
    return f"Q{((d.month - 4) % 12) // 3 + 1} FY{fy % 100:02d}"


# ------------------------------------------------------------------ 1. broken
def _pos(close) -> pd.Series:
    """Positive closes, gaps dropped (DatetimeIndex)."""
    c = pd.Series(close, dtype=float).dropna()
    c = cast(pd.Series, c.loc[c.gt(0)])
    c.index = pd.DatetimeIndex(c.index)
    return c


def _ts(x) -> pd.Timestamp:
    return cast(pd.Timestamp, pd.Timestamp(x))


def broken(close: pd.Series) -> dict | None:
    """Closing prices (DatetimeIndex) -> the broken-price facts, or None when the price is not broken."""
    c = _pos(close)
    if len(c) < 60:
        return None
    y = c.iloc[-YEAR:]
    last, hi, lo = float(y.iloc[-1]), float(y.max()), float(y.min())
    hi_at = y.idxmax()
    avg = float(c.iloc[-AVG:].mean()) if len(c) >= AVG else None
    why = []
    if avg is not None and last < avg:
        why.append(f"below its 200-day average ({last / avg * 100 - 100:+.0f}%)")
    if last <= lo * (1 + NEAR_LOW):
        why.append("within 10% of its 52-week low")
    if last < hi * (1 - FAR_HIGH):
        why.append(f"{(1 - last / hi) * 100:.0f}% below its 52-week high")
    if not why:
        return None
    return {"price": last, "hi": hi, "hi_at": hi_at, "lo": lo, "avg200": avg, "why": why, "end": c.index[-1],
            "ret": (last / hi - 1) * 100}


# ------------------------------------------------------------------ 2. data error guard
def seam(close: pd.Series, start, actions=None, candidates=None, demergers=None) -> dict | None:
    """A one-day move from the window start on (the move into the high included) outside SEAM_BAND that matches a split or
    bonus seam: the stock's own action ratio (actions [[ex date, ratio]], any date: Yahoo's seams sit away from the ex-date),
    a move the split repair listed to check (candidates: dates), or a standard ratio on a calendar year's first bar; or a fall
    within DEMERGER_DAYS of a demerger ex-date (demergers: dates), the value that moved to the demerged company."""
    c = _pos(close)
    idx = pd.DatetimeIndex(c.index)
    i0 = max(1, int(np.count_nonzero(idx < _ts(start))))
    ks = [float(k) for _, k in actions or [] if k and float(k) > 0 and float(k) != 1]
    cand = {str(x)[:10] for x in candidates or []}
    dms = sorted({_ts(str(x)[:10]) for x in demergers or []})
    for i in range(i0, len(c)):
        r = float(c.iloc[i - 1]) / float(c.iloc[i])
        if SEAM_BAND[0] <= r <= SEAM_BAND[1]:
            continue
        d, d0 = _ts(idx[i]), _ts(idx[i - 1])

        def match(ratios) -> float | None:
            return next((x for k in ratios for x in (k, 1 / k) if abs(r / x - 1) <= SPLIT_TOL), None)
        k = match(ks)
        why = "matches its split or bonus ratio" if k else None
        if not why and str(d.date()) in cand:
            k, why = r, "was listed by the split check to verify"
        if not why and d0.year != d.year and (k := match(STD_RATIOS)):
            why = "on the first trading day of the year, where unadjusted price history shows up"
        if not why and r > 1 and (dm := next((x for x in dms if abs((d - x).days) <= DEMERGER_DAYS), None)) is not None:
            k, why = r, f"on its demerger ex-date ({fd(dm)}), the value that moved to the demerged company"
        if why and k:
            return {"date": d, "move": (1 / r - 1) * 100, "ratio": round(k if k >= 1 else 1 / k, 2), "why": why}
    return None


# ------------------------------------------------------------------ 3. market and industry moves
class Moves:
    """Returns of the Nifty 50, the universe (median stock) and each industry (median peer) from any start date to the
    latest close. closes: {symbol: close series}; industry_of: {symbol: industry}."""

    def __init__(self, closes: dict, industry_of: dict, nifty: pd.Series | None, bars: int = 300):
        cols = {s: c.dropna().iloc[-bars:] for s, c in closes.items() if c is not None and len(c.dropna())}
        m = pd.DataFrame(cols).sort_index() if cols else pd.DataFrame()
        m = m[~m.index.duplicated(keep="last")] if len(m) else m
        self.m = m.ffill(limit=5) if len(m) else m
        self.last = self.m.iloc[-1] if len(self.m) else pd.Series(dtype=float)
        self.ind = {s: i for s, i in industry_of.items() if isinstance(i, str) and i and i.lower() != "nan"}
        self.nifty = nifty.dropna() if nifty is not None else None
        self._cache: dict = {}

    def ret(self, start) -> pd.Series:
        t = pd.Timestamp(start)
        if t not in self._cache:
            if not len(self.m):
                self._cache[t] = pd.Series(dtype=float)
            else:
                i = int(np.count_nonzero(pd.DatetimeIndex(self.m.index) <= t)) - 1
                base = cast(pd.Series, self.m.iloc[max(i, 0)])
                r = cast(pd.Series, (self.last / base - 1) * 100)
                self._cache[t] = cast(pd.Series, r.loc[base.gt(0) & r.notna()])
        return self._cache[t]

    def nifty_ret(self, start) -> float | None:
        n = self.nifty
        if n is None or not len(n):
            return None
        b = cast(pd.Series, n.loc[pd.DatetimeIndex(n.index) <= _ts(start)])
        return None if not len(b) else (float(n.iloc[-1]) / float(b.iloc[-1]) - 1) * 100

    def typical(self, start) -> tuple[float | None, int]:
        r = self.ret(start)
        return (float(r.median()), len(r)) if len(r) >= 20 else (None, len(r))

    def industry(self, sym: str, start) -> tuple[float | None, int]:
        ind = self.ind.get(sym)
        if not ind:
            return None, 0
        r = self.ret(start)
        peers = cast(pd.Series, r.loc[[s for s in r.index if s != sym and self.ind.get(s) == ind]])
        return (float(peers.median()), len(peers)) if len(peers) >= MIN_PEERS else (None, len(peers))


# ------------------------------------------------------------------ 4. evidence for the stock-specific part
def _in(d, start, end) -> bool:
    d = str(d or "")[:10]
    return bool(d) and str(start)[:10] <= d <= str(end)[:10]


def results_evidence(quarterly: list, filed: dict, start, end) -> list[dict]:
    """Weak quarters (profit -20% or worse, a swing to a loss, or revenue -10% or worse, year on year) whose results were
    filed in the window (filed {quarter end: date}; unknown filing date: a quarter that ended in the window)."""
    q = {str(r[0])[:10]: r for r in quarterly or [] if r and len(r) >= 3}
    out = []
    for qe in sorted(q):
        f = filed.get(qe)
        if not (_in(f, start, end) if f else _in(qe, start, end)):
            continue
        ya = (date.fromisoformat(qe) - timedelta(days=365)).isoformat()
        prev = next((q[k] for k in q if abs((date.fromisoformat(k) - date.fromisoformat(ya)).days) <= 5), None)
        if not prev:
            continue
        rev, pat, rev0, pat0 = q[qe][1], q[qe][2], prev[1], prev[2]
        bits = []
        if pat is not None and pat0 is not None:
            if pat0 > 0 and pat <= 0:
                bits.append(f"a loss of ₹{abs(pat):,.0f} cr against a ₹{pat0:,.0f} cr profit a year earlier")
            elif pat0 > 0 and (pat / pat0 - 1) * 100 <= RESULT_PAT:
                bits.append(f"profit down {abs(pat / pat0 - 1) * 100:.0f}% year on year (₹{pat:,.0f} cr vs ₹{pat0:,.0f} cr)")
            elif pat0 < 0 and pat < pat0:
                bits.append(f"loss widened to ₹{abs(pat):,.0f} cr from ₹{abs(pat0):,.0f} cr")
        if rev and rev0 and rev0 > 0 and (rev / rev0 - 1) * 100 <= RESULT_REV:
            bits.append(f"revenue down {abs(rev / rev0 - 1) * 100:.0f}% year on year")
        if bits:
            when = f"results {fd(f)}" if f else f"results for the quarter to {fd(qe)}"
            out.append({"kind": "results", "date": f or qe, "text": f"{fq(qe)} {' and '.join(bits)} ({when})", "w": 3})
    return out[-2:]


def evidence(ctx: dict, start, end) -> list[dict]:
    """Dated facts in the window, strongest first. ctx keys (all optional): quarterly [[qe, rev, pat, ...]], filed {qe: date},
    events [{date, type, sev, text, url}], false_alarms {url}, downgrade {date, rating, agency, url}, promoter [{date,
    promoter_pct}], shp {quarter end: {fii, mf, pledge}}, pit [[date, category, buy/sell, mode, qty, value, type]],
    pref [[allotment date, price, shares, amount, type]], bulk [{date, client, side, qty, price}], missed [{date, text, url}]."""
    out = results_evidence(ctx.get("quarterly") or [], ctx.get("filed") or {}, start, end)
    for p in ctx.get("missed") or []:
        if _in(p.get("date"), start, end):
            out.append({"kind": "guidance", "date": p["date"], "text": f"missed what management promised: {p.get('text')} (noted {fd(p['date'])})",
                        "u": p.get("url"), "w": 3})
    fa = set(ctx.get("false_alarms") or ())
    evs = [e for e in ctx.get("events") or [] if e.get("sev") in ("red", "watch") and _in(e.get("date"), start, end)
           and not (e.get("url") and e["url"] in fa)]
    evs.sort(key=lambda e: str(e.get("date")), reverse=True)  # newest first; red ones are taken before watch ones below
    for e in [e for e in evs if e["sev"] == "red"][:2] + [e for e in evs if e["sev"] == "watch"][:1]:
        out.append({"kind": "filing", "date": e["date"], "text": f"{e.get('type') or 'filing'} filed {fd(e['date'])}", "u": e.get("url"),
                    "label": _lower(str(e.get("type") or "a filing").split(" (")[0]),
                    "w": 3 if e["sev"] == "red" else 1})
    dn = ctx.get("downgrade")
    if dn and _in(dn.get("date"), start, end) and not any(x["kind"] == "filing" and "downgrade" in x["text"].lower() for x in out):
        out.append({"kind": "rating", "date": dn["date"], "text": f"credit rating downgraded to {dn.get('rating')} by {dn.get('agency')} ({fd(dn['date'])})",
                    "u": dn.get("url"), "w": 3})
    pr = sorted((x for x in ctx.get("promoter") or [] if x.get("promoter_pct") is not None), key=lambda x: str(x["date"]))
    base = [x for x in pr if str(x["date"]) <= str(start)[:10]]
    if base and pr and str(pr[-1]["date"]) > str(base[-1]["date"]):
        a, b = base[-1], pr[-1]
        if a["promoter_pct"] - b["promoter_pct"] >= HOLD_PTS:
            out.append({"kind": "promoter", "date": b["date"], "text": f"promoter stake {a['promoter_pct']:.1f}% to {b['promoter_pct']:.1f}% "
                        f"(quarters to {fd(a['date'])} and {fd(b['date'])})", "w": 2})
    sells = [r for r in ctx.get("pit") or [] if _in(r[0], start, end) and re.search("promoter", str(r[1]), re.I)
             and str(r[2]).lower().startswith("sell") and re.search("market", str(r[3]), re.I)]
    val = sum((r[5] or 0) for r in sells) / 1e7
    if val >= PROM_SELL_CR:
        out.append({"kind": "promoter", "date": max(r[0] for r in sells), "text": f"promoters sold ₹{val:,.1f} cr of shares in the market "
                    f"({len(sells)} trade(s), latest {fd(max(r[0] for r in sells))})", "w": 2})
    q = {k: v for k, v in (ctx.get("shp") or {}).items() if isinstance(v, dict) and "error" not in v}
    ds = sorted(q)
    b0 = [d for d in ds if d <= str(start)[:10]]
    if b0 and ds and ds[-1] > b0[-1]:
        a, b = q[b0[-1]], q[ds[-1]]
        for k, who in (("fii", "foreign investors"), ("mf", "mutual funds")):
            if a.get(k) is not None and b.get(k) is not None and a[k] - b[k] >= HOLD_PTS:
                out.append({"kind": "institutions", "date": ds[-1], "text": f"{who} cut their stake {a[k]:.1f}% to {b[k]:.1f}% "
                            f"(quarters to {fd(b0[-1])} and {fd(ds[-1])})", "w": 2})
        if a.get("pledge") is not None and b.get("pledge") is not None and b["pledge"] - a["pledge"] >= PLEDGE_PTS:
            out.append({"kind": "pledge", "date": ds[-1], "text": f"pledged promoter shares {a['pledge']:.1f}% to {b['pledge']:.1f}% "
                        f"(quarter to {fd(ds[-1])})", "w": 2})
    pf = [r for r in ctx.get("pref") or [] if _in(r[0], start, end)]
    if pf:
        r = max(pf, key=lambda r: r[0])
        out.append({"kind": "dilution", "date": r[0], "text": f"preferential allotment of {r[2] or 0:,.0f} shares at ₹{r[1] or 0:,.2f} ({fd(r[0])})", "w": 2})
    elif dl := [e for e in ctx.get("events_all") or [] if _in(e.get("date"), start, end) and _DILUTE.search(str(e.get("text") or ""))]:
        e = max(dl, key=lambda e: str(e["date"]))
        out.append({"kind": "dilution", "date": e["date"], "text": f"a filing on a share issue (QIP, preferential or rights) on {fd(e['date'])}",
                    "u": e.get("url"), "w": 1})
    bk = [b for b in ctx.get("bulk") or [] if _in(b.get("date"), start, end)]
    s_ = sum(b.get("qty") or 0 for b in bk if str(b.get("side", "")).upper() == "SELL")
    b_ = sum(b.get("qty") or 0 for b in bk if str(b.get("side", "")).upper() == "BUY")
    if s_ > b_:
        last = max(b["date"] for b in bk if str(b.get("side", "")).upper() == "SELL")
        out.append({"kind": "bulk", "date": last, "text": f"bulk or block sales of {s_:,.0f} shares against {b_:,.0f} bought (latest {fd(last)})", "w": 1})
    out.sort(key=lambda x: str(x["date"]), reverse=True)  # newest first within each weight (code review, 30 Nov 2026)
    return sorted(out, key=lambda x: -x["w"])


def panic(close: pd.Series, volume: pd.Series | None, start, filing_days: set, deliv: dict | None = None) -> list[dict]:
    """Down days in the window of 5%+ on 3x the 50-day average volume, with no filing that day or the day before / after.
    deliv {date: delivery %}: when the day has a figure, it must be at or above the stock's own average to count."""
    if volume is None or close is None:
        return []
    df = cast(pd.DataFrame, pd.concat([close.rename("c"), volume.rename("v")], axis=1).dropna())
    if len(df) < 60:
        return []
    days = [_ts(x) for x in df.index]
    cl, vo = cast(pd.Series, df["c"]), cast(pd.Series, df["v"])
    r = cast(pd.Series, cl.pct_change() * 100)
    avg = cast(pd.Series, vo.shift(1).rolling(50, min_periods=30).mean())
    dv = {str(k)[:10]: float(x) for k, x in (deliv or {}).items() if x is not None}
    dmean = sum(dv.values()) / len(dv) if len(dv) >= 20 else None
    out = []
    for i, d in enumerate(days):
        if d <= _ts(start):
            continue
        rd, ad, vd = float(r.iloc[i]), float(avg.iloc[i]), float(vo.iloc[i])
        if not (rd <= PANIC_DAY and ad == ad and ad > 0 and vd >= PANIC_VOL * ad):
            continue
        if any(str((d + timedelta(days=k)).date()) in filing_days for k in (-1, 0, 1)):
            continue
        x = dv.get(str(d.date()))
        if x is not None and dmean is not None and x < dmean:
            continue
        out.append({"date": str(d.date()), "ret": rd, "vol_x": vd / ad, "deliv": x, "deliv_avg": dmean})
    return out


def derating(close: pd.Series, start, pe_now, quarterly: list) -> dict | None:
    """P/E then and now with trailing profit held: profit of the 4 quarters known at the window start (quarter end + 45 days)
    vs the latest 4; P/E then = P/E now x (price then / price now) x (profit now / profit then), the share count assumed equal."""
    if not pe_now or pe_now <= 0:
        return None
    q = sorted((str(r[0])[:10], r[2]) for r in quarterly or [] if r and len(r) >= 3 and r[2] is not None)
    sd = _ts(start).date()
    known = [i for i, (qe, _) in enumerate(q) if date.fromisoformat(qe) + timedelta(days=45) <= sd]
    if not known or known[-1] < 3 or len(q) < 4:
        return None
    t0 = sum(x for _, x in q[known[-1] - 3:known[-1] + 1])
    t1 = sum(x for _, x in q[-4:])
    if t0 <= 0 or t1 < EARN_HELD * t0:
        return None
    c = _pos(close)
    p0 = float(c.loc[pd.DatetimeIndex(c.index) <= _ts(start)].iloc[-1])
    p1 = float(c.iloc[-1])
    pe0 = pe_now * (p0 / p1) * (t1 / t0)
    if pe_now > DERATE * pe0:
        return None
    return {"pe0": pe0, "pe1": pe_now, "pat0": t0, "pat1": t1, "q0": q[known[-1]][0], "q1": q[-1][0]}


# ------------------------------------------------------------------ 5. classify and write the line
def explain(close: pd.Series, *, moves: Moves, sym: str, large: bool = False, volume: pd.Series | None = None,
            ctx=None, actions=None, candidates=None, demergers=None, research: dict | None = None, today=None) -> dict | None:
    """One stock -> {cls, line, window, parts, evidence, ...} or None when the price is not broken. ctx: dict or a callable
    returning it (read only when the stock-specific part needs evidence): evidence() keys plus events_all, deliv, pe_now."""
    b = broken(close)
    if not b:
        return None
    start, end = b["hi_at"], b["end"]
    win = f"since its 52-week high close ({fd(start)})"
    res: dict[str, Any] = {"cls": None, "window": [str(start.date()), str(end.date())], "broken": b["why"], "parts": {}, "evidence": []}
    sm = seam(close, start, actions, candidates, demergers)
    if sm:
        res.update(cls="possible price-data error", seam={"date": str(sm["date"].date()), "move_pct": round(sm["move"], 1), "ratio": sm["ratio"]},
                   line=f"Possible price-data error: a one-day move of {pc(sm['move'])} on {fd(sm['date'])} {sm['why']} (x{sm['ratio']:g}); "
                        "the fall is not explained until the prices are checked.")
        return res
    S = b["ret"]
    nifty = moves.nifty_ret(start)
    typ, n_u = moves.typical(start)
    ind, n_i = moves.industry(sym, start)
    mkt = nifty if large and nifty is not None else typ if typ is not None else nifty
    peers = ind if ind is not None else mkt
    parts: dict[str, Any] = {k: (round(x, 1) if x is not None else None) for k, x in (("stock", S), ("nifty50", nifty), ("typical", typ), ("industry", ind),
                                                                              ("market", mkt))}
    parts.update(peers=n_i, universe=n_u, market_is="Nifty 50" if large and nifty is not None else "typical stock")
    res["parts"] = parts
    if peers is not None:
        res["parts"]["specific"] = round(S - peers, 1)
    ctxt = [f"industry {pc(ind)} across {n_i} peers" if ind is not None else None,
            f"Nifty 50 {pc(nifty)}" if nifty is not None else None, f"typical stock {pc(typ)}" if typ is not None else None]
    ctxt_s = ", ".join(x for x in ctxt if x)
    head = f"down {abs(S):.0f}% {win}" + (f"; {ctxt_s}" if ctxt_s else "")
    share = peers / S if peers is not None and S < 0 else 0.0  # the peers' fall as a share of the stock's
    if peers is not None and peers <= PEER_FALL and ((S - peers >= -GAP_PTS and share >= 0.5) or share >= PEER_SHARE):
        ms = mkt / ind if ind is not None and mkt is not None and ind < 0 and mkt < 0 else (1.0 if ind is None else 0.0)
        res["parts"]["market_share_of_industry"] = round(min(ms, 1.0), 2)
        lead = "Mostly the market" if ms >= 2 / 3 else "Mostly market and industry" if ms >= 1 / 3 else "Mostly its industry"
        res.update(cls="market-driven" if ms >= 0.5 else "industry-driven", line=f"{lead}: {head}.")
        return res
    gap = (f", {abs(S - peers):.0f} points more than its {'industry' if ind is not None else 'market'}" if peers is not None and S - peers < 0 else "")
    head2 = f"down {abs(S):.0f}% {win}{gap}" + (f" ({ctxt_s})" if ctxt_s else "")
    c: dict = cast(dict, (ctx() if callable(ctx) else ctx) or {})
    ev = evidence(c, start, end)
    strong = [e for e in ev if e["w"] >= 2]

    def company(use):
        top = use[:2]
        why = top[0].get("label") or _CAUSE[top[0]["kind"]]
        res.update(cls=f"company-specific: {why}", cause=top[0]["kind"],
                   evidence=[{k: e.get(k) for k in ("kind", "date", "text", "u") if e.get(k)} for e in ev[:6]],
                   line=f"Company-specific, {why}: {head2}. " + "; ".join(e["text"][:1].upper() + e["text"][1:] for e in top) + ".")
        u = next((e.get("u") for e in top if e.get("u")), None)
        if u:
            res["u"] = u
        return res
    if strong:  # results, a red filing, a rating downgrade, promoter / institutional selling, pledging, an allotment
        return company(strong)
    filing_days = {str(e.get("date"))[:10] for e in c.get("events_all") or c.get("events") or []}
    pn = panic(close, volume, start, filing_days, c.get("deliv"))
    if len(pn) >= 2 or any(p["ret"] <= PANIC_BIG for p in pn):
        w = min(pn, key=lambda p: p["ret"])
        dl = f", delivery {w['deliv']:.0f}% vs {w['deliv_avg']:.0f}% usual" if w.get("deliv") is not None and w.get("deliv_avg") else ""
        res.update(cls="panic selling (no filing)", evidence=[{"kind": "volume", **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in p.items()}} for p in pn[:6]],
                   line=f"Heavy selling with no filing: {head2}. {len(pn)} sharp fall(s) on very high volume with no filing that day; "
                        f"the largest {pc(w['ret'])} on {fd(w['date'])} on {w['vol_x']:.1f} times its usual volume{dl}.")
        return res
    dr = derating(close, start, c.get("pe_now"), c.get("quarterly") or [])
    if dr:
        res.update(cls="de-rating, earnings intact", derating={k: (round(v, 1) if isinstance(v, float) else v) for k, v in dr.items()},
                   line=f"Valuation fell, earnings held: {head2}. P/E about {dr['pe0']:.0f} then and {dr['pe1']:.0f} now, while profit over the "
                        f"last 4 quarters was ₹{dr['pat1']:,.0f} cr (to {fd(dr['q1'])}) against ₹{dr['pat0']:,.0f} cr (to {fd(dr['q0'])}).")
        return res
    if ev:  # weaker facts only: a watch filing, a share issue filed, net bulk sales
        return company(ev)
    res.update(cls="unexplained", line=f"Unexplained: {head2}, with no filing, result or holding change we can see.", head=head2)
    r = research_for(research, start, today)
    if r:
        why = r["why"].rstrip(".")
        # an answer of the free models (narrativ/pblane.py, owner 1 Dec 2026) says so: not confirmed by Narrativ.ai
        who = (f"Read by a free AI model ({fd(r['date'])}), not confirmed by Narrativ.ai" if r.get("by") == "free"
               else f"Research ({fd(r['date'])})")
        res.update(cls=f"researched: {r['cause']}", research={k: r.get(k) for k in ("date", "cause", "why", "quote", "source", "by") if r.get(k)},
                   line=f"{who}, {r['cause']}: {why}. {head2[:1].upper() + head2[1:]}.")
        if r.get("source"):
            res["u"] = r["source"]
    return res


_CAUSE = {"results": "weak results", "guidance": "missed guidance", "filing": "a filing", "rating": "rating downgrade",
          "promoter": "promoter selling", "institutions": "institutions selling", "pledge": "pledged shares", "dilution": "new shares issued",
          "bulk": "bulk sales"}


def research_for(pb: dict | None, start, today) -> dict | None:
    """Claude's verified price_break entry when recent (RESEARCH_DAYS) and dated in the current fall's window."""
    if not pb or not pb.get("date") or pb.get("cause") not in CAUSES:
        return None
    d = str(pb["date"])[:10]
    t = today or date.today()
    try:
        age = (t - date.fromisoformat(d)).days
    except ValueError:
        return None
    return pb if 0 <= age <= RESEARCH_DAYS and d >= str(pd.Timestamp(start).date()) else None


def item(res: dict) -> dict:
    """The Momentum level item (funnel.it shape: id, n, m, v, note, u) plus the facts behind it for the database."""
    parts = res.get("parts") or {}
    note = f"{INFO}. Closing prices, {fd(res['window'][0])} to {fd(res['window'][1])}" + (
        f"; market = {parts.get('market_is')}, industry = median of {parts.get('peers')} peers" if parts.get("industry") is not None else
        f"; market = {parts.get('market_is')}" if parts.get("market_is") else "") + "."
    d = {"id": ID, "n": NAME, "m": None, "v": res["line"], "note": note, "cls": res["cls"], "window": res["window"],
         "parts": parts or None, "evidence": res.get("evidence") or None, "broken": res.get("broken")}
    for k in ("seam", "derating", "research", "cause"):
        if res.get(k):
            d[k] = res[k]
    if res.get("u"):
        d["u"] = res["u"]
    return {k: x for k, x in d.items() if x is not None or k == "m"}  # m stays (None): level code reads i["m"]


def apply(L: dict, res: dict | None) -> None:
    """Adds the PB item to L["mom"] in place: the level's tier, score, coverage, live count and why stay as they are."""
    if res and L.get("mom") is not None:
        L["mom"]["items"] = list(L["mom"].get("items") or []) + [item(res)]


# ------------------------------------------------------------------ 6. research queue
def good(L: dict) -> bool:
    """A good stock for the research order: Quality tier 1-2 and not removed at Stability."""
    return (L.get("qual") or {}).get("t") in (1, 2) and not (L.get("surv") or {}).get("out")


def to_research(results: dict, levels: dict, priority: dict) -> list[tuple[str, bool]]:
    """Unexplained falls to research, no cap (owner, 30 Nov 2026: "i dont want hard cap on the queue limits"): good stocks
    first, then the rest, each by priority (highest first). [(symbol, good)]. A recent price_break research is already shown
    (class 'researched: ...'), so it is not queued again."""
    # also a fall whose next look is due (run.py sets `look_due`; narrativ/pblooks.py) and a fall held as "no reason found",
    # which the feed serves only when a document is filed after its last research (issue log b7923a00e1)
    # and a fall the free models answered that Claude must look at (`claude_check`, run.py; narrativ/pblane.py decide)
    un = [s for s, r in results.items() if r and (r.get("cls") in ("unexplained", NO_REASON_CLS) or r.get("look_due")
                                                  or r.get("claude_check"))]
    return sorted(((s, good(levels.get(s) or {})) for s in un), key=lambda x: (not x[1], -(priority.get(x[0]) or 0), x[0]))


def since_field(res: dict) -> dict:
    """{"price_break_since": the fall's window start} for the queue item (the research packs job lists the stock's
    announcements from that day; the feed reads whether a price_break research belongs to this fall), or {}."""
    w = res.get("window") or []
    return {"price_break_since": str(w[0])[:10]} if w and w[0] else {}


def reason(res: dict, good_: bool) -> str:
    """Queue reason (starts with "price broken": narrativ/requeue.py reads the group from it)."""
    return (f"price broken with no visible cause{' (a good stock: Quality strong, Stability passed)' if good_ else ''}: {res['line']} "
            f"Find why it fell since {fd(res['window'][0])} (filings, results, call, credible news) and record price_break "
            "(RESEARCH.md 'Why the price is down'): date, cause real problem / sentiment / market / still unknown, why, verbatim quote and source")


def verify(pb, check) -> tuple[dict | None, str | None]:
    """narrativ/verify.py: a price_break entry -> (verified entry, None) or (None, reason). check(item, keys) is verify.check."""
    if not isinstance(pb, dict):
        return None, "price_break must be an object"
    if pb.get("cause") not in CAUSES:
        return None, f"cause must be one of {', '.join(CAUSES)}"
    if not str(pb.get("date") or "")[:10] or not str(pb.get("why") or "").strip():
        return None, "date and why (one line) are needed"
    read = [u for u in pb.get("read") or [] if str(u).startswith("http")]
    if pb["cause"] == "still unknown" and not pb.get("quote"):
        if not read:
            return None, "read must list the documents searched (urls)"
    else:
        w = check(pb, ("why",))
        if w:
            return None, w
    return {k: pb.get(k) for k in ("date", "cause", "why", "quote", "source", "read", "window") if pb.get(k)}, None
