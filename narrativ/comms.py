"""Does the company talk to investors? (owner, 30 Nov 2026; RULES.md "Talking to investors": C10, C11, D10)

Three signals from exchange announcements, subject lines only (no PDF is read):
  regular   (Management, positive): an earnings call held after the results in >= 6 of the last 8 quarters
            (listed under 2 years: in >= 75% of the quarters since listing, at least 2 quarters)
  started   (Discovery, positive): the first-ever call, transcript or investor presentation filed in the last 12 months,
            with none in the 2+ years before (needs 2 years of filing history before it, else "not enough history")
  stopped   (Management, caution): calls in >= 4 of the 6 quarters before, none after the last 2 results;
            stronger when the latest results showed profit down year on year

A call is "held" for a quarter when a transcript, an audio / video recording link or a call outcome is filed in that
quarter's results season: after the quarter end, up to the next quarter end (a June quarter's season is July to
September). Call schedules (intimations) do not count: a scheduled call is not yet a held call, and the same category
carries broker conferences. Only quarters whose results were filed at least GRACE_DAYS ago are counted, so a company
that has just filed its results is not read as having skipped the call.

Store: data/source_cache/comms.json.gz (Actions cache, not git), NSE's market-wide announcement list kept for the
investor-communication rows only, MONTHS months back (the main announcement store keeps 25 months and drops recording
links). Rows: {sym: [[date, kind, text, url], ...]} newest first. The NSE store's own transcript and presentation rows
(25 months) and the BSE store's rows (BSE-only stocks) are merged in when the signals are computed.
"""
import gzip
import json
import re
import time
from datetime import date, timedelta
from pathlib import Path

STORE = Path("data/source_cache/comms.json.gz")
MONTHS = 40              # 12 months + the 2 years before them + a quarter of slack
GRACE_DAYS = 15          # results filed this recently: the call may still be ahead, the quarter is not counted yet
REGULAR_OF_8 = 6         # calls in >= 6 of the last 8 quarters
REGULAR_NEW_PCT = 75     # listed < 2 years: calls in >= 75% of the quarters since listing
STOP_BEFORE = 4          # stopped: calls in >= 4 of the 6 quarters before the last 2
STARTED_DAYS = 365
QUIET_DAYS = 730
KIND_V = 2               # version of kind_of: a change rebuilds the store (about 80 calls, 5 minutes)

_AGM = re.compile(r"\bagm\b|\begm\b|annual general|extra-?ordinary general|postal ballot|e-?voting|court convened|nclt convened", re.I)
_MEET_CAT = re.compile(r"analyst|institutional investor|investor meet|con\.? ?call|earnings call|conference call", re.I)
_TRANSCRIPT = re.compile(r"transcript", re.I)
_RECORDING = re.compile(r"recording|audio|video|webcast", re.I)
_CALLWORD = re.compile(r"\bcall\b|con\.? ?call|concall|conference|earnings|analyst|investor", re.I)
_OUTCOME = re.compile(r"outcome|concluded|(?:was|has been) (?:held|conducted)", re.I)
_SCHEDULE = re.compile(r"schedul|to be held|will be held|will hold|shall hold|dial-?in|invit|cancel|postpone", re.I)
_EARN_CALL = re.compile(r"con\.? ?call|concall|conference call|earnings call|results call|investor call|analyst call", re.I)
_PRESENT = re.compile(r"\bpresentations?\b", re.I)
CALL_KINDS = ("transcript", "recording", "outcome")
KIND_WORD = {"transcript": "transcript", "recording": "call recording", "outcome": "call outcome", "presentation": "investor presentation"}


