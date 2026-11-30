"""Shadow Credibility score (owner, 30 Nov 2026: "credibility is built on promises delivery and effective use of cash without
equity dilution and skin in the game"; design agreed the same day: "yes go ahead", as a shadow test first).

Research only. Nothing in the pipeline, the app or the data the app reads uses these files: no score, level, gate, margin of
safety, conviction or decision changes. run.py calls `step` after the forward ledger is written (fail-soft: an error prints
and the run goes on); `python -m narrativ.credshadow --from-published` computes the same rows from the published files.

Credibility = promise delivery 40% + effective use of cash without dilution 30% + skin in the game 30%. Each part is 0-100
with its evidence in words; a part with no data is "not known" (never guessed) and the score is the weighted mean of the
known parts, with the number of parts it rests on.

  promise   Narrativ.ai's graded promises (`promises[].status`) and graded driver targets (`drivers[].outcome.status`,
            narrativ/promisehist.py, narrativ/overdue.py "grade"): delivered / beat 1, partly / delayed 0.5, missed 0;
            `unverified` and ungraded items do not count. Weight = size x recency. Size as the forward ledger sizes the item
            (data/ledger.json `material`): material 1.0, small 0.5; size unknown: the live rule's class weight (revenue /
            profit 1.0, other 0.5, funnel.credibility_w). Recency as funnel.credibility_w: settled in the last 365 days 1.0,
            older 0.5 (a promise's last update, else the day it was made; a target's outcome date, else its due date).
            Needs 2 graded items, as the live rule.
  cash      Non-lenders: return on the capital added over 3 years (2 when only 2 full years are filed): incremental ROCE =
            change in EBIT / change in capital employed (equity + borrowings + lease liabilities at 31 March), FY y0 to
            FY y1. When capital grew by less than 5% (little new capital) the FY y1 ROCE level is used; with no full-year
            balance sheets, the last-4-quarter ROCE (`roce_pct`); else incremental ROE, then ROE. Score from RET_PTS. Cash
            conversion (`cfo_to_ebitda_pct`, 3 full years) counts 25% where filed. Lenders (banks, NBFCs, HFCs, insurers):
            ROE (`roe_pct`) 75% + book value per share growth over the same years 25% (it nets out dilution).
            Dilution (`dilution_3y_pct`, Management C2 "shares +x% (3 years)") is penalised only when the return is weak
            (below WEAK): 2 points per 1% of new shares above 3%, at most 40. New shares that earn WEAK or more are not
            penalised (equity raised at a high price and well deployed shows up as a good return on the new capital).
  skin      Management C1 / C2 / C3 / C4 / G5 inputs (the same filings): promoter holding level (40 points: 50%+ 40,
            35-50% 30, 25-35% 20, 10-25% 10), promoter stake change over the shareholding quarters on record (20: down less
            than 1 point, or a minimum-public-shareholding sale, 20; down 1-5 points 10; more 0), promoter open-market trades
            in 12 months (20: net buying 20, none 10, net selling 0), promoter pledge (20: none 20, up to 10% of promoter
            shares 10, more 0). Score = points / points with data x 100; needs the holding level. No promoter group
            (professionally managed): the data has no holding of the managers themselves, so the part is not known and
            the other two parts are reweighted (said on the row).

Compared with live, per stock: funnel.credibility_w (promises only; the margin of safety ratio and "credibility below 35%:
no buy"), Management C6 "promises kept". `mos_check` replays the decision's margin-of-safety step with either credibility.
Files: data/credibility_shadow.jsonl (one line per data date, compact arrays; evidence words only for the stocks the report
names) and data/credibility_shadow.md (written with each line). BENCHMARK.md "Credibility shadow test".
"""
import argparse
import json
import re
from datetime import date
from pathlib import Path

from . import funnel as FN
from . import metrics as MX
from .ledger import item_id

FILE = Path("data/credibility_shadow.jsonl")
REPORT = Path("data/credibility_shadow.md")
RULE = "credibility shadow v1 (2026-11-30)"
WEIGHTS = {"promise": 40, "cash": 30, "skin": 30}
PARTS = ("promise", "cash", "skin")
GRADED = ("delivered", "beat", "partly", "missed", "delayed")
MIN_GRADED = 2
SIZE_W = {1: 1.0, 0: 0.5}
WEAK = 12.0                 # % return on new capital below which share dilution is penalised
NEW_CAP_MIN = 0.05          # capital employed must grow 5%+ for an incremental return to be read
RET_PTS = ((0.0, 0.0), (12.0, 50.0), (20.0, 80.0), (30.0, 100.0))       # return % -> points
CONV_PTS = ((30.0, 0.0), (50.0, 50.0), (80.0, 100.0))                    # cash from operations / EBITDA % -> points
BVPS_PTS = ((0.0, 0.0), (10.0, 50.0), (20.0, 100.0))                     # book value per share growth % a year -> points
DIL_FREE, DIL_PER_PCT, DIL_CAP = 3.0, 2.0, 40.0
COLS = ["score", "parts", "promise", "cash", "skin", "live_w", "c6", "mos_live", "mos_shadow", "d", "label"]
TOP = 10
KEEP_DAYS = 60              # lines kept in FILE (the test runs 2 to 4 weeks; about 130 KB a line at 1,800 stocks)


