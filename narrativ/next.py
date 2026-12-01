"""Live feed for the research runs (owner, 28 Nov 2026: "feed the claude dynamically instead of set packets each run ... in a
day if we are done with top priority items, then we can feed the unread stories").

A run asks for one item at a time instead of reading queue.json once:

    python3 -m narrativ.next --task review|catalyst            # the next item, claimed for this run (prints one JSON line)
    python3 -m narrativ.next --task review|catalyst --peek 12  # the first 12 waiting, nothing claimed (work check)

One ladder over queue.json (today's 60) and backlog.json (every item past the 60, then every never-studied stock that passes every
check; no item caps since 28 Nov 2026):
the daily run's groups in order (narrativ/requeue.py POS), with first studies after old-research rechecks and before the
forward-driver hunts on stocks without a driver. A review run takes full reviews and red flags first; a catalyst run never
takes them (only the review task sets `audit`). Skipped: a stock already worked today (theses.json `updated`), a first study
of a stock researched since, a stock any run took in the last config.CLAIM_MINUTES (docs/data/claims/<run>.json, one file per
run so two runs never conflict on a rebase; committed with the research), driver hunts whose pack found no readable call transcript or presentation,
first studies whose pack found neither that nor a readable results filing or annual report (owner, 29 Nov 2026), a Buy
whose only gap is the dated driver, or a dated-driver hunt, while its no_dated_driver search holds (no new document since),
a price-break item answered in the last 30 days (no new document since) or whose pack holds nothing to read (no document,
filing or event), and a Buy candidate whose full review already passed (held only by a data correction).
An unreadable theses.json, queue, backlog or claims file (a rebase stopped on a conflict) stops the feed: it serves nothing.
Promise tracking (owner, 30 Nov 2026): past-due targets to grade are served with the rechecks, promise history after all
other work; when nothing is claimable, `refill` builds both from the research so a run never runs dry.
"""
import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config
from .events import sourced as _sourced
from . import histdocs as HD
from . import histlane as HL
from . import pblane as PF
from . import pblooks as PL
from .requeue import PB_GROUPS, POS, driver_gap_only, no_driver_held, pb_answered, pb_readable, pos_group

OUT = Path("docs/data")
IST = timezone(timedelta(hours=5, minutes=30))
REVIEW_TASKS = ("review", "review_flag", "audit")
HUNTS = ("near", "no_driver")  # forward-driver hunts: nothing to find without a readable call or presentation
# serve order: the daily run's slots, except old-research rechecks and first studies come before the no-driver hunts
SLOT = {**{g: float(v[0]) for g, v in POS.items()}, "stale": 17.6, "first_study": 17.8}
# promise tracking (owner, 30 Nov 2026): grading past-due targets with the rechecks (after red flags), promise history after all
SLOT |= {"grade": 17.55, "history": 23.0}
# unexplained price falls (narrativ/pricebreak.py, owner 30 Nov 2026): after reviews, red flags, rechecks and old research,
# before first studies and driver hunts; uncapped, so the feed always has one to serve
SLOT |= {"price_break": 17.65, "price_break_other": 17.7}
UNKNOWN_SLOT = 17.5
STALE_DAYS = 4
WAIT_CALL = "waiting for a readable call transcript or presentation"
WAIT_FIRST = "waiting for a readable call, presentation, results filing or annual report"
NO_DRIVER = "no dated driver filed; waits for a new document"
PB_DONE = "price break researched in the last 30 days; waits for a new document"
PB_WAIT = "price break waiting for its research pack"
PB_EMPTY = "price break with nothing to read (no document, filing or event in its pack)"
PB_LOOK_WAIT = "price break with nothing to read: waits for its next look (7, 14 and 30 days after the fall was listed)"
PB_NO_REASON = "price break with no reason found after its 3 looks; waits for a new document"
HIST_UNREADABLE = "promise history: every past call listed is a cover letter or page the code could not read"
# 1 Dec 2026: the scheduled runs cannot reach the exchange archives themselves ("exchange archive access denied", "BSE archive
# probe refused by permission check"), so an item with no past call listed has nothing a run can read; two runs ended on such
# items with 136 of the first 200 holding listed calls. Held until the daily run's search (narrativ/promisehist.py) lists one.
HIST_NO_DOCS = "promise history: no past call listed yet (the runs cannot search the exchange archives; waits for the daily search)"
PB_FREE = "price break answered by the free models (narrativ/pblane.py); Claude looks only at Buys, disagreements and the last look"
PB_FREE_WAIT = "price break: the free models' turn (served to Claude after %d days if not answered)" % PF.WAIT_DAYS
PASSED = "full review already passed; held only by a data correction"
DRIVER_HUNTS = ("trigger", "near", "no_driver")


