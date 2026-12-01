"""Promise history (owner, 30 Nov 2026: "on the promise tracking, can we also add them in queue, since we dont have many
items"; "upto 2 - 3 years of calls would be good, we can track what they promised back then and how did they deliver now").

A `promise_history` research item has Claude read a stock's past earnings-call transcripts, CALLS_PER_ITEM at a time (one
item fits a research run), going back BACK_DAYS (3 years), and record each dated, quoted forward statement as a promise
said on that call (`made_on` in the past, `from_history: true`), graded against what was filed later when its due date
has passed. Progress is the stock's `promise_history` field (calls read, with date and url): the next item continues with
the calls older than the oldest one read, so nothing is read twice. A stock leaves the group once a call about 3 years
back is read, or Claude records `done` (no older call exists).

Queue (run.py; owner, 30 Nov 2026: "i dont want hard cap on the queue limits ... queue should always have something to
research"): no daily cap; every researched stock whose history is not complete goes to backlog.json after all other work,
verified Buys first, then Buy candidates and other Buys, then the readiness rank. narrativ/next.py serves them after
everything else and, when nothing at all is left (or the queue is stale), builds grading and history items itself
(`fallback`), so a research run never runs dry.
"""
from datetime import date, timedelta

TASK = "promise_history"
POS = "history"
BACK_DAYS = 3 * 365        # the history reaches back 3 years (about 12 quarters of calls)
SLACK_DAYS = 92            # a call within a quarter of that reach completes it
CALLS_PER_ITEM = 4         # past calls per queue item (2 to 4 fit one research run)
GRADED = ("delivered", "beat", "partly", "missed", "delayed")
BUY = ("Strong Buy", "Buy")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _d(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def _month(d: date | None) -> str:
    return f"{MONTHS[d.month - 1]} {d.year}" if d else ""


def reach(today: date) -> date:
    """How far back the history goes."""
    return today - timedelta(days=BACK_DAYS)


def progress(th: dict | None, today: date) -> dict:
    """Where the stock's promise history stands: calls read (count, oldest, urls), whether it is complete, and the date the
    next item reads back from (`start`: the oldest call read, else the oldest promise on record, else today)."""
    th = th or {}
    ph = th.get("promise_history") or {}
    calls = [c for c in ph.get("calls") or [] if isinstance(c, dict) and _d(c.get("date"))]
    oldest = min((d for c in calls if (d := _d(c["date"]))), default=None)
    proms = [p for p in th.get("promises") or [] if isinstance(p, dict)]
    made = [m for m in (_d(p.get("made_on")) for p in proms) if m]
    start = oldest or (min(made) if made else None) or today
    complete = bool(ph.get("done")) or (oldest is not None and oldest <= reach(today) + timedelta(days=SLACK_DAYS))
    return {"calls_read": len(calls), "oldest": str(oldest) if oldest else None, "start": str(start), "complete": complete,
            "urls": sorted({str(c.get("url")) for c in calls if c.get("url")}),
            "promises": len(proms), "from_history": sum(1 for p in proms if p.get("from_history")),
            "graded": sum(1 for p in proms if p.get("status") in GRADED)}


def past_calls(rows: list | None, prog: dict, today: date, n: int = CALLS_PER_ITEM, skip: set | None = None) -> list[dict]:
    """The next `n` call transcripts to read: older than `prog['start']`, not older than the reach (less a quarter of slack),
    not read before; newest first (the history walks back from where it stopped). `rows`: narrativ/comms.rows_for rows
    [date, kind, text, url], newest first (NSE announcements 40 months back, BSE for BSE-only stocks). `skip`: filings with no
    readable document (narrativ/histdocs.py: a cover letter the packs job could not follow), passed over for older calls."""
    lo, hi = str(reach(today) - timedelta(days=SLACK_DAYS)), prog["start"]
    seen, out = set(prog.get("urls") or []) | set(skip or ()), []
    for r in sorted(rows or [], key=lambda r: str(r[0]), reverse=True):
        if len(r) < 4 or r[1] != "transcript" or not r[3] or not (lo <= str(r[0])[:10] < hi) or r[3] in seen:
            continue
        if any(o["date"] == str(r[0])[:10] for o in out):  # the same call filed twice (NSE and BSE copies, a corrigendum)
            continue
        seen.add(r[3])
        out.append({"date": str(r[0])[:10], "title": str(r[2] or "")[:100], "url": r[3]})
        if len(out) >= n:
            break
    return out


def reason(prog: dict, docs: list, today: date) -> str:
    """Plain words for the app (the queue item's `reason`)."""
    n = prog["calls_read"]
    done = f"{n} past call{'s' if n != 1 else ''} read" + (f", back to {_month(_d(prog['oldest']))}" if prog.get("oldest") else "")
    nxt = (f"read the next {len(docs)} older earnings call{'s' if len(docs) != 1 else ''} listed" if docs else
           "waits until the daily run lists its older earnings calls (the research runs cannot search the exchange archives)")
    return (f"promise history: {done}; {nxt} (going back to {_month(reach(today))}), record each dated forward statement as a "
            "promise said on that call, and grade those now due against what was filed later (delivered / beat / partly / "
            "missed / delayed, with the quote)")


def item(sym: str, name: str | None, th: dict | None, rows: list | None, today: date, skip: set | None = None) -> dict | None:
    """The stock's next history item, or None when its history is complete, or when every call left to read is a filing with
    no readable document (`skip`, narrativ/histdocs.py)."""
    prog = progress(th, today)
    if prog["complete"]:
        return None
    docs = past_calls(rows, prog, today, skip=skip)
    if not docs and skip and past_calls(rows, prog, today):
        return None
    return {"symbol": sym, "name": name or sym, "task": TASK, "pos": POS, "reason": reason(prog, docs, today),
            "history": {k: prog[k] for k in ("calls_read", "oldest", "start", "promises", "from_history", "graded")}
            | {"reach": str(reach(today)), "calls_per_item": CALLS_PER_ITEM},
            "history_docs": docs}


def order_key(dc: str | None, verified: str | None, cand: str | None, rk) -> tuple:
    """Stocks that matter most first: verified Buys, then Buy candidates and other Buys, then everything else; inside each,
    the readiness rank (1 = readiest)."""
    tier = 0 if dc in BUY and verified == "pass" else 1 if dc in BUY or cand in BUY else 2
    return tier, rk if isinstance(rk, int) else 10 ** 9


def fallback(theses: dict, research: dict, picks: dict, today: date, cooldown_days: int = 3) -> list[dict]:
    """Items for a research run when the queue and backlog have nothing claimable left (or the queue is stale): every
    researched stock's past-due ungraded promises and forward targets (narrativ/overdue.py, not researched in the last
    `cooldown_days`), then every incomplete promise history, both in order_key order. The announcement stores are not in
    git, so history items list no calls: the run finds them in the exchange archive."""
    from . import overdue as OD
    rows = {p.get("s"): p for p in (picks or {}).get("picks") or []}

    def key(s):
        p = rows.get(s) or {}
        return order_key(p.get("dc"), p.get("vf"), p.get("cand"), p.get("rk"))
    grade, hist = [], []
    for s in sorted(theses, key=key):
        th = theses.get(s) or {}
        u = _d(th.get("updated"))
        items = [x for x in OD.past_due(th, None, today, (research or {}).get(s), sym=s) if x["kind"] in ("promise", "target")]
        if items and not (u and (today - u).days < cooldown_days):
            grade.append({"symbol": s, "name": (rows.get(s) or {}).get("n") or s, "task": "recheck", "pos": "grade",
                          "reason": OD.grade_reason(items), "overdue": items[:8]})
        h = item(s, (rows.get(s) or {}).get("n"), th, None, today)
        if h:
            hist.append(h)
    return grade + hist