def _d(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def interp(x: float, pts) -> float:
    """Piecewise linear through `pts` ((x, y) ascending), flat outside."""
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def _part(score, why: str, **extra) -> dict:
    return {"score": None if score is None else int(round(max(0.0, min(100.0, score)))), "why": why, **extra}


# ---------------------------------------------------------------- part 1: promise delivery
def material_map(ledger: dict | None) -> dict:
    """{ledger item id: 1 / 0} from data/ledger.json (items whose size is unknown are left out)."""
    return {x["id"]: x["material"] for x in (ledger or {}).get("items") or [] if x.get("material") in (0, 1)}


def promise_items(sym: str, th: dict | None, today: date, material: dict) -> list[dict]:
    """Graded promises and driver targets with their weights. `unverified` and ungraded items are not returned."""
    th = th or {}
    out = []
    for p in th.get("promises") or []:
        st = p.get("status")
        if st not in GRADED or not p.get("promise"):
            continue
        last = ((p.get("updates") or [{}])[-1] or {}).get("date") or p.get("made_on")
        out.append({"kind": "promise", "status": st, "date": last, "text": p["promise"],
                    "size": material.get(item_id(sym, "promise", [p.get("id") or p["promise"]])),
                    "cls": 1.0 if FN.promise_metric(p) in ("revenue", "profit") else 0.5})
    for d in th.get("drivers") or []:
        oc = d.get("outcome") or {}
        st = oc.get("status")
        if st not in GRADED or not d.get("text"):
            continue
        out.append({"kind": "target", "status": st, "date": oc.get("date") or d.get("due"), "text": d["text"],
                    "size": material.get(item_id(sym, "claude", [d["text"], d.get("due")])),
                    "cls": 1.0 if FN.promise_metric({"promise": d["text"]}) in ("revenue", "profit") else 0.5})
    for x in out:
        dd = _d(x["date"])
        x["recent"] = dd is not None and (today - dd).days <= 365
        x["w"] = (SIZE_W[x["size"]] if x["size"] in SIZE_W else x["cls"]) * (1.0 if x["recent"] else 0.5)
        x["pts"] = 1.0 if x["status"] in ("delivered", "beat") else 0.5 if x["status"] in ("partly", "delayed") else 0.0
    return out


def promise_part(sym: str, th: dict | None, today: date, material: dict) -> dict:
    xs = promise_items(sym, th, today, material)
    n = len(xs)
    if n < MIN_GRADED:
        return _part(None, f"not known: {n} graded promise or target (needs {MIN_GRADED})", n=n)
    w = sum(x["w"] for x in xs)
    sc = sum(x["w"] * x["pts"] for x in xs) / w * 100
    kept = sum(1 for x in xs if x["status"] in ("delivered", "beat"))
    half = sum(1 for x in xs if x["status"] in ("partly", "delayed"))
    miss = sum(1 for x in xs if x["status"] == "missed")
    np_, nt = sum(1 for x in xs if x["kind"] == "promise"), sum(1 for x in xs if x["kind"] == "target")
    mat, small = sum(1 for x in xs if x["size"] == 1), sum(1 for x in xs if x["size"] == 0)
    old = sum(1 for x in xs if not x["recent"])
    why = (f"{np_} promise{'s' if np_ != 1 else ''} + {nt} target{'s' if nt != 1 else ''} graded: {kept} delivered or beat, "
           f"{half} partly or delayed, {miss} missed; size: {mat} material, {small} small, {n - mat - small} unknown"
           + (f"; {old} settled over a year ago (half weight)" if old else ""))
    return _part(sc, why, n=n)


# ---------------------------------------------------------------- part 2: effective use of cash without dilution
def capital_returns(fin: dict | None, lender: bool) -> dict | None:
    """Full-year returns on the capital added from FY y0 to FY y1 (y1 = latest full year with a 31 March balance sheet,
    y0 = y1 - 3, else y1 - 2). Amounts in crore. None when fewer than two such years are filed."""
    if not fin or not fin.get("quarters"):
        return None
    s = MX.series(fin)
    if not s.get("q"):
        return None
    pat = MX._fy_values(s, "pat_owners")
    ebitda, dep = (({}, {}) if lender else (MX._fy_ebitda(s), MX._fy_values(s, "dep")))
    bs = {y: b for y in pat if (b := MX._bs_at(s, f"{y}-03-31"))}
    years = sorted(y for y in bs if y in pat)
    if len(years) < 2:
        return None
    y1 = years[-1]
    y0 = y1 - 3 if y1 - 3 in bs else y1 - 2 if y1 - 2 in bs else None
    if y0 is None:
        return None
    out: dict = {"y0": y0, "y1": y1}

    def eq(b):
        return b.get("equity_owners") or b.get("equity") or 0.0
    e0, e1 = eq(bs[y0]), eq(bs[y1])
    out.update({"eq0": MX._cr(e0), "eq1": MX._cr(e1), "pat0": MX._cr(pat[y0]), "pat1": MX._cr(pat[y1])})
    if e0 > 0 and e1 - e0 > NEW_CAP_MIN * e0:
        out["inc_roe"] = (pat[y1] - pat[y0]) / (e1 - e0) * 100
    if e1 > 0:
        out["roe1"] = pat[y1] / e1 * 100
    if not lender and y0 in ebitda and y1 in ebitda and y0 in dep and y1 in dep:
        ce0, ce1 = e0 + MX._debt_cash(bs[y0])[0], e1 + MX._debt_cash(bs[y1])[0]
        b0, b1 = ebitda[y0] - dep[y0], ebitda[y1] - dep[y1]
        out.update({"ebit0": MX._cr(b0), "ebit1": MX._cr(b1), "ce0": MX._cr(ce0), "ce1": MX._cr(ce1)})
        if ce0 > 0 and ce1 - ce0 > NEW_CAP_MIN * ce0:
            out["inc_roce"] = (b1 - b0) / (ce1 - ce0) * 100
        if ce1 > 0:
            out["roce1"] = b1 / ce1 * 100
    p0, p1 = s["q"].get(f"{y0}-03-31") or {}, s["q"].get(f"{y1}-03-31") or {}
    f0, f1 = (p0.get("q") or {}).get("fv"), (p1.get("q") or {}).get("fv")
    adj0 = p0["shares"] * f0 / f1 if p0.get("shares") and f0 and f1 else None  # split-adjusted share count at FY y0
    # the range metrics.dilution_3y_pct trusts: a bonus issue (more shares, same face value) or a bad count falls outside
    if adj0 and p1.get("shares") and 0.8 <= p1["shares"] / adj0 <= 1.25 and e0 > 0 and e1 > 0:
        out["bvps_cagr"] = ((e1 / p1["shares"]) / (e0 / adj0)) ** (1 / (y1 - y0)) * 100 - 100
        out["shares_chg"] = (p1["shares"] / adj0 - 1) * 100
    return out


def _fy(y) -> str:
    return f"FY{int(y) % 100:02d}"


def cash_part(Mx: dict | None, fin: dict | None, lender: bool) -> dict:
    Mx = Mx or {}
    cr = capital_returns(fin, lender)
    roe, roce = MX.val(Mx, "roe_pct"), MX.val(Mx, "roce_pct")
    conv, dil = MX.val(Mx, "cfo_to_ebitda_pct"), MX.val(Mx, "dilution_3y_pct")
    bits: list[str] = []
    ret = ret_what = None
    second = None  # (score, words) of the 25% element
    if lender:
        if roe is not None:
            ret, ret_what = roe, f"ROE {roe:.1f}% (last 4 quarters)"
        elif cr and cr.get("roe1") is not None:
            ret, ret_what = cr["roe1"], f"{_fy(cr['y1'])} ROE {cr['roe1']:.1f}%"
        if cr and cr.get("bvps_cagr") is not None:
            g = cr["bvps_cagr"]
            second = (interp(g, BVPS_PTS), f"book value per share {g:+.1f}% a year {_fy(cr['y0'])}-{_fy(cr['y1'])}"
                      f" (shares {cr['shares_chg']:+.1f}%)")
    else:
        if cr and cr.get("inc_roce") is not None:
            ret = cr["inc_roce"]
            ret_what = (f"return on new capital {ret:.1f}%: EBIT ₹{cr['ebit0']:,.0f} cr to ₹{cr['ebit1']:,.0f} cr on capital "
                        f"employed ₹{cr['ce0']:,.0f} cr to ₹{cr['ce1']:,.0f} cr, {_fy(cr['y0'])}-{_fy(cr['y1'])}")
        elif cr and cr.get("roce1") is not None:
            ret = cr["roce1"]
            ret_what = (("capital employed not positive at the start" if cr["ce0"] <= 0 else "little new capital")
                        + f" (capital employed ₹{cr['ce0']:,.0f} cr to ₹{cr['ce1']:,.0f} cr, {_fy(cr['y0'])}-{_fy(cr['y1'])}): "
                        f"{_fy(cr['y1'])} ROCE {ret:.1f}% used")
        elif roce is not None:
            ret, ret_what = roce, f"ROCE {roce:.1f}% (last 4 quarters; no full-year balance sheets 3 years apart)"
        elif cr and cr.get("inc_roe") is not None:
            ret = cr["inc_roe"]
            ret_what = f"return on new equity {ret:.1f}% ({_fy(cr['y0'])}-{_fy(cr['y1'])})"
        elif roe is not None:
            ret, ret_what = roe, f"ROE {roe:.1f}% (last 4 quarters)"
        if conv is not None:
            second = (interp(conv, CONV_PTS), f"cash from operations {conv:.0f}% of EBITDA (full years)")
    if ret is None:
        return _part(None, "not known: no return on capital filed (" + ("ROE" if lender else "ROCE, ROE") + ")")
    base = interp(ret, RET_PTS)
    bits.append(ret_what or "")
    sc = base if second is None else 0.75 * base + 0.25 * second[0]
    if second:
        bits.append(second[1])
    span = "3 years"
    if dil is None and cr and cr.get("shares_chg") is not None:  # Management C2's figure first; else the full-year share counts
        dil, span = cr["shares_chg"], f"{_fy(cr['y0'])}-{_fy(cr['y1'])} share count"
    if dil is not None:
        if ret < WEAK and dil > DIL_FREE:
            pen = min(DIL_CAP, DIL_PER_PCT * (dil - DIL_FREE))
            sc -= pen
            bits.append(f"shares {dil:+.1f}% ({span}) with a weak return (below {WEAK:.0f}%): -{pen:.0f}")
        elif dil > DIL_FREE:
            bits.append(f"shares {dil:+.1f}% ({span}), not penalised: the return is {WEAK:.0f}% or more")
        else:
            bits.append(f"shares {dil:+.1f}% ({span})")
    else:
        bits.append("share count change not filed")
    return _part(sc, "; ".join(bits), ret=round(ret, 1), lender=lender)


# ---------------------------------------------------------------- part 3: skin in the game (Management level inputs)
_NUM = r"[\d,]+(?:\.\d+)?"


def skin_inputs(items: list[dict] | None) -> dict:
    """The promoter inputs as the Management level shows them (C1, C2, C3, C4, G5; funnel.management)."""
    by = {i.get("id"): i for i in items or []}
    out: dict = {"no_promoter": False}
    c1 = by.get("C1") or {}
    if c1.get("v") == "no promoter group":
        out["no_promoter"] = True
        return out
    m = re.fullmatch(rf"({_NUM})%", str(c1.get("v") or "")) if c1.get("m") is not None else None
    out["holding"] = float(m.group(1).replace(",", "")) if m else None
    m = re.search(r"promoter ([+-]?\d+(?:\.\d+)?) pts \((\d+) quarters\)", str((by.get("C2") or {}).get("v") or ""))
    if m:
        out["change"], out["change_q"] = float(m.group(1)), int(m.group(2))
    g5 = by.get("G5") or {}
    m = re.search(rf"({_NUM})% → ({_NUM})%", str(g5.get("v") or ""))
    if m and g5.get("m") is not None:
        out["g5"] = (float(m.group(1)), float(m.group(2)))
        out["mps"] = "minimum public shareholding" in str(g5.get("v"))
    c3 = by.get("C3") or {}
    if c3.get("m") is not None:
        v = str(c3.get("v") or "")
        m = re.search(rf"bought ₹({_NUM}) cr, sold ₹({_NUM}) cr \((\d+) trades?\)", v)
        if m:
            out["buy"], out["sell"], out["trades"] = float(m.group(1).replace(",", "")), float(m.group(2).replace(",", "")), int(m.group(3))
        elif "no open-market trades" in v:
            out["buy"], out["sell"], out["trades"] = 0.0, 0.0, 0
    c4 = by.get("C4") or {}
    if c4.get("m") is not None:
        v = str(c4.get("v") or "")
        m = re.search(rf"({_NUM})% of promoter shares pledged", v)
        out["pledge"] = 0.0 if v == "none pledged" else float(m.group(1)) if m else None
    return out


def skin_part(items: list[dict] | None) -> dict:
    x = skin_inputs(items)
    if x["no_promoter"]:
        return _part(None, "not known: no promoter group (professionally managed) and the data has no holding of the managers "
                           "themselves; the other parts are reweighted", no_promoter=True)
    p = x.get("holding")
    if p is None:
        return _part(None, "not known: promoter holding not filed")
    got, avail = (40 if p >= 50 else 30 if p >= 35 else 20 if p >= 25 else 10 if p >= 10 else 0), 40
    bits = [f"promoter holding {p:.1f}%"]
    if x.get("change") is not None:
        d = x["change"]
        got += 20 if d > -1 else 10 if d >= -5 else 0
        avail += 20
        bits.append(f"stake {d:+.1f} pts over {x['change_q']} quarters")
    elif x.get("g5"):
        a, b = x["g5"]
        d = b - a
        got += 20 if d > -1 or x.get("mps") else 10 if d >= -5 else 0
        avail += 20
        bits.append(f"stake {a:.1f}% to {b:.1f}% in 12 months" + (" (minimum public shareholding sale)" if x.get("mps") else ""))
    if x.get("trades") is not None:
        net = x["buy"] - x["sell"]
        got += 20 if net > 0 else 10 if net == 0 else 0
        avail += 20
        bits.append("no promoter open-market trades (12 months)" if not x["trades"] else
                    f"promoters bought ₹{x['buy']:,.2f} cr, sold ₹{x['sell']:,.2f} cr in the open market (12 months)")
    if x.get("pledge") is not None:
        pl = x["pledge"]
        got += 20 if pl == 0 else 10 if pl <= 10 else 0
        avail += 20
        bits.append("no pledge" if pl == 0 else f"{pl:.1f}% of promoter shares pledged")
    miss = [w for k, w in (("change", "stake change"), ("trades", "insider trades"), ("pledge", "pledge"))
            if x.get(k) is None and not (k == "change" and x.get("g5"))]
    return _part(got / avail * 100, "; ".join(bits) + (f" ({', '.join(miss)} not filed)" if miss else ""))


# ---------------------------------------------------------------- the score and the live comparison
def combine(parts: dict) -> tuple[int | None, int]:
    known = [k for k in PARTS if (parts.get(k) or {}).get("score") is not None]
    if not known:
        return None, 0
    w = sum(WEIGHTS[k] for k in known)
    return int(round(sum(WEIGHTS[k] * parts[k]["score"] for k in known) / w)), len(known)


def need_of(cp) -> float | None:
    """The price / base-case ratio the decision needs at this credibility (funnel.decision: MOS, MOS_UNKNOWN); None = no buy."""
    return FN.MOS_UNKNOWN if cp is None else next((r for lo, r in FN.MOS if cp >= lo), None)


def mos_check(cp, price, base, val_t) -> bool:
    """funnel.decision's margin-of-safety step with credibility `cp` (True = the price leaves the margin this record needs)."""
    need = need_of(cp)
    if base and price:
        return need is not None and price / base <= need
    return need is not None and (val_t in (1, 2) or (val_t == 3 and (cp is None or cp >= 50)))


def reached_mos(dec: dict | None) -> bool:
    """True when the live decision got to the margin-of-safety step (its reasons carry the step's line)."""
    return any(("× base case ₹" in str(w)) or str(w).startswith("No price scenarios yet") for w in (dec or {}).get("why") or [])


def c6_of(items: list[dict] | None):
    c6 = next((i for i in items or [] if i.get("id") == "C6"), None) or {}
    return c6.get("m"), c6.get("v")


def label_change(dec: dict | None, mos_live, mos_shadow, tiers) -> str | None:
    """How the live label would move if only the margin-of-safety result changed (funnel.decision steps 4 to 7): a Buy or
    Buy candidate that fails the shadow margin becomes a Hold; a Hold that passes it becomes a Buy candidate when Stability
    and Quality are tier 1-3, the forward direction is positive and the price trend is not down (the review and the Buy
    gates still apply). An integrity or bad-news hold decides before the margin and is never moved."""
    if mos_live is None or mos_live == mos_shadow:
        return None
    why = [str(w) for w in (dec or {}).get("why") or []]
    if any(w.startswith(("Integrity open", "Bad news filed")) for w in why):
        return None
    buyish = (dec or {}).get("d") in FN.BUY or (dec or {}).get("candidate") in FN.BUY
    if mos_live and not mos_shadow:
        return "Buy to Hold" if buyish else None
    surv, qual = tiers or (None, None)
    ok = (surv in (1, 2, 3) and qual in (1, 2, 3) and not any(w.startswith(("Forward direction not yet positive", "Price trend:"))
                                                            for w in why))
    return "Hold to Buy candidate" if ok and not buyish else None


def row(sym: str, th: dict | None, Mx: dict | None, fin: dict | None, lender: bool, mgmt_items: list[dict] | None,
        dec: dict | None, price, val_t, today: date, material: dict, tiers=None) -> dict:
    """One stock: the three parts, the score, and how the live rules compare. Reads its inputs, never changes them.
    `tiers`: (Stability tier, Quality tier) for label_change."""
    th = th or {}
    parts = {"promise": promise_part(sym, th, today, material), "cash": cash_part(Mx, fin, lender), "skin": skin_part(mgmt_items)}
    score, n = combine(parts)
    live = FN.credibility_w(th, today)
    live_w = live["pct"] if live else None
    sc = {c.get("name"): c.get("price") for c in (th.get("scan") or {}).get("scenarios") or []}
    reached = reached_mos(dec)
    ml = ms = None
    if reached:
        ml, ms = mos_check(live_w, price, sc.get("Base"), val_t), mos_check(score, price, sc.get("Base"), val_t)
    c6m, c6v = c6_of(mgmt_items)
    return {"sym": sym, "score": score, "parts_n": n, "parts": parts, "live_w": live_w, "live_due": live["due"] if live else 0,
            "c6": c6m, "c6_v": c6v, "need_live": need_of(live_w), "need_shadow": need_of(score), "reached": reached,
            "mos_live": ml, "mos_shadow": ms, "d": (dec or {}).get("d"), "cand": (dec or {}).get("candidate"),
            "label": label_change(dec, ml, ms, tiers)}


def compact(r: dict) -> list:
    b = lambda x: None if x is None else int(x)  # noqa: E731
    return [r["score"], r["parts_n"], *[r["parts"][k]["score"] for k in PARTS], r["live_w"], r["c6"], b(r["mos_live"]),
            b(r["mos_shadow"]), r["d"], r["label"]]


def changed(r: dict) -> bool:
    return r["reached"] and r["mos_live"] != r["mos_shadow"]


def _diff(r: dict) -> float:
    return abs(r["score"] - r["live_w"]) if r["score"] is not None and r["live_w"] is not None else -1


def biggest(rows: list[dict]) -> list[dict]:
    """The TOP biggest differences vs live credibility_w (stocks with both)."""
    return sorted((r for r in rows if _diff(r) >= 0), key=lambda r: (-_diff(r), r["sym"]))[:TOP]


def lowest_unknown(rows: list[dict]) -> list[dict]:
    """Where live has no credibility_w (margin of safety at MOS_UNKNOWN): the TOP lowest shadow scores at the MOS step."""
    return sorted((r for r in rows if r["reached"] and r["live_w"] is None and r["score"] is not None),
                  key=lambda r: (r["score"], r["sym"]))[:TOP]


def named(rows: list[dict]) -> list[dict]:
    """The stocks the report names: biggest differences vs live, the lowest scores where live has none, every decision that
    would change, every promise-part stock."""
    keep = ({r["sym"] for r in biggest(rows) + lowest_unknown(rows)} | {r["sym"] for r in rows if changed(r)}
            | {r["sym"] for r in rows if r["parts"]["promise"]["score"] is not None})
    return [r for r in rows if r["sym"] in keep]


def record(rows: list[dict], today: date, source: str) -> dict:
    return {"date": str(today), "rule": RULE, "source": source, "cols": COLS, "n": len(rows),
            "stocks": {r["sym"]: compact(r) for r in sorted(rows, key=lambda r: r["sym"])},
            "ev": {r["sym"]: {k: r["parts"][k]["why"] for k in PARTS} for r in sorted(named(rows), key=lambda r: r["sym"])}}


def append(rec: dict, path: Path = FILE) -> None:
    """One line per data date: a run on a date already recorded replaces that line (retries, the backup runs); the last
    KEEP_DAYS lines are kept."""
    lines = [ln for ln in (path.read_text().splitlines() if path.exists() else []) if ln.strip()]
    keep = [ln for ln in lines if json.loads(ln).get("date") != rec["date"]]
    keep.append(json.dumps(rec, separators=(",", ":"), ensure_ascii=False))
    keep.sort(key=lambda ln: json.loads(ln).get("date") or "")
    keep = keep[-KEEP_DAYS:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(keep) + "\n")


# ---------------------------------------------------------------- report
def _band(x) -> str:
    return "not known" if x is None else "below 35 (no buy)" if x < 35 else "35-49 (0.60x)" if x < 50 else "50-74 (0.75x)" if x < 75 else "75-100 (0.90x)"


def _need(x) -> str:
    return "no buy" if x is None else f"{x:.2f}x"


def _mos(x) -> str:
    return "-" if x is None else "passes" if x else "fails"


def _n(x) -> str:
    return "-" if x is None else str(x)


def _cell(t) -> str:
    return str(t).replace("|", "/").replace("\n", " ")


def report(rows: list[dict], today: date, source: str, days: int = 1) -> str:
    n = len(rows)
    scored = [r for r in rows if r["score"] is not None]
    L = [f"# Credibility shadow test, {today}", "",
         f"Generated by `narrativ/credshadow.py` ({RULE}) from {source}. Owner, 30 Nov 2026: \"credibility is built on promises "
         "delivery and effective use of cash without equity dilution and skin in the game\". Research only: nothing live reads "
         "this (no score, level, gate, margin of safety, conviction or app change). Design and the switching test: BENCHMARK.md "
         f"\"Credibility shadow test\". Days recorded in `data/credibility_shadow.jsonl`: {days}.", "",
         f"Credibility = promise delivery {WEIGHTS['promise']}% + effective use of cash without dilution {WEIGHTS['cash']}% + "
         f"skin in the game {WEIGHTS['skin']}%, over the parts with data.", "",
         "## Coverage", "",
         f"- Stocks scored by the rules: {n}; with a shadow score: {len(scored)}.",
         *[f"- {k.capitalize()} part known: {sum(1 for r in rows if r['parts'][k]['score'] is not None)}" for k in PARTS],
         f"- Score resting on 3 parts: {sum(1 for r in rows if r['parts_n'] == 3)}, on 2: {sum(1 for r in rows if r['parts_n'] == 2)}, "
         f"on 1: {sum(1 for r in rows if r['parts_n'] == 1)}, none: {sum(1 for r in rows if r['parts_n'] == 0)}.",
         f"- Live credibility_w known (2+ graded promises): {sum(1 for r in rows if r['live_w'] is not None)}; "
         f"Management C6 with a mark: {sum(1 for r in rows if r['c6'] is not None)}.",
         f"- Skin part left out for no promoter group: {sum(1 for r in rows if r['parts']['skin'].get('no_promoter'))}.", "",
         "## Distribution (margin-of-safety band)", "", "| Band | Shadow score | Live credibility_w |", "|---|---:|---:|"]
    for b in ("75-100 (0.90x)", "50-74 (0.75x)", "35-49 (0.60x)", "below 35 (no buy)", "not known"):
        L.append(f"| {b} | {sum(1 for r in rows if _band(r['score']) == b)} | {sum(1 for r in rows if _band(r['live_w']) == b)} |")
    if scored:
        xs = sorted(r["score"] for r in scored)
        q = lambda p: xs[min(len(xs) - 1, int(p * (len(xs) - 1) + 0.5))]  # noqa: E731
        L += ["", f"Shadow score: median {q(0.5)}, quartiles {q(0.25)} and {q(0.75)}, range {xs[0]}-{xs[-1]}."]
        for k in PARTS:
            ys = sorted(r["parts"][k]["score"] for r in rows if r["parts"][k]["score"] is not None)
            if ys:
                L.append(f"{k.capitalize()} part: median {ys[len(ys) // 2]} ({len(ys)} stocks).")
    reach = [r for r in rows if r["reached"]]
    ch = [r for r in reach if changed(r)]
    L += ["", "## Margin of safety and the 35% no-buy rule", "",
          f"Stocks whose live decision reached the margin-of-safety step: {len(reach)}. The ratio each needs (price / base case, "
          "or the valuation tier when there are no price scenarios):", "", "| Live need | Shadow need | Stocks |", "|---|---|---:|"]
    pairs: dict = {}
    for r in reach:
        k = (_need(r["need_live"]), _need(r["need_shadow"]))
        pairs[k] = pairs.get(k, 0) + 1
    L += [f"| {a} | {b} | {c} |" for (a, b), c in sorted(pairs.items(), key=lambda kv: -kv[1])]
    nb = [r for r in reach if (r["need_live"] is None) != (r["need_shadow"] is None)]
    L += ["", f"Would decide differently: {len(ch)} (margin of safety passes live and fails shadow: "
          f"{sum(1 for r in ch if r['mos_live'])}; fails live and passes shadow: {sum(1 for r in ch if not r['mos_live'])}). "
          f"The 35% no-buy rule applies on one side only for {len(nb)} "
          f"(shadow below 35: {sum(1 for r in nb if r['need_shadow'] is None)}; live below 35: {sum(1 for r in nb if r['need_live'] is None)}). "
          f"Labels that would move (live Buy or Buy candidate: {sum(1 for r in ch if r['d'] in FN.BUY or r.get('cand'))}): "
          f"Buy to Hold {sum(1 for r in rows if r['label'] == 'Buy to Hold')}, Hold to Buy candidate "
          f"{sum(1 for r in rows if r['label'] == 'Hold to Buy candidate')}; the rest stay Hold with the margin reason added or removed.", ""]
    if ch:
        L += ["| Stock | Live decision | Live credibility_w | Shadow (parts) | MOS live / shadow | Label | Evidence |",
              "|---|---|---:|---|---|---|---|"]
        for r in sorted(ch, key=lambda r: (r["label"] is None, not (r["d"] in FN.BUY or r.get("cand")), r["sym"])):
            ev = "; ".join(f"{k}: {r['parts'][k]['why']}" for k in PARTS if r["parts"][k]["score"] is not None)
            L.append(f"| {r['sym']} | {r['d']}{' (candidate ' + str(r['cand']) + ')' if r.get('cand') else ''} | "
                     f"{'-' if r['live_w'] is None else r['live_w']} | {r['score']} ({r['parts_n']} of 3) | "
                     f"{_mos(r['mos_live'])} / {_mos(r['mos_shadow'])} | {r['label'] or 'stays'} | {_cell(ev)} |")
    top = biggest(rows)
    L += ["", f"## Biggest differences vs live credibility_w (stocks with both, {sum(1 for r in rows if _diff(r) >= 0)})", ""]
    if top:
        L += ["| Stock | Live credibility_w | C6 | Shadow | Promise | Cash | Skin | Why |", "|---|---:|---|---:|---:|---:|---:|---|"]
        for r in top:
            pp = r["parts"]
            why = (f"live: {r['live_due']} promises by class (revenue / profit 1.0, other 0.5); shadow promise part: "
                   f"{pp['promise']['why']}; cash: {pp['cash']['why']}; skin: {pp['skin']['why']}")
            L.append(f"| {r['sym']} | {r['live_w']} | {r['c6_v'] or '-'} | {r['score']} | {_n(pp['promise']['score'])} | "
                     f"{_n(pp['cash']['score'])} | {_n(pp['skin']['score'])} | {_cell(why)} |")
    else:
        L.append("No stock has both a live credibility_w and a shadow score yet.")
    lo = lowest_unknown(rows)
    L += ["", f"## Lowest shadow scores where live has no credibility_w (live needs {FN.MOS_UNKNOWN:.2f}x)", ""]
    if lo:
        L += ["| Stock | Live decision | Shadow (parts) | Shadow need | Cash | Skin | Why |", "|---|---|---|---|---:|---:|---|"]
        L += [f"| {r['sym']} | {r['d']} | {r['score']} ({r['parts_n']} of 3) | {_need(r['need_shadow'])} | {_n(r['parts']['cash']['score'])} | "
              f"{_n(r['parts']['skin']['score'])} | {_cell('cash: ' + r['parts']['cash']['why'] + '; skin: ' + r['parts']['skin']['why'])} |"
              for r in lo]
    pk = [r for r in rows if r["parts"]["promise"]["score"] is not None]
    L += ["", f"## Promise delivery part ({len(pk)} stocks with 2+ graded items)", ""]
    if pk:
        L += ["| Stock | Shadow promise part | Live credibility_w | C6 | Evidence |", "|---|---:|---:|---|---|"]
        L += [f"| {r['sym']} | {r['parts']['promise']['score']} | {'-' if r['live_w'] is None else r['live_w']} | {r['c6_v'] or '-'} | "
              f"{_cell(r['parts']['promise']['why'])} |" for r in sorted(pk, key=lambda r: r["sym"])]
    miss = {k: sum(1 for r in rows if r["parts"][k]["score"] is None) for k in PARTS}
    L += ["", "## Data missing", "",
          f"- Promise delivery not known for {miss['promise']} stocks: fewer than {MIN_GRADED} graded promises or targets "
          f"(graded items on record: {sum(r['parts']['promise'].get('n', 0) for r in rows)}).",
          f"- Cash use not known for {miss['cash']} stocks: no ROCE / ROE filed. Return on new capital read from full years for "
          f"{sum(1 for r in rows if 'return on new capital' in r['parts']['cash']['why'])}; little new capital (ROCE level) "
          f"{sum(1 for r in rows if 'little new capital' in r['parts']['cash']['why'])}; last-4-quarter ROCE only "
          f"{sum(1 for r in rows if 'no full-year balance sheets' in r['parts']['cash']['why'])}; lenders on ROE "
          f"{sum(1 for r in rows if r['parts']['cash'].get('lender'))}.",
          f"- Skin in the game not known for {miss['skin']} stocks (no promoter group "
          f"{sum(1 for r in rows if r['parts']['skin'].get('no_promoter'))}; holding not filed "
          f"{sum(1 for r in rows if 'holding not filed' in r['parts']['skin']['why'])}); insider trades not filed for "
          f"{sum(1 for r in rows if 'insider trades' in r['parts']['skin']['why'])}, pledge not filed for "
          f"{sum(1 for r in rows if 'pledge not filed' in r['parts']['skin']['why'] or ', pledge' in r['parts']['skin']['why'])}.", ""]
    return "\n".join(L)


def step(inputs: dict, material: dict, today: date, source: str = "the daily run", path: Path = FILE, out: Path = REPORT) -> str:
    """`inputs`: {sym: {th, Mx, fin, lender, mgmt_items, dec, price, val_t, tiers}}; `material`: material_map(data/ledger.json).
    Writes the day's line and the report; reads its inputs, never changes them. A stock that fails is counted and left out."""
    rows, bad = [], []
    for s, x in inputs.items():
        try:
            rows.append(row(s, x.get("th"), x.get("Mx"), x.get("fin"), bool(x.get("lender")), x.get("mgmt_items"), x.get("dec"),
                            x.get("price"), x.get("val_t"), today, material, x.get("tiers")))
        except Exception as e:  # noqa: BLE001
            bad.append(f"{s} {type(e).__name__}: {e}")
    rec = record(rows, today, source)
    append(rec, path)
    days = sum(1 for ln in path.read_text().splitlines() if ln.strip())
    out.write_text(report(rows, today, source, days))
    ch = sum(1 for r in rows if changed(r))
    return (f"{len(rows)} stocks, {sum(1 for r in rows if r['score'] is not None)} with a score, MOS would decide differently "
            f"for {ch}" + (f"; {len(bad)} failed (first: {bad[0]})" if bad else ""))


# ---------------------------------------------------------------- the same rows from the published files
def inputs_from_published(root: Path) -> tuple[dict, dict, date]:
    """Inputs from docs/data/picks.json, docs/data/fin/<sym>.json (metrics, Management items, decision),
    docs/data/research.json, data/financials/<sym>.json and data/ledger.json under `root` (a checkout of main or `data`).
    Scored stocks with a published detail file only (removed stocks have none)."""
    picks = json.loads((root / "docs/data/picks.json").read_text())
    research = json.loads((root / "docs/data/research.json").read_text())
    lp = root / "data/ledger.json"
    material = material_map(json.loads(lp.read_text()) if lp.exists() else None)
    out: dict = {}
    for p in picks.get("picks") or []:
        s = p.get("s")
        f = root / "docs/data/fin" / f"{s}.json"
        if p.get("vd") == "Not enough data" or not f.exists():
            continue
        d = json.loads(f.read_text())
        Mx = d.get("metrics") or {}
        ff = root / "data/financials" / f"{s}.json"
        kind = Mx.get("kind")
        lender = kind in FN.LENDERS or bool(FN.lender_type(kind, Mx.get("source"), p.get("sec"), p.get("i"), None))
        t = dict(zip(FN.LEVELS, p.get("t") or []))
        out[s] = {"th": research.get(s), "Mx": Mx, "fin": json.loads(ff.read_text()) if ff.exists() else None, "lender": lender,
                  "mgmt_items": ((d.get("levels") or {}).get("mgmt") or {}).get("items"), "dec": d.get("decision"),
                  "price": p.get("p"), "val_t": t.get("val"), "tiers": (t.get("surv"), t.get("qual"))}
    return out, material, date.fromisoformat(picks["date"])


def main() -> None:
    ap = argparse.ArgumentParser(description="Shadow Credibility score from the published files (research only)")
    ap.add_argument("--from-published", default=".", help="root of a checkout holding docs/data and data (main or the data branch)")
    ap.add_argument("--file", default=str(FILE))
    ap.add_argument("--out", default=str(REPORT))
    a = ap.parse_args()
    inp, material, today = inputs_from_published(Path(a.from_published))
    print(step(inp, material, today, f"the published files of {today}", Path(a.file), Path(a.out)))


if __name__ == "__main__":
    main()