def hist_rows() -> dict:
    """The free models' past-call rows (docs/data/history_rows.json; narrativ/histlane.py)."""
    return _load(HL.ROWS, {}) or {}


def pb_free() -> dict | None:
    """The free models' price-break answers (docs/data/pb_free.json; narrativ/pblane.py); None before the lane first ran."""
    d = _load(PF.FREE, {}) or {}
    return (d.get("stocks") or {}) if d.get("date") else None


def is_buy(pack: dict | None) -> bool:
    """A Buy or Buy candidate by the item's pack (its `decision`)."""
    d = (pack or {}).get("decision") or {}
    return d.get("d") in PF.BUY or d.get("candidate") in PF.BUY


def hist_store() -> dict:
    """The packs job's outcomes for past-call documents (docs/data/history_docs.json; narrativ/histdocs.py)."""
    return HD.load(OUT / HD.STORE.name)


class Unreadable(Exception):
    """A feed input exists but is not JSON (a rebase stopped on a conflict, a half-written file)."""


def _load(p: Path, default, strict: bool = False):
    """The file's JSON, `default` when it is missing. Unreadable: `default`, or with `strict` the Unreadable error (the
    feed: an empty theses.json made IIFL.NS, researched, look never studied; issue log ee1e776429)."""
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except ValueError as e:
        if strict:
            raise Unreadable(f"{p} cannot be read ({e}): finish the git rebase or fix the file, then ask the feed again") from e
        return default


FIRST_REASON = ("first study: never studied, passes every check: quick check first (is something changing, can the company "
                "capture it, is it already in the price; RESEARCH.md Quick check); only if it passes, write the outlook scan and "
                "any dated driver")


def first_study_item(sym: str, name: str | None, priority, verdict) -> dict:
    """A first-study backlog item (run.py's backlog and narrativ/refill.py build them the same way)."""
    return {"symbol": sym, "name": name or sym, "task": "enrich", "pos": "first_study", "priority": priority, "verdict": verdict,
            "reason": FIRST_REASON.replace("passes every check:", f"passes every check (priority {priority}):", 1)}


def _group(it: dict, theses: dict | None = None) -> str | None:
    """The item's serve group. A driver hunt on a stock never studied is a first study (quick check first): the 28 Nov 2026
    uncapped build queued the never-studied stocks as 'no forward driver yet' hunts."""
    if it.get("free_rows") is not None:  # a promise_history item the free models read: Claude confirms (narrativ/histlane.py)
        return "history_confirm"
    if it.get("pos") in ("price_break", "price_break_other"):  # a never-studied stock's item is an enrich: still this group
        return it["pos"]
    if it.get("pos") == "first_study" or (theses is not None and it.get("task") == "enrich" and it.get("symbol") not in theses):
        return "first_study"
    return pos_group(it)


def as_served(it: dict, theses: dict) -> dict:
    """The item as a run gets it: a never-studied stock carries the first-study reason."""
    g = _group(it, theses)
    out = {**it, "group": g}
    if g == "first_study" and it.get("pos") != "first_study":
        out.update({"pos": "first_study", "reason": FIRST_REASON, "was": it.get("reason")})
    return out


