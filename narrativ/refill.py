"""Research queue refill between daily runs (owner, 30 Nov 2026: "whenever the queue runs out of stock, we need a mechanism to
load it back, either rerun the daily job, or atleast some parts of daily job which pulls new data ... we need a threshold";
agreed: refill when the items the next run can take fall below 150 for review or 150 for catalyst).

    python3 -m narrativ.requeue --refill     # republish.yml, every 30 minutes (and each time the Worker starts it)

Step 1 (this module, no exchange calls): when the queue.json + backlog.json items the live feed would serve for a task
(narrativ/queuewatch.py `queued`: the ladder of narrativ/next.py with its claims, blocked list and skips) are fewer than
config.REFILL_MIN_REVIEW / REFILL_MIN_CATALYST, backlog.json is topped up from what is on disk, in the daily run's group order
(run.py "Claude queue": a stock is queued once, in its first group):
  1. overdue items (narrativ/overdue.plan, as the daily run, with no new document known: a stock researched in the last
     OVERDUE_COOLDOWN_DAYS waits, and results checkpoints wait for the daily run, which reads the filings);
  2. stale rechecks (overdue.stale_due): research older than THESIS_STALE_DAYS with an overdue item or an announcement
     since (the stock's memory events, docs/data/stocks/<symbol>.json);
  3. grading: forward targets past due and not graded (the same plan);
  4. unexplained price falls: docs/data/price_breaks.json, saved by the daily build behind the queue (good stocks first,
     then priority; narrativ/pricebreak.to_research); none saved for that build: skipped;
  5. first studies: never-studied stocks in the funnel with enough data (picks.json), reader-dated first, then priority;
     the feed serves one only with a pack whose documents were checked, so most wait for the daily run;
  6. promise history (narrativ/promisehist.item): the past calls are listed by the daily run only, and the runs cannot search
     the exchange archives themselves (1 Dec 2026), so the feed holds these (next.HIST_NO_DOCS) and none is added.
A stock already in queue.json or backlog.json is not added again (one item per stock, as the daily run). A candidate is added
only when the ladder would serve it now (not worked since the daily run, not claimed, not blocked, documents ready), and
adding stops once both tasks are at their thresholds or nothing is left. queue.json (today's order of reviews and red flags)
is never changed. Added items carry `refill` (IST time), `data_date` (the daily build) and a `why_pos`; rechecks and
enriches get a light pack (requeue.light_pack) when they have none; the research packs job (packs.yml) builds the full one.

Step 1b (narrativ/requeue.py queue_only, since 30 Nov 2026): still below after step 1, the queue-only rebuild
(narrativ/queuebuild.py) rewrites queue.json and backlog.json with the daily run's queue rules on its stored state, no
download, and step 1 runs again on top.

Step 2 (the Worker, worker/worker.js `refillPlan`): when a task is still below its threshold after steps 1 and 1b and NSE has
new announcements of tracked stocks since the daily build (`new_filings`, written as queue_status.json `filings`), one extra
daily run a day.
"""
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import config

OUT = Path("docs/data")
IST = timezone(timedelta(hours=5, minutes=30))
TASKS = ("review", "catalyst")
GROUPS = ("overdue", "stale", "grade", "price_break", "first_study", "history")
BUY = ("Strong Buy", "Buy")