def kind_of(cat: str | None, txt: str | None) -> str | None:
    """An announcement -> transcript | recording | outcome | presentation | None (not investor communication).
    AGM / shareholder-meeting material is not investor communication."""
    cat, txt = str(cat or ""), str(txt or "")
    s = f"{cat} {txt}"
    if _AGM.search(s):
        return None
    meet = bool(_MEET_CAT.search(cat))
    if _TRANSCRIPT.search(s) and (meet or _CALLWORD.search(s)):
        return "transcript"
    if _RECORDING.search(s) and (meet or _CALLWORD.search(txt)):
        return "recording"
    if _PRESENT.search(s):  # investor / earnings / results / strategy presentations, filed under several categories
        return "presentation"
    if meet and _OUTCOME.search(txt) and _EARN_CALL.search(txt) and not _SCHEDULE.search(txt):
        return "outcome"
    return None


# ------------------------------------------------------------------ store
def _load() -> dict:
    if STORE.exists():
        try:
            return json.loads(gzip.decompress(STORE.read_bytes()))
        except Exception as e:  # noqa: BLE001
            print(f"[comms] store unreadable, rebuilding: {e}")
    return {"v": KIND_V, "months": {}, "rows": {}}


def _save(st: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_bytes(gzip.compress(json.dumps(st, separators=(",", ":"), ensure_ascii=False).encode()))


def _months(today: date, n: int = MONTHS) -> list[tuple[int, int]]:
    out, y, m = [], today.year, today.month
    for _ in range(n):
        out.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out


def refresh(today: date, max_minutes: float = 8) -> dict:
    """Fetch months missing from the store or still open (newest first), within the time budget. Loaded months read only the
    days since the last run (2-day overlap), as narrativ.announcements does."""
    from . import sameday
    from .announcements import _fetch_range, _month_bounds, _pdate
    from .filings import NSESession
    st = _load()
    if st.get("v") != KIND_V:  # the row reader (kind_of) changed: rows it now keeps were dropped before, so read again
        st = {"v": KIND_V, "months": {}, "rows": {}}
    need = []
    for y, m in _months(today):
        k = f"{y}-{m:02d}"
        _, end = _month_bounds(y, m)
        got = st["months"].get(k)
        if not got or got <= (end + timedelta(days=3)).isoformat():
            need.append((y, m))
    ns, t0, calls, last = None, time.time(), 0, st.get("last")
    # same-day reuse (narrativ/sameday.py), as in narrativ.announcements: a month read up to today less than
    # sameday.LIST_MINUTES ago is not read again; the window logic below is unchanged
    reuse, skipped, whole = sameday.may_reuse("nse_comms", key=today), 0, True
    for y, m in need:
        if time.time() - t0 > max_minutes * 60:
            whole = False
            break
        a, b = _month_bounds(y, m)
        b = min(b, today)
        k = f"{y}-{m:02d}"
        if reuse and st["months"].get(k) == today.isoformat():
            skipped += 1
            continue
        if last and st["months"].get(k) and date.fromisoformat(last) - timedelta(days=2) >= a:
            a = date.fromisoformat(last) - timedelta(days=2)
        ns = ns or NSESession()
        rows, ok = [], True
        for idx in ("equities", "sme"):
            got, c = _fetch_range(ns, idx, a, b)
            calls += c
            if got is None:
                ok = False
                break
            rows += got
        if not ok:
            whole = False
            print(f"[comms] {k} fetch failed, keeping stored rows")
            continue
        lo, hi = a.isoformat(), b.isoformat()
        for sym in st["rows"]:
            st["rows"][sym] = [r for r in st["rows"][sym] if not (lo <= r[0] <= hi)]
        seen = set()
        for x in rows:
            d = _pdate(x.get("an_dt") or "")
            cat, txt, url = (x.get("desc") or "").strip(), (x.get("attchmntText") or "").strip(), x.get("attchmntFile")
            url = url if str(url or "").startswith("http") else None
            kd = kind_of(cat, txt) if d else None
            key = url or f"{x.get('symbol')}|{d}|{txt[:80]}"
            if not kd or key in seen:
                continue
            seen.add(key)
            have = st["rows"].setdefault(f"{x.get('symbol')}.NS", [])
            # a row dated outside the re-read range is already stored when an earlier read kept it (1 Dec 2026)
            if d and not (lo <= d <= hi) and any(r[0] == d and r[3] == url and (url or r[2] == _short(txt or cat)) for r in have):
                continue
            have.append([d, kd, _short(txt or cat), url])
        st["months"][k] = today.isoformat()
        if k == f"{today.year}-{today.month:02d}":
            st["last"] = today.isoformat()
    from . import netlog
    netlog.cache("nse_api", reused=skipped, fetched=len(need) - skipped)  # months read earlier today vs months read now
    keep = {f"{y}-{m:02d}" for y, m in _months(today)}
    st["months"] = {k: v for k, v in st["months"].items() if k in keep}
    cut = f"{min(keep)}-01"
    st["rows"] = {s: sorted((r for r in rs if r[0] >= cut), key=lambda r: r[0], reverse=True) for s, rs in st["rows"].items()}
    st["rows"] = {s: rs for s, rs in st["rows"].items() if rs}
    _save(st)
    if whole and not skipped:
        sameday.done("nse_comms", key=today)
    print(f"[comms] {len(need)} month(s) due{f' ({skipped} read earlier today, reused)' if skipped else ''}, {calls} calls, "
          f"{len(st['rows'])} companies, {sum(len(v) for v in st['rows'].values())} rows, covered from {covered_from(st, today)}, {time.time() - t0:.0f}s")
    return st


_SAYS = re.compile(r"^.*?has (?:informed|submitted to) the exchange (?:about|regarding|that)\s*", re.I)


def _short(t: str) -> str:
    return _SAYS.sub("", t).strip()[:160] or t[:160]


def covered_from(st: dict, today: date) -> str | None:
    """First day of the oldest month from which every month up to today is in the store (None: the current month is not)."""
    got = st.get("months") or {}
    first = None
    for y, m in _months(today):
        if f"{y}-{m:02d}" not in got:
            break
        first = f"{y}-{m:02d}-01"
    return first


def rows_for(sym: str, cm: dict | None, ann_st: dict | None, bse_ann: dict | None, today: date) -> tuple[list[list], str | None]:
    """All investor-communication rows for a stock, merged from this store, the NSE announcement store (transcripts and
    presentations, 25 months) and, for a BSE-only stock, the BSE store -> (rows newest first, history covered from)."""
    out, seen, starts = [], set(), []

    def add(rs):
        for r in rs:
            k = re.sub(r"^https?://[^/]+", "", r[3]) if r[3] else f"{r[0]}|{r[2][:60]}"
            if k not in seen:
                seen.add(k)
                out.append(r)
    if sym.endswith(".BO"):
        b = bse_ann or {}
        if sym in (b.get("loaded") or {}):
            from .announcements import MONTHS as ANN_MONTHS
            starts.append((date.fromisoformat(b["loaded"][sym][:10]) - timedelta(days=31 * ANN_MONTHS)).isoformat())
            add([r[0], k, _short(r[2] or r[1]), r[3]] for r in (b.get("rows") or {}).get(sym, []) if (k := kind_of(r[1], r[2])))
    else:
        f = covered_from(cm or {}, today)
        if f:
            starts.append(f)
            add((cm or {}).get("rows", {}).get(sym, []))
        a = ann_st or {}
        from .announcements import MONTHS as ANN_MONTHS
        if a.get("since") and len(a.get("months") or {}) >= ANN_MONTHS - 1:
            starts.append(f"{a['since']}-01")
            add([r[0], k, _short(r[2] or r[1]), r[3]] for r in (a.get("rows") or {}).get(sym, []) if (k := kind_of(r[1], r[2])))
    return sorted(out, key=lambda r: r[0], reverse=True), (min(starts) if starts else None)


# ------------------------------------------------------------------ signals
def _qend(y: int, qi: int) -> date:
    m = 3 * qi + 3
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def _qe(d: date) -> date:
    """The latest quarter end on or before d."""
    qi = (d.month - 1) // 3
    e = _qend(d.year, qi)
    return e if e <= d else (_qend(d.year, qi - 1) if qi else _qend(d.year - 1, 3))


def _next_qe(q: date) -> date:
    return _qe(q + timedelta(days=95))


def _prev_qe(q: date) -> date:
    return _qe(q - timedelta(days=1))


def qlabel(q: date) -> str:
    fq = {6: "Q1", 9: "Q2", 12: "Q3", 3: "Q4"}[q.month]
    return f"{fq} FY{(q.year + (1 if q.month >= 4 else 0)) % 100:02d}"


def _dmy(s: str) -> str:
    d = date.fromisoformat(s[:10])
    return f"{d.day} {d.strftime('%b %Y')}"


def last_counted_quarter(today: date, last_quarter: str | None, filed: str | None) -> date:
    """The newest quarter whose results season can be read: its results filed at least GRACE_DAYS ago (filings), else the
    newest quarter whose results deadline (60 days) plus the grace has passed."""
    if last_quarter and filed:
        try:
            q = _qe(date.fromisoformat(str(last_quarter)[:10]))
            return q if date.fromisoformat(str(filed)[:10]) + timedelta(days=GRACE_DAYS) <= today else _prev_qe(q)
        except ValueError:
            pass
    q = _qe(today)
    while q + timedelta(days=60 + GRACE_DAYS) > today:
        q = _prev_qe(q)
    return q


def signals(rows: list[list], today: date, last_quarter: str | None = None, filed: str | None = None, listed: str | None = None,
            cover_from: str | None = None, pat_yoy: float | None = None) -> dict:
    """rows: [[date, kind, text, url], ...] (rows_for). -> {"regular": {...}, "started": {...}, "stopped": {...}, "quarters": [...]}
    Each signal: {"on": True | False | None (not enough history), "v": value text, "u": filing link or None, "why": note}."""
    if not cover_from:
        nh = {"on": None, "v": None, "u": None, "why": "announcements not loaded for this stock"}
        return {"regular": nh, "started": nh, "stopped": nh, "quarters": []}
    hist_from = max(cover_from, listed or cover_from)
    q0 = last_counted_quarter(today, last_quarter, filed)
    qs = [q0]
    for _ in range(7):
        qs.append(_prev_qe(qs[-1]))
    quarters = []
    for q in qs:  # newest first
        lo, hi = (q + timedelta(days=1)).isoformat(), _next_qe(q).isoformat()
        ev = [r for r in rows if lo <= r[0] <= hi and r[1] in CALL_KINDS]
        quarters.append({"q": q.isoformat(), "label": qlabel(q), "eligible": hist_from <= lo, "held": bool(ev),
                         "transcript": any(r[1] == "transcript" for r in ev),
                         "first": min((r[0] for r in ev), default=None), "u": next((r[3] for r in sorted(ev, key=lambda r: r[0]) if r[3]), None)})
    calls = [r for r in rows if r[1] in CALL_KINDS]
    latest = calls[0] if calls else None
    new_listing = listed if listed and listed > (today - timedelta(days=QUIET_DAYS)).isoformat() else None
    el = [x for x in quarters if x["eligible"]]
    held = [x for x in el if x["held"]]
    tx = sum(1 for x in held if x["transcript"])
    lt = f" (latest {_dmy(latest[0])})" if latest else ""
    txt_tx = f"; transcript filed for {tx} of them" if held else ""
    # 1 regular communicator
    if new_listing and len(el) >= 2 and len(el) < 8:
        on = len(held) * 100 >= REGULAR_NEW_PCT * len(el)
        reg = {"on": on, "v": f"Calls held in {len(held)} of {len(el)} quarters since listing on {_dmy(new_listing)}{lt}{txt_tx}",
               "u": latest[3] if latest else None, "why": f"listed under 2 years: needs calls in {REGULAR_NEW_PCT}% of quarters since listing"}
    elif len(el) == 8:
        reg = {"on": len(held) >= REGULAR_OF_8, "v": f"Calls held in {len(held)} of the last 8 quarters{lt}{txt_tx}" if held
               else "No earnings call filed in the last 8 quarters", "u": latest[3] if latest else None,
               "why": f"needs calls in {REGULAR_OF_8} of the last 8 quarters"}
    else:
        reg = {"on": None, "v": None, "u": None, "why": f"not enough history: {len(el)} of 8 quarters of filings"
               + (f" (listed {_dmy(listed)})" if listed and listed > cover_from else "")}
    # 3 stopped talking
    last2, before6 = quarters[:2], quarters[2:]
    if all(x["eligible"] for x in quarters):
        nb = sum(1 for x in before6 if x["held"])
        stop = not any(x["held"] for x in last2) and nb >= STOP_BEFORE
        down = pat_yoy is not None and pat_yoy < 0
        fell = f"; latest results showed profit down {abs(pat_yoy):.0f}% year on year" if pat_yoy is not None and pat_yoy < 0 else ""
        if stop:
            v = (f"No call filed after the last 2 results ({last2[1]['label']}, {last2[0]['label']}), after calls in {nb} of the 6 quarters before"
                 + (f" (last call filing {_dmy(latest[0])})" if latest else "")
                 + fell)
            sto = {"on": True, "v": v, "u": latest[3] if latest else None, "down": down,
                   "why": "caution: the company stopped holding earnings calls" + (" after a weak quarter" if down else "")}
        elif nb < STOP_BEFORE and not any(x["held"] for x in last2):
            sto = {"on": False, "v": f"Calls in {nb} of the 6 quarters before the last 2, none since", "u": None, "na": True,
                   "why": f"not applicable: fewer than {STOP_BEFORE} calls before, so no habit to stop"}
        else:
            q_ = next(x for x in quarters if x["held"])
            sto = {"on": False, "v": f"Calls continue: latest for {q_['label']} results{lt}", "u": latest[3] if latest else None,
                   "why": "no sudden stop"}
    else:
        sto = {"on": None, "v": None, "u": None, "why": f"not enough history: {sum(1 for x in quarters if x['eligible'])} of 8 quarters of filings"}
    # 2 started talking (any call, transcript or presentation)
    first = rows[-1] if rows else None
    if first and first[0] >= (today - timedelta(days=STARTED_DAYS)).isoformat():
        if (date.fromisoformat(first[0]) - timedelta(days=QUIET_DAYS)).isoformat() >= hist_from:
            sta = {"on": True, "v": f"First {KIND_WORD[first[1]]} filed {_dmy(first[0])}; none in the {QUIET_DAYS // 365} years before "
                   f"(filings read from {_dmy(hist_from)})", "u": first[3], "why": "the company has started courting investors"}
        else:
            sta = {"on": None, "v": f"First {KIND_WORD[first[1]]} filed {_dmy(first[0])}", "u": first[3],
                   "why": f"not enough history: filings read from {_dmy(hist_from)}" + (" (listing date)" if listed and hist_from == listed else "")}
    elif first:
        sta = {"on": False, "v": f"Talking to investors since at least {_dmy(first[0])} (first {KIND_WORD[first[1]]} in our records)",
               "u": first[3], "why": "not new"}
    else:
        sta = {"on": False, "v": f"No call, transcript or investor presentation filed since {_dmy(hist_from)}", "u": None, "why": "not started"}
    return {"regular": reg, "started": sta, "stopped": sto, "quarters": quarters}


def summary(sig_of: dict) -> dict:
    """Universe counts: regular, started, stopped, and not enough history for each."""
    out = {"stocks": len(sig_of)}
    for k in ("regular", "started", "stopped"):
        out[k] = sum(1 for s in sig_of.values() if (s.get(k) or {}).get("on") is True)
        out[f"{k}_unknown"] = sum(1 for s in sig_of.values() if (s.get(k) or {}).get("on") is None)
    return out


if __name__ == "__main__":  # python -m narrativ.comms [minutes]: build / top up the store
    import sys
    refresh(date.today(), float(sys.argv[1]) if len(sys.argv) > 1 else 8)