def docs_ready(pack: dict | None, first_study: bool = False) -> bool | None:
    """True / False when the daily run looked for documents; None when it did not (old pack, light pack, time budget).
    A readable call transcript or presentation; for a first study, a readable results filing or annual report also does
    (owner, 29 Nov 2026: the quick check of a company that holds no calls; narrativ/packs.py fallback_docs)."""
    if not pack or pack.get("light") or "docs_checked" not in pack or not pack.get("docs_checked"):
        return None
    return (pack.get("readable_docs") or 0) > 0 or (first_study and (pack.get("fallback_docs") or 0) > 0)


def passed_hold(pack: dict | None) -> bool:
    """The pack's decision is a Buy candidate whose full review passed and is current (`verified` "pass", nothing to
    complete): only a data correction holds it (funnel.apply_buy_rules), so a new review has nothing to do."""
    d = (pack or {}).get("decision") or {}
    return d.get("verified") == "pass" and bool(d.get("candidate")) and not d.get("incomplete")


def ladder(queue: dict, backlog: dict, theses: dict, claims: dict, pack_of, task: str, today: str, now: datetime,
           blocked: set | None = None) -> tuple[list, Counter]:
    """Items this run may take, best first, and why the others were skipped."""
    skipped: Counter = Counter()
    qd = str(queue.get("date") or "")
    if not qd or (date.fromisoformat(today) - date.fromisoformat(qd[:10])).days > STALE_DAYS:
        skipped["queue older than 4 days"] += len(queue.get("items") or [])
        return [], skipped
    items = list(queue.get("items") or [])
    nq = len(items)
    if str(backlog.get("date") or "") == qd:
        items += backlog.get("items") or []
    cut = now - timedelta(minutes=config.CLAIM_MINUTES)
    taken = {s for s, c in (claims.get("items") or {}).items() if str(c.get("at") or "") >= cut.isoformat(timespec="minutes")}
    out, seen = [], set()
    hstore: dict | None = None
    hrows: dict | None = None
    pbf: dict | None = None
    lane_on = False
    t_today = date.fromisoformat(today)
    for i, it in enumerate(items):
        s, t, g = it.get("symbol"), it.get("task"), _group(it, theses)
        if not s or (s, t) in seen:
            continue
        seen.add((s, t))
        if task == "catalyst" and t in REVIEW_TASKS:
            continue
        th = theses.get(s) or {}
        u = str(th.get("updated") or "")[:10]
        if u == today or (i >= nq and u >= qd[:10]):  # backlog.json is not pruned between daily runs (queue.json is)
            skipped["worked today or since the daily run"] += 1
            continue
        if ((t == "review" and driver_gap_only(it.get("complete")) or t == "enrich" and g in DRIVER_HUNTS)
                and no_driver_held(th, it.get("filings"), today)):
            # issue log 33dc480e61 (29 Nov 2026): VADILALIND was served 4 times on 28-29 Nov with today's no_dated_driver held;
            # 308ffcb4d4 (1 Dec 2026): DSSL's dated-trigger hunt was served on 1 Dec, its search of 30 Nov holding
            skipped[NO_DRIVER] += 1
            continue
        # the free models read a price break first (narrativ/pblane.py; owner, 1 Dec 2026): their answer stands unless it
        # needs Claude (a Buy or candidate, the two models disagree, still unknown at the last look)
        route, pf = "old", None
        if g in PB_GROUPS:
            if pbf is None:
                got = pb_free()
                pbf, lane_on = (got or {}), got is not None
            route, pf = PF.feed_route(it, th.get("price_break"), pbf.get(s), is_buy(pack_of(s)), t_today, lane_on)
            if route == "skip":
                skipped[PB_FREE] += 1
                continue
            if route == "wait":
                skipped[PB_FREE_WAIT] += 1
                continue
        # looks at 7, 14 and 30 days for a fall whose pack holds nothing to read (narrativ/pblooks.py, issue log b7923a00e1)
        look = PL.state(it.get("pb_looks"), th.get("price_break"), t_today) if g in PB_GROUPS and route != "claude" else None
        if look and PL.held(look, th.get("price_break"), it.get("filings")):
            skipped[PB_NO_REASON] += 1
            continue
        look_due = bool(look and look["due"] and not pb_readable(pack_of(s)))
        if g in PB_GROUPS and route != "claude" and not look_due and pb_answered(th, it, today):  # 308ffcb4d4: answered after the daily run built queue.json
            skipped[PB_DONE] += 1
            continue
        if t == "review" and g == "candidate" and not it.get("requested") and passed_hold(pack_of(s)):
            skipped[PASSED] += 1  # 53b6a09065: GALAPREC.NS, passed on 28 Nov, held by a pat_owners correction
            continue
        if g == "bad_news" and it.get("events") and not any(_sourced(e) for e in it["events"]):
            # issue log 5b56412333 (CHOLAFIN, 29 Nov 2026): a queue built before the fix of #301 kept serving a recheck whose
            # only red event is an NSE notice with no attachment (url "-"): nothing to quote, so it is not served
            skipped["bad news without a filing link (nothing to quote)"] += 1
            continue
        if g == "first_study" and s in theses:
            skipped["studied since the daily run"] += 1
            continue
        if s in (blocked or ()):  # narrativ/blocked.py: blocked twice in 3 days; a GitHub issue "blocked: SYMBOL" is open
            skipped["blocked by earlier runs (see the GitHub issue)"] += 1
            continue
        if s in taken:
            skipped["taken by a run in the last %d minutes" % config.CLAIM_MINUTES] += 1
            continue
        if g == "first_study" or (t == "enrich" and g in HUNTS):
            ok = docs_ready(pack_of(s), g == "first_study")
            if ok is False or (ok is None and g == "first_study"):
                skipped[WAIT_FIRST if g == "first_study" else WAIT_CALL] += 1
                continue
        if g in PB_GROUPS and route != "claude" and not pb_readable(pk := pack_of(s)):  # b7923a00e1: still-unknown names what was read
            if pk is None or pk.get("light"):
                skipped[PB_WAIT] += 1
                continue
            if not look:
                skipped[PB_EMPTY] += 1
                continue
            if not look_due:
                skipped[PB_LOOK_WAIT] += 1
                continue
        served: dict | None = it
        if g in PB_GROUPS and look_due and look:
            served = PL.mark(it, look)  # look n of 3: the run searches the announcements and news itself
        if route == "claude" and pf:
            served = PF.claude_item(it, pf)
        if t == "promise_history" and not it.get("history_docs"):
            skipped[HIST_NO_DOCS] += 1
            continue
        if t == "promise_history" and it.get("history_docs"):  # cover letters followed by the packs job (narrativ/histdocs.py)
            hstore = hist_store() if hstore is None else hstore
            served = HD.apply_item(it, hstore)
            if served is None:
                skipped[HIST_UNREADABLE] += 1
                continue
            # the free models read the past calls first; Claude confirms their rows (narrativ/histlane.py; owner, 1 Dec 2026)
            hrows = hist_rows() if hrows is None else hrows
            mode, served = HL.confirm_item(served, hrows, today)
            if mode == "wait":
                skipped[HL.wait_reason()] += 1
                continue
        lead = 0 if task == "review" and t in REVIEW_TASKS else 1
        out.append((lead, SLOT.get(g, UNKNOWN_SLOT), i, served))
    out.sort(key=lambda x: x[:3])
    return [x[3] for x in out], skipped