def _load(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except ValueError:
        return default


def candidates(theses: dict, research: dict, picks: dict, mem: dict, today: date, queue_date: str):
    """(group, item) in the daily run's group order, built from the files on disk; lazily, so a refill that is done early
    reads nothing more."""
    from . import overdue as OD
    from . import promisehist as PH
    rows = {p.get("s"): p for p in (picks or {}).get("picks") or [] if p.get("s")}

    def base(s, task, pos, reason, **extra):
        p = rows.get(s) or {}
        it = {"symbol": s, "name": p.get("n") or (mem.get(s) or {}).get("name") or s, "task": task, "pos": pos, "reason": reason, **extra}
        if p.get("pr") is not None:
            it["priority"], it["verdict"] = p.get("pr"), p.get("vd")
        return it
    # 1. overdue items: the daily run's plan with no new document known (republish holds no exchange filings)
    hold_buy = {s for s, p in rows.items() if p.get("dc") in (*BUY, "Hold") or p.get("cand") in BUY}
    plan = OD.plan({s: th for s, th in theses.items() if s in rows}, mem, today, lambda s: [], hold_buy,
                   config.OVERDUE_COOLDOWN_DAYS, verified=research)
    for s, items, top in plan["overdue"]:
        yield "overdue", base(s, "recheck", "overdue_top" if top else "overdue", OD.reason(items), overdue=items[:8])
    # 2. stale rechecks: old research with an overdue item or a new announcement
    od_syms = {s for s, _, _ in plan["overdue"]}
    for s, th in theses.items():
        if s in rows and OD.stale_due(th, today, config.THESIS_STALE_DAYS, lambda s=s, th=th: s in od_syms or OD.events_since(
                (_load(OUT / "stocks" / f"{s}.json", {}) or {}).get("events"), th)):
            yield "stale", base(s, "recheck", "stale", OD.STALE_REASON)
    # 3. grading: only forward targets past due
    for s, items in plan["grade"]:
        yield "grade", base(s, "recheck", "grade", OD.grade_reason(items), overdue=items[:8])
    # 4. unexplained price falls of the daily build behind this queue
    pb = _load(OUT / "price_breaks.json", {})
    if str(pb.get("date") or "") == str(queue_date)[:10]:
        from . import pricebreak as PBK
        for x in pb.get("items") or []:
            s = x.get("symbol")
            if s not in rows or not x.get("line") or not x.get("window"):
                continue
            g = bool(x.get("good"))
            yield "price_break", base(s, "recheck" if s in theses else "enrich", "price_break" if g else "price_break_other",
                                      PBK.reason(x, g), price_break=x["line"], **PBK.since_field(x),
                                      **({"pb_looks": x["looks"]} if x.get("looks") else {}),
                                      **({} if s in theses else {"first_study": True}))
    # 5. first studies: in the funnel, never studied, enough data; the free readers' dated finds first, then priority
    from .next import first_study_item
    first = [p for s, p in rows.items() if not p.get("out") and s not in theses and p.get("vd") != "Not enough data"]
    if first:
        fwd = (_load(OUT / "forward.json", {}) or {}).get("stocks") or {}
        for p in sorted(first, key=lambda p: (not (fwd.get(p["s"]) or {}).get("dated"), -(p.get("pr") or 0))):
            yield "first_study", first_study_item(p["s"], p.get("n"), p.get("pr"), p.get("vd"))
    # 6. promise history, after all other work: verified Buys, then Buy candidates and other Buys, then readiness
    for s in sorted((s for s in theses if s in rows), key=lambda s: PH.order_key(rows[s].get("dc"), rows[s].get("vf"),
                                                                                  rows[s].get("cand"), rows[s].get("rk"))):
        h = PH.item(s, rows[s].get("n"), theses.get(s), None, today)
        if h:
            yield "history", h


def run(now: datetime | None = None, queue_in: dict | None = None, theses_in: dict | None = None,
        research_in: dict | None = None, write: bool = True) -> dict:
    """Top up backlog.json when a task is below its threshold. Returns {before, after, added: {group: n}, below, note,
    not_added: {reason: n}}; writes backlog.json (and light packs) only when something was added."""
    from . import next as NX
    from . import queuewatch as QW
    from . import requeue as RQ
    now = (now or datetime.now(IST)).astimezone(IST)
    queue: dict = queue_in if queue_in is not None else _load(OUT / "queue.json", {})
    theses: dict = theses_in if theses_in is not None else _load(OUT / "theses.json", {})
    backlog = _load(OUT / "backlog.json", {})
    mins = QW.thresholds()
    ctx = QW.context(theses, now)
    before = QW.waiting(queue, backlog, theses, now, ctx)["queued"]
    rep: dict = {"before": before, "after": dict(before), "added": {}, "below": [t for t in TASKS if before[t] < mins[t]]}
    if not rep["below"]:
        rep["note"] = "every task at or above its threshold"
        return rep
    qd = str(queue.get("date") or "")[:10]
    if not qd or (now.date() - date.fromisoformat(qd)).days > NX.STALE_DAYS:
        rep["note"] = f"queue.json is older than {NX.STALE_DAYS} days: the feed serves none of it; a daily run must rebuild it"
        return rep
    if str(backlog.get("date") or "")[:10] != qd:  # the feed reads backlog.json only with the queue's date
        backlog = {"date": qd, "items": []}
    research: dict = research_in if research_in is not None else _load(OUT / "research.json", {})
    picks = _load(OUT / "picks.json", {})
    mem = {r.get("symbol"): r for r in (_load(OUT / "memory.json", {}) or {}).get("stocks") or [] if isinstance(r, dict)}
    have = {x.get("symbol") for x in (queue.get("items") or []) + (backlog.get("items") or [])}
    counts, added, skipped = dict(before), [], Counter()
    stamp = now.isoformat(timespec="minutes")
    for group, it in candidates(theses, research, picks, mem, now.date(), qd):
        if all(counts[t] >= mins[t] for t in TASKS):
            break
        if it["symbol"] in have:
            continue
        have.add(it["symbol"])
        got, sk = NX.ladder({"date": qd, "items": []}, {"date": qd, "items": [it]}, theses, ctx["claims"], ctx["pack_of"],
                            "review", ctx["today"], now, ctx["blocked"])
        if not got:  # the feed would skip it now (worked since the daily run, claimed, blocked, no readable document)
            skipped.update(sk)
            continue
        counts["review"] += 1
        if it.get("task") not in NX.REVIEW_TASKS:
            counts["catalyst"] += 1
        it["refill"], it["data_date"] = stamp, qd
        it["why_pos"] = ((RQ.why_pos(it) or "") + f" Added by the queue refill ({stamp[:16].replace('T', ' ')} IST): fewer than "
                         f"{mins['review']} review or {mins['catalyst']} catalyst items were waiting.").strip()
        added.append(it)
        rep["added"][group] = rep["added"].get(group, 0) + 1
    rep["after"] = counts
    rep["below"] = [t for t in TASKS if counts[t] < mins[t]]
    if skipped:
        rep["not_added"] = dict(sorted(skipped.items()))
    if rep["below"]:
        rep["note"] = "nothing more to add from the research on disk: new filings and a daily run are needed"
    if added and write:
        backlog["items"] = list(backlog.get("items") or []) + added
        (OUT / "backlog.json").write_text(json.dumps(backlog, indent=1, ensure_ascii=False))
        # a run reads docs/data/packs/<symbol>.json: a light pack until the research packs job (packs.yml) builds the full one
        RQ.light_packs(added, theses, research)
    return rep


ANN_API = "https://www.nseindia.com/api/corporate-announcements"


def _ann_time(x: dict) -> datetime | None:
    """An NSE announcement row's filing time (IST)."""
    for k, fmt in (("an_dt", "%d-%b-%Y %H:%M:%S"), ("sort_date", "%Y-%m-%d %H:%M:%S"), ("exchdisstime", "%d-%b-%Y %H:%M:%S")):
        try:
            return datetime.strptime(str(x.get(k) or "")[:20].strip(), fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def count_new(rows: list | None, since: datetime, universe: set) -> dict:
    """{new, newest}: announcements of tracked stocks filed after `since`, less the ones the document rules skip
    (narrativ/docfunnel.classify, as narrativ/announcements.refresh)."""
    from . import docfunnel
    n, newest = 0, None
    for x in rows or []:
        t = _ann_time(x)
        if not t or t <= since or f"{x.get('symbol')}.NS" not in universe:
            continue
        if docfunnel.classify(x.get("desc"), x.get("attchmntText"))[0] == "skip":
            continue
        n += 1
        newest = max(newest or t, t)
    return {"new": n, "newest": newest.isoformat(timespec="minutes") if newest else None}


def new_filings(built: str | None, now: datetime, universe: set, get=None) -> dict | None:
    """One NSE call (mainboard announcements from the build day to today): {since: built, new, newest}, or None when it
    cannot be read. `get(url, params)` -> rows (tests); by default a narrativ/filings.NSESession, one try per host."""
    try:
        since = datetime.fromisoformat(str(built))
    except ValueError:
        return None
    params = {"index": "equities", "from_date": since.astimezone(IST).strftime("%d-%m-%Y"), "to_date": now.astimezone(IST).strftime("%d-%m-%Y")}
    try:
        if get is None:
            from .filings import NSESession
            ns = NSESession()
            rows = ns.get(ANN_API, params=params, tries=1)
        else:
            rows = get(ANN_API, params)
    except Exception as e:  # noqa: BLE001
        print(f"[refill] announcements: {type(e).__name__}: {e}")
        return None
    if not isinstance(rows, list):
        return None
    return {"since": built, **count_new(rows, since, universe)}
