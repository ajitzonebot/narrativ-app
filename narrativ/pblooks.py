"""Breathing time for unexplained price falls with nothing to read (owner, 1 Dec 2026: "price break item if nothing to read,
we should give it a breathing time or recheck or something like that, which still tracks but not daily").

Issue log b7923a00e1 (1 Dec 2026): about 90 price-break items were served with packs holding no document, filing or event, and
the feed then skipped every such item every day (narrativ/next.py PB_EMPTY), so nobody looked at the fall again unless
something was filed. Now each unexplained fall carries a look schedule in docs/data/price_breaks.json (`looks`):

  first   the day the fall was first listed as unexplained (the daily build, run.py), kept while its window start (`since`,
          the 52-week high close) stays the same
  looks   due LOOK_DAYS (7, 14 and 30) days after `first`; a look is done when the stock's price_break research is dated on or
          after its due day (one research answers every look due by then)
  next    the first look not done yet; `done` once every look is done and the latest research still says "still unknown"

The daily build (run.py) keeps every unexplained or still-unknown fall's schedule in price_breaks.json `looks` (one per
symbol, carried from the previous build) and queues the fall again when a look is due, even while its last research is
under 30 days old. The feed (narrativ/next.py) serves an item whose pack holds nothing to read only when a look is due;
between looks it waits, and after the last look the fall is held: the daily build shows "No reason found" in its Momentum
line (`no_reason_line`) and the feed serves it again only when a document is filed after the last research (`held`).
No pandas here: narrativ/next.py imports this module and stays light.
"""
from datetime import date, timedelta

LOOK_DAYS = (7, 14, 30)
NO_REASON = "no reason found"
CAUSES = ("real problem", "sentiment", "market", "still unknown")  # = pricebreak.CAUSES


def _d(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def carry(prev: dict | None, since: str | None, today: date) -> dict:
    """The fall's look schedule: the previous build's `first` while the window start is the same, else today."""
    since = str(since or "")[:10]
    p = prev or {}
    first = p.get("first") if str(p.get("since") or "")[:10] == since and _d(p.get("first")) else str(today)
    return {"since": since, "first": first}


def state(looks: dict | None, research: dict | None, today: date) -> dict | None:
    """{since, first, due_days, done_looks, next, due, done} from the schedule and the stock's price_break research (theses.json
    `price_break`); None without a schedule. Research counts only when dated inside the fall's window (on or after `since`)."""
    first = _d((looks or {}).get("first"))
    if not looks or first is None:
        return None
    since = str(looks.get("since") or "")[:10]
    rd = _d((research or {}).get("date")) if (research or {}).get("cause") in CAUSES else None
    if rd and since and str(rd) < since:
        rd = None
    dues = [first + timedelta(days=n) for n in LOOK_DAYS]
    pending = [d for d in dues if not (rd and rd >= d)]
    nxt = pending[0] if pending else None
    return {"since": since, "first": str(first), "due_days": [str(d) for d in dues],
            "done_looks": [str(d) for d in dues if d not in pending], "next": str(nxt) if nxt else None,
            "due": bool(nxt and today >= nxt),
            "done": not pending and (research or {}).get("cause") == "still unknown"}


def look_number(st: dict) -> int:
    """1, 2 or 3: which look is due."""
    return len(st.get("done_looks") or []) + 1


def mark(it: dict, st: dict) -> dict:
    """A queue item served for a look: its reason says what to check when the pack holds nothing to read."""
    n = look_number(st)
    return {**it, "pb_look": {"n": n, "of": len(LOOK_DAYS), "due": st["next"], "first": st["first"]},
            "reason": f"{it.get('reason') or ''} Look {n} of {len(LOOK_DAYS)} (due {st['next']}): the pack holds no document, filing "
                      f"or event, so check the exchange announcements and credible news since {st['since']} yourself and record "
                      "price_break with `read` listing the pages checked (cause still unknown when nothing explains the fall).".strip()}


def held(st: dict | None, research: dict | None, filings) -> bool:
    """A fall whose looks are all done (still unknown) and with no document filed after the last research: not served."""
    if not st or not st.get("done"):
        return False
    from .packs import new_documents
    return not new_documents(filings, str((research or {}).get("date") or "")[:10])


def no_reason_line(head: str | None, st: dict) -> str:
    """The Momentum line of a held fall: what fell, and the days it was looked at."""
    days = [_fmt(d) for d in st.get("due_days") or []]
    looked = ", ".join(days[:-1]) + f" and {days[-1]}" if len(days) > 1 else "".join(days)
    h = (head or "the price fell").strip().rstrip(".")
    return (f"No reason found: {h[:1].lower() + h[1:]}. Looked for a cause {len(days)} times (due {looked}): no filing, result, "
            "holding change or credible news explains it.")


def _fmt(x) -> str:
    d = _d(x)
    return f"{d.day} {('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')[d.month - 1]} {d.year}" if d else str(x)


TRACKED = ("unexplained", "researched: still unknown")


def load_prev(path) -> dict:
    """The last build's schedules (price_breaks.json `looks`), {} when missing or unreadable."""
    import json
    try:
        return (json.loads(path.read_text()).get("looks") or {}) if path.exists() else {}
    except (ValueError, OSError):
        return {}


def track(sym: str, res: dict | None, prev: dict | None, research: dict | None, today: date, out: dict) -> None:
    """The daily build (run.py), one stock: a fall with nothing found (unexplained, or researched "still unknown") keeps its
    schedule in `out[sym]`; a look due marks it `look_due` (pricebreak.to_research queues it even while its research is
    under 30 days old); every look done and still unknown turns it into "no reason found" (line and class), in place."""
    if not res or res.get("cls") not in TRACKED:
        return
    since = (res.get("window") or [None])[0]
    out[sym] = carry(prev, since, today)
    st = state(out[sym], research, today)
    if not st:
        return
    if st["done"]:
        res.update(cls=NO_REASON, line=no_reason_line(res.get("head") or _head_of(res.get("line")), st), looks=st)
    elif st["due"]:
        res["look_due"] = True


def _head_of(line: str | None) -> str | None:
    """'down 20% since ...' out of a research line ("Research (12 Nov 2026), still unknown: why. Down 20% ...")."""
    t = str(line or "")
    i = t.rfind(". Down ")  # pricebreak.explain: f"Research (...), {cause}: {why}. {head2 capitalised}."
    return t[i + 2:] if i >= 0 else None