def refill(items: list, skipped: Counter, theses: dict, claims: dict, task: str, today: str, now: datetime,
           blocked: set | None = None) -> tuple[list, Counter]:
    """Never run dry (owner, 30 Nov 2026: "if nothing in the queue keep populating whetever can be researched"): when nothing
    is claimable in queue.json and backlog.json (or the queue is older than STALE_DAYS), grading and promise-history items
    built from the research itself (narrativ/promisehist.fallback), with the same skips (worked today, claimed, blocked)."""
    if items:
        return items, skipped
    from .promisehist import fallback
    fb = fallback(theses, _load(OUT / "research.json", {}), _load(OUT / "picks.json", {}), date.fromisoformat(today),
                  config.OVERDUE_COOLDOWN_DAYS)
    more, sk = ladder({"date": today, "items": fb}, {}, theses, claims, lambda s: None, task, today, now, blocked)
    return more, skipped + sk


def serve(queue: dict, backlog: dict, theses: dict, claims: dict, pack_of, task: str, today: str, now: datetime,
          blocked: set | None = None) -> tuple[list, Counter]:
    """Everything `main` would serve now, best first: the ladder over queue.json and backlog.json, else the never-dry
    fallback (`refill`). narrativ/queuewatch.py counts this same list, so its `waiting` is what a run can take."""
    items, skipped = ladder(queue, backlog, theses, claims, pack_of, task, today, now, blocked)
    return refill(items, skipped, theses, claims, task, today, now, blocked)


def feed_order(items: list) -> list:
    """Items in the order the feed serves them (review tasks first, then the slots), so the daily run's time-capped document
    search (config.PACK_MINUTES) reaches the items the runs will take first."""
    return [x for _, x in sorted(enumerate(items), key=lambda p: (p[1].get("task") not in REVIEW_TASKS,
                                                                SLOT.get(_group(p[1]), UNKNOWN_SLOT), p[0]))]


def waiting_list(queue: dict, theses: dict, now: datetime) -> dict:
    """What the live feed will serve, in order, for the app's Research queue (feedback #273, 28 Nov 2026: "queue should
    always be populated as much as possible"): queue.json less the items worked today, then backlog.json (items past the
    cap, never-studied stocks). Claims are ignored (an item a run holds stays listed until its research is saved), so
    the list changes only when research or the queue changes. Written as docs/data/feed.json by narrativ/requeue.py."""
    from .blocked import live
    backlog = _load(OUT / "backlog.json", {})

    def pack_of(s):
        return _load(OUT / "packs" / f"{s}.json", None)
    items, skipped = serve(queue, backlog, theses, {"items": {}}, pack_of, "review", str(now.date()), now, live(theses, now.date()))
    return {"date": queue.get("date"), "waiting": len(items), "items": [as_served(x, theses) for x in items[:config.FEED_SHOW]],
            "skipped": dict(skipped),
            "source": "the live research feed (narrativ/next.py): today's queue less the work done, then the backlog"}


CLAIMS = OUT / "claims"


def load_claims(now: datetime, strict: bool = False) -> dict:
    """Every run's claims of the last CLAIM_MINUTES, merged (docs/data/claims/*.json; the old single file too). `strict`:
    an unreadable file raises Unreadable (the feed), else it counts as no claims."""
    cut = (now - timedelta(minutes=config.CLAIM_MINUTES)).isoformat(timespec="minutes")
    out = {}
    for f in sorted(CLAIMS.glob("*.json")) + [OUT / "claims.json"]:
        for s, c in (_load(f, {}, strict).get("items") or {}).items():
            if str(c.get("at") or "") >= cut and str(c.get("at") or "") >= str((out.get(s) or {}).get("at") or ""):
                out[s] = c
    return {"items": out}


def run_file(task: str, run: str | None, now: datetime) -> Path:
    """This run's claims file: --run (the run's start time) names it; without it, the task and today's date."""
    tag = re.sub(r"[^0-9A-Za-z]+", "-", run or now.strftime("%Y-%m-%d")).strip("-")
    return CLAIMS / f"{task}-{tag}.json"


def claim(claims: dict, sym: str, task: str, now: datetime) -> dict:
    cut = (now - timedelta(minutes=config.CLAIM_MINUTES)).isoformat(timespec="minutes")
    keep = {s: c for s, c in (claims.get("items") or {}).items() if str(c.get("at") or "") >= cut}
    keep[sym] = {"run": task, "at": now.isoformat(timespec="minutes")}
    return {"items": keep}


def usage_go(task: str, run: str, kind: str | None, symbol: str | None) -> dict:
    """The usage check before an item (narrativ/usage.py); a failure of the check itself never stops a run."""
    try:
        from .usage import check
        return check(task, run, "item", kind, symbol)
    except Exception as e:  # noqa: BLE001
        return {"go": True, "reason": f"usage check failed: {type(e).__name__}: {e}"}


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--task", choices=("review", "catalyst"), required=True)
    ap.add_argument("--peek", type=int, default=0, help="list the first N waiting items; claim nothing")
    ap.add_argument("--run", help="this run's start time (ISO), names its claims file docs/data/claims/<task>-<run>.json")
    ap.add_argument("--usage-run", help="usage-driven run (narrativ/usage.py): read the account's usage before claiming and stop "
                    "when the next item would pass this run's budget or the 5%% reserve; pass the run's start time")
    a = ap.parse_args(argv)
    now = datetime.now(IST)
    today = str(now.date())
    try:  # issue log ee1e776429: never serve from an unreadable file read as empty (every stock looks never studied)
        queue, backlog = _load(OUT / "queue.json", {}, True), _load(OUT / "backlog.json", {}, True)
        theses, claims = _load(OUT / "theses.json", {}, True), load_claims(now, True)
    except Unreadable as e:
        r = {"error": str(e), "waiting": 0}
        print(json.dumps(r, ensure_ascii=False))
        return r

    def pack_of(s):
        return _load(OUT / "packs" / f"{s}.json", None)
    from .blocked import live
    items, skipped = serve(queue, backlog, theses, claims, pack_of, a.task, today, now, live(theses, now.date()))
    first = [x for x in backlog.get("items") or [] if _group(x, theses) == "first_study"]
    stats = {"queue_date": queue.get("date"), "waiting": len(items), "skipped": dict(skipped),
             "first_studies_waiting": sum(1 for x in items if _group(x, theses) == "first_study"), "first_studies_listed": len(first)}
    try:  # a run line left provisional by an earlier run: closed here, committed with this run's log (29 Nov 2026)
        from .runlog import close_provisional
        if (n := close_provisional(OUT / "research_runs.jsonl")):
            stats["run_logs_closed"] = n
    except Exception:  # noqa: BLE001
        pass
    if a.peek:
        r = {**stats, "next": [{"task": x.get("task"), "symbol": x.get("symbol"), "group": _group(x, theses)} for x in items[:a.peek]]}
    elif not items:
        r = {**stats, "none": True}
    elif a.usage_run and not (u := usage_go(a.task, a.usage_run, _group(items[0], theses), items[0].get("symbol")))["go"]:
        r = {**stats, "stop": True, "reason": u.get("reason"), "usage": u}  # nothing claimed: the run ends here
    else:
        it = items[0]
        f = run_file(a.task, a.run, now)
        CLAIMS.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(claim(_load(f, {}, True), it["symbol"], a.task, now), indent=1))
        pk = f"docs/data/packs/{it['symbol']}.json"
        if it.get("task") == "promise_history":  # no pack: the item lists the past calls to read (`history_docs`)
            pk = None
        r = {**stats, "waiting": len(items) - 1, "item": as_served(it, theses), "pack": pk}
    print(json.dumps(r, ensure_ascii=False, default=str))
    return r


if __name__ == "__main__":
    raise SystemExit(1 if main().get("error") else 0)
