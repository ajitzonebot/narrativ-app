"""Light re-sort of the research queue between daily runs (owner, 27 Nov 2026: "yes build the light re-sort").

Runs every 30 minutes with the research publish (republish.yml), also when no research changed:
  1. drops items already done (republish.prune_queue by run time, prune_done_research by content);
  2. puts at the top, in this order: the owner's open review requests from the app ("scan: SYMBOL" issues) not yet worked
     on, Buys whose research is incomplete (RULES.md R8: no verified badge) and Buy candidates waiting for a review;
  3. keeps the rest in the daily run's order and the queue at its cap (config.RESEARCH_PER_DAY), trimming from the end;
  4. writes each item's `why_pos` (its group, the groups around it and its place in the group; label_positions).
New items get a light pack (no document excerpts); the research packs job (packs.yml, narrativ/packs.py run_job) builds the
full pack: republish.yml starts it when data/packs_trigger.json (written here) lists items with no pack from it. The daily
run still builds and sorts the whole queue.
With --refill (republish.yml, since 30 Nov 2026) it also tops up backlog.json when fewer than config.REFILL_MIN_REVIEW /
REFILL_MIN_CATALYST items are servable (narrativ/refill.py; queue.json is not touched by it); when that cannot reach the
thresholds, the queue-only rebuild (narrativ/queuebuild.py: the daily run's queue rules on its stored state, no download;
once per daily build and research state) rewrites queue.json and backlog.json, the done items are dropped and the top groups
re-sorted again, and the light refill runs once more. The result goes into docs/data/queue_status.json (`refill`,
`queue_only`, `filings`) for the Worker's queue watch, whose extra daily run stays the last resort.
"""
import json
import re
from pathlib import Path

from . import config

OUT = Path("docs/data")
PACKS = OUT / "packs"
TOP_TASKS = ("requested", "complete", "candidate")

# Why an item sits where it does (owner, 28 Nov 2026: "explain why it's in the queue at that position"). The daily run
# (run.py, "Claude queue") adds items group by group in this order; a stock is queued once, in its first group. Each item
# carries its group as `pos` and a plain-words `why_pos` built from it. Groups on the same slot are added in one pass.
POS_SLOTS = ["your requests", "unfinished Buys", "new Buy candidates", "overdue kill switches on Buys and Holds",
             "Buys missing a dated trigger", "other overdue items", "bad news rechecks", "missed forward targets",
             "new transcripts", "quotes to re-source", "dead source links", "due checkpoints", "possible bad news",
             "new announcements and price falls", "forward-driver hunts close to a call", "missing outlook scans", "scan gaps",
             "red flag checks", "other forward-driver hunts", "old research with new filings"]
POS = {"requested": (0, "You asked for this review"),
       "complete": (1, "A Buy whose research is not complete: it stays unverified until the research is finished"),
       "candidate": (2, "Rules say {d}: a full review is needed before it is shown as buyable"),
       "overdue_top": (3, "A kill switch on a Buy or Hold is past its date"),
       "trigger": (4, "Scores say Buy but there is no dated trigger yet"),
       "overdue": (5, "Items past their due date and not resolved"),
       "bad_news": (6, "Bad news filed since the last research"),
       "target": (7, "A forward target went wrong since the last research"),
       "transcript": (8, "A new earnings call transcript is filed"),
       "resource": (9, "Quotes cite a transcript source that is no longer used"),
       "dead_link": (10, "A source link no longer opens"),
       "checkpoint": (11, "A checkpoint is due and a new document is filed"),
       "watch": (12, "Possible bad news filed since the last research"),
       "news": (13, "New announcement since the last research"),
       "shock": (13, "Sharp price fall with something new filed"),
       "near": (14, "Forward-driver hunt: one driver away from a Buy or Hold call"),
       "no_scan": (15, "The research has drivers but no outlook scan"),
       "gaps": (16, "Scan items lack a quote, source or due date"),
       "flag": (17, "Red flag in a filing's subject line"),
       "no_driver": (18, "Forward-driver hunt: no forward driver yet"),
       "stale": (19, f"Research older than {config.THESIS_STALE_DAYS} days and something new is filed")}
# promise tracking (owner, 30 Nov 2026: "on the promise tracking, can we also add them in queue"): grading past-due forward
# targets after every other group; why the price is down (owner, 30 Nov 2026; narrativ/pricebreak.py): unexplained price falls
# after it, no cap, good stocks first; promise history (narrativ/promisehist.py) only in backlog.json, after all other work
POS_SLOTS += ["forward targets to grade", "unexplained price falls in good stocks", "other unexplained price falls",
              "promise history"]
POS |= {"grade": (20, "Forward targets past their due date and not graded"),
        "price_break": (21, "The price is broken and our data shows no cause, in a good stock (Quality strong, Stability passed)"),
        "price_break_other": (22, "The price is broken and our data shows no cause"),
        "history": (23, "Promise history: past earnings calls not read back 3 years")}
POS_RANKED = ("complete", "candidate", "trigger")  # ordered by readiness inside the group: say "N of M"
POS_BY_PRIORITY = ("checkpoint", "near", "no_scan", "no_driver")  # ordered by priority, highest first
_POS_PREFIX = (("rules say", None), ("overdue:", "overdue"), ("scores say buy but no dated trigger", "trigger"),
               ("bad news filed", "bad_news"), ("a material forward target", "target"), ("new transcript", "transcript"),
               ("source link no longer opens", "dead_link"), ("checkpoint due", "checkpoint"), ("possible bad news", "watch"),
               ("new announcement", "news"), ("price shock", "shock"), ("one forward driver away", "near"),
               ("outlook scan missing", "no_scan"), ("scan gaps", "gaps"), ("subject-line red flag", "flag"),
               ("no forward driver yet", "no_driver"), ("thesis older than", "stale"), ("grade:", "grade"),
               ("promise history:", "history"), ("price broken with no visible cause (a good stock", "price_break"),
               ("price broken", "price_break_other"))


def pos_group(it: dict) -> str | None:
    """The item's queue group: `pos` when set, else read from the reason (queue files written before `pos` existed)."""
    if it.get("pos") in POS:
        return it["pos"]
    if it.get("requested"):
        return "requested"
    r = str(it.get("reason") or "").lower()
    if "alphastreet" in r:
        return "resource"
    for pre, g in _POS_PREFIX:
        if r.startswith(pre):
            return g or ("complete" if "not complete" in r else "candidate")
    return None


def why_pos(it: dict, rank: int | None = None, n: int | None = None) -> str | None:
    """Plain words: the item's group, the groups just ahead of and behind it, and its place inside the group."""
    g = pos_group(it)
    if g is None:
        return None
    slot, title = POS[g]
    d = "Strong Buy" if "rules say strong buy" in str(it.get("reason") or "").lower() else "Buy"
    out = [title.format(d=d)]
    if slot == 0:
        out.append("Your requests go first")
    elif slot == len(POS_SLOTS) - 1:
        out.append(f"Comes after {POS_SLOTS[slot - 1]}; last in the order")
    else:
        out.append(f"Comes after {POS_SLOTS[slot - 1]}, before {POS_SLOTS[slot + 1]}")
    if g in POS_RANKED and rank and n:
        out.append(f"{rank} of {n} in this group, " + ("those with a dated statement already found in the filings first, then "
                                                       if g == "trigger" else "") + "by how ready it is to buy")
    od = [x.get("days_late") for x in it.get("overdue") or [] if isinstance(x, dict) and x.get("days_late")]
    if g in ("overdue", "overdue_top", "grade") and od:
        out.append(f"Oldest item {max(od)} days late")
    if g in POS_BY_PRIORITY and isinstance(it.get("priority"), (int, float)):
        out.append(f"Priority {it['priority']:g}, highest first")
    return ". ".join(out) + "."


def label_positions(items: list[dict]) -> list[dict]:
    """Set `why_pos` on every item, in the order the items now stand (ranks inside the ranked groups are counted here)."""
    groups = [pos_group(x) for x in items]
    tot = {g: groups.count(g) for g in POS_RANKED}
    seen: dict[str, int] = {}
    for it, g in zip(items, groups):
        seen[g] = seen.get(g, 0) + 1
        w = why_pos(it, seen[g], tot.get(g)) if g in POS_RANKED else why_pos(it)
        if w:
            it["why_pos"] = w
    return items


def driver_gap_only(gaps) -> bool:
    """Every gap is the R8 dated-driver gap. The decision's gaps are plain() text ("No dated driver with a verified due
    date"), so the old match on "R8 no dated driver" never held: issue log 33dc480e61 (29 Nov 2026)."""
    gaps = [str(g) for g in gaps or []]
    return bool(gaps) and all(g.removeprefix("R8 ").lower().startswith("no dated driver") for g in gaps)


def no_driver_held(th: dict | None, filings: list | None, today: str) -> bool:
    """A recent no_dated_driver search (RESEARCH.md step 5, within config.RECENT_RESEARCH_DAYS) with no real document filed
    after it (packs.new_documents): the stock waits for a new filing or call. Issue log 33dc480e61 (29 Nov 2026)."""
    from datetime import date
    from .packs import new_documents
    nd = str(((th or {}).get("no_dated_driver") or {}).get("date") or "")[:10]
    try:
        age = (date.fromisoformat(today[:10]) - date.fromisoformat(nd)).days
    except ValueError:
        return False
    return age < config.RECENT_RESEARCH_DAYS and not new_documents(filings, nd)


PB_GROUPS = ("price_break", "price_break_other")
PB_RESEARCH_DAYS = 30  # = pricebreak.RESEARCH_DAYS (pricebreak imports pandas; the feed stays light)
_PB_SINCE = re.compile(r"fell since (\d{1,2} [A-Z][a-z]{2} \d{4})")


def pb_since(it: dict) -> str | None:
    """The fall's window start (ISO date) of a price-break queue item: `price_break_since` (set since 1 Dec 2026), else
    read from the reason the daily run wrote ("Find why it fell since 15 Apr 2026", pricebreak.reason), or from the ask an
    item of another group carries (`price_break`)."""
    from datetime import datetime
    s = str(it.get("price_break_since") or "")[:10]
    if s:
        return s
    m = _PB_SINCE.search(str(it.get("reason") or "")) or _PB_SINCE.search(str(it.get("price_break") or ""))
    try:
        return datetime.strptime(m.group(1), "%d %b %Y").date().isoformat() if m else None
    except ValueError:
        return None


def pb_answered(th: dict | None, it: dict, today: str) -> bool:
    """A price-break item already answered: the stock's `price_break` research is at most PB_RESEARCH_DAYS old, dated in
    this fall's window (pricebreak.research_for), and no real document is filed after it (packs.new_documents). Issue log
    308ffcb4d4 (1 Dec 2026): items answered on 30 Nov were served again on 1 Dec (queue.json is built before the research)."""
    from datetime import date
    from .packs import new_documents
    d = str(((th or {}).get("price_break") or {}).get("date") or "")[:10]
    try:
        age = (date.fromisoformat(today[:10]) - date.fromisoformat(d)).days
    except ValueError:
        return False
    since = pb_since(it)
    return 0 <= age <= PB_RESEARCH_DAYS and (not since or d >= since) and not new_documents(it.get("filings"), d)


def pb_readable(pack: dict | None) -> bool:
    """Whether a price-break item's pack holds something to read: a document, a filing or an event with a link (the
    verifier needs `read` urls for a "still unknown" price_break). Issue log b7923a00e1 (1 Dec 2026): about 90 items were
    served with packs holding no document, filing or event."""
    return any(str((x or {}).get("url") or "").startswith("http")
               for k in ("documents", "filings", "events") for x in (pack or {}).get(k) or [])


def _fin(sym: str) -> dict:
    p = OUT / "fin" / f"{sym}.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def light_pack(sym: str, item: dict, theses: dict, research: dict | None = None) -> dict:
    """What a review needs that is on disk now: the dossier, Claude's own checks, the R8 gaps and the decision so far."""
    from . import funnel as FN
    from .packs import machine_checks
    d = _fin(sym)
    Mx, lender = d.get("metrics") or {}, (d.get("stock") or {}).get("lender")
    mc, need = machine_checks(Mx)
    ids = FN.audit_flag_items(Mx, lender)
    return {"symbol": sym, "task": item["task"], "light": True,
            "note": "Built between daily runs: no document excerpts yet. Read the dossier (docs/data/fin/<symbol>.json: events and "
                    "announcements list the latest results, transcript and presentation) and open those filings yourself. "
                    "The research packs job replaces this with the full pack.",
            "dossier": f"docs/data/fin/{sym}.json", "machine_checked": mc,
            "claude_checks": need + [f"consistency flag [{i}]: {t} (explain it in audit.flag_notes with flag '{i}', note, quote, source)"
                                     for i, t in ids],
            "consistency_flag_ids": [{"flag": i, "text": t} for i, t in ids],
            "complete_record": FN.research_missing({**((research or {}).get(sym) or {}), "scan_raw": (theses.get(sym) or {}).get("scan")
                                                    or ((research or {}).get(sym) or {}).get("scan_raw")}) or ["complete: keep it current"],
            "decision_reasons": (d.get("decision") or {}).get("why"), "requested": bool(item.get("requested")),
            "data_date": item.get("data_date")}


def light_packs(items: list[dict], theses: dict, research: dict | None = None) -> int:
    """A light pack for every item that has no pack file (promise history and first studies need none: the item lists the
    past calls; a first study waits for a pack whose documents were checked). The research packs job (narrativ/packs.py
    `build`, packs.yml) replaces them. -> how many were written."""
    PACKS.mkdir(parents=True, exist_ok=True)
    n = 0
    for it in items:
        s = it.get("symbol")
        if not s or it.get("task") == "promise_history" or it.get("pos") == "first_study":
            continue
        pk = PACKS / f"{s}.json"
        if not pk.exists():
            pk.write_text(json.dumps(light_pack(s, it, theses, research), ensure_ascii=False, indent=0, default=str))
            n += 1
    return n


def resort(queue: dict, picks: dict, theses: dict, requests: list[dict], cap: int = config.RESEARCH_PER_DAY,
           today: str | None = None) -> list[str]:
    """Re-order `queue` in place; returns the symbols added (they need a light pack). Pure apart from the dossier reads."""
    from . import funnel as FN
    from . import requests as scan_requests
    from datetime import date, timedelta
    t0 = date.fromisoformat(today) if today else date.today()
    recent = str(t0 - timedelta(days=7))
    items = queue.get("items") or []
    rows = {p["s"]: p for p in picks.get("picks") or []}
    have = {(x.get("symbol"), x.get("task")) for x in items}
    top: dict[str, list] = {k: [] for k in TOP_TASKS}
    added = []
    for r in requests:  # the owner asked from the app; done once Claude worked on it since the request (requests.done)
        s = r["symbol"]
        got = scan_requests.reviewed_on(theses.get(s))
        if r.get("date") and got and got >= r["date"]:
            continue
        a = str(((theses.get(s) or {}).get("audit") or {}).get("date") or "")[:10]
        if not r.get("date") and a and a >= recent:  # a standing request (data/scan_requests.txt): as the daily run, 7 days
            continue
        it = next((x for x in items if x.get("symbol") == s and x.get("task") == "review"), None)
        if it is None:
            it = {"symbol": s, "name": (rows.get(s) or {}).get("n") or s, "task": "review",
                  "reason": f"requested ({r['via']}): full review (verify every number, connect the dots, verdict)"}
            added.append(s)
        it["requested"] = True
        top["requested"].append(it)
    for s, p in rows.items():
        if p.get("dc") in FN.BUY and p.get("ic"):  # R8: a Buy without the verified badge
            dec = _fin(s).get("decision") or {}
            gaps = dec.get("incomplete") or []
            it = next((x for x in items if x.get("symbol") == s and x.get("task") == "review"), None)
            if it is None and driver_gap_only(gaps) and no_driver_held(theses.get(s), None, str(t0)):
                continue  # searched for a dated driver recently and none is filed: the daily run re-queues it on a new document
            if it is None and gaps:
                it = {"symbol": s, "name": p.get("n") or s, "task": "review", "complete": gaps,
                      "reason": f"rules say {p['dc']}: the review passed but the research is not complete (RULES.md R8; no verified "
                                "badge until it is): " + "; ".join(gaps[:6])}
                added.append(s)
            if it is not None:
                top["complete"].append(it)
        elif p.get("cand") in FN.BUY and p.get("vf") != "pass" and (s, "review") not in have:
            it = {"symbol": s, "name": p.get("n") or s, "task": "review",
                  "reason": f"rules say {p['cand']}: full review (verify every number, connect the dots, verdict) before it is shown as buyable"}
            added.append(s)
            top["candidate"].append(it)
    for k in ("complete", "candidate"):  # as the daily run: by how ready it is to buy (picks rk, 1 = readiest)
        top[k].sort(key=lambda it: (rows.get(it["symbol"]) or {}).get("rk") or 10 ** 9)
    seen, lead = set(), []
    for k in TOP_TASKS:
        for it in top[k]:
            key = (it["symbol"], it["task"])
            if key not in seen:
                seen.add(key)
                it["pos"] = k
                lead.append(it)
    rest = [x for x in items if (x.get("symbol"), x.get("task")) not in seen]
    out = lead + rest
    for drop in ("enrich", "recheck", None):  # over the cap: the last enrich items go first, then rechecks, then anything
        while len(out) > cap:
            i = next((k for k in range(len(out) - 1, -1, -1) if drop is None or out[k].get("task") == drop), None)
            if i is None:
                break
            out.pop(i)
    for x in out:  # the daily build the item's data comes from (owner, 30 Nov 2026)
        x.setdefault("data_date", queue.get("date"))
    queue["items"] = label_positions(out)
    kept = {x["symbol"] for x in queue["items"]}
    return [s for s in dict.fromkeys(added) if s in kept]


def queue_only(now, q: dict, theses: dict) -> dict:
    """The refill's second step (owner, 30 Nov 2026): rebuild queue.json and backlog.json with the daily run's queue rules
    on its stored state (narrativ/queuebuild.py, no download). Once per daily build and state of the research: a rebuild
    from the same research adds nothing new. -> the queue-only report ({rebuilt, data_date, queue, backlog, history,
    seconds, research} or {rebuilt: false, note})."""
    from . import queuebuild as QB
    from . import queuewatch as QW
    key = QB.thesis_hash(theses)
    prev = QW._load(QW.FILE, {}).get("queue_only") or {}
    if prev.get("data_date") == q.get("date") and prev.get("research") == key:
        return {**prev, "rebuilt": False, "note": "already rebuilt from this research and this daily build"}
    st = QB.load()
    if not st:
        return {"rebuilt": False, "note": f"no stored state of the daily build ({QB.STATE})"}
    if st.get("date") != str(q.get("date") or "")[:10]:
        return {"rebuilt": False, "note": f"the stored state is of {st.get('date')}, the queue of {q.get('date')}"}
    rep = QB.main(now, st=st, status=False)
    return {**rep, "rebuilt": bool(rep.get("ok")), "research": key}


def main(refill: bool = False, now=None) -> dict:
    """`refill` (--refill, republish.yml): also top up backlog.json when a task is below its threshold (narrativ/refill.py),
    still below, rebuild the queue with the daily run's rules on its stored state (`queue_only`) and refill again, and when
    one stays below, read whether NSE has new announcements since the daily build (queue_status.json `filings`). Always:
    the packs trigger (data/packs_trigger.json; `packs_wanted` in the result). `now`: the IST time of this run (tests)."""
    from datetime import datetime, timedelta, timezone
    now = now or datetime.now(timezone(timedelta(hours=5, minutes=30)))
    qp, pp, tp, rp = OUT / "queue.json", OUT / "picks.json", OUT / "theses.json", OUT / "research.json"
    if not (qp.exists() and pp.exists() and tp.exists()):
        return {"changed": False}
    q, picks, theses = json.loads(qp.read_text()), json.loads(pp.read_text()), json.loads(tp.read_text())
    research = json.loads(rp.read_text()) if rp.exists() else {}
    before = json.dumps(q, sort_keys=True)
    from . import republish, runlog
    from . import requests as scan_requests
    reqs = scan_requests.load({p["s"] for p in picks.get("picks") or []})

    def tidy(q) -> tuple[int, list[str]]:  # done items out, the top groups re-sorted, a light pack for each new one
        n_ = republish.prune_queue(runlog.completed(theses=research) or {}, picks.get("updated"), q)
        n_ += republish.prune_done_research(q, theses, research)
        add = resort(q, picks, theses, reqs)
        light_packs([x for x in q["items"] if x["symbol"] in set(add)], theses, research)
        return n_, add
    n, added = tidy(q)
    changed = json.dumps(q, sort_keys=True) != before
    try:  # stocks research runs could not finish: stop serving, one GitHub issue each (narrativ/blocked.py)
        from . import blocked as BL
        b0 = BL.STATE.read_text() if BL.STATE.exists() else ""
        fl: dict = {}  # each stock's filings as the queue and backlog list them: a new one retries a stopped stock
        bp = OUT / "backlog.json"
        for it in (q.get("items") or []) + ((json.loads(bp.read_text()).get("items") or []) if bp.exists() else []):
            if it.get("filings") and it.get("symbol") not in fl:
                fl[it["symbol"]] = it["filings"]
        st = BL.sync_issues(theses, now.date(), filings_of=fl)
        changed = changed or BL.STATE.read_text() != b0
        if st.get("stuck"):
            print(f"[requeue] blocked: {', '.join(st['stuck'])}")
    except Exception as e:  # noqa: BLE001
        print(f"[requeue] blocked sync failed: {e}")
    extra, rf = {}, None
    if refill:  # owner, 30 Nov 2026: "whenever the queue runs out of stock, we need a mechanism to load it back"
        try:
            from . import queuewatch as QW
            from . import refill as RF
            rf = RF.run(now, q, theses, research)
            changed = changed or bool(rf.get("added"))
            if rf.get("below"):  # the light refill cannot reach the threshold: the daily run's queue rules on its stored state
                try:
                    qo = queue_only(now, q, theses)
                except Exception as e:  # noqa: BLE001
                    qo = {"rebuilt": False, "note": f"failed: {type(e).__name__}: {str(e)[:160]}"}
                    print(f"[requeue] queue-only rebuild {qo['note']}")
                extra["queue_only"] = qo
                if qo.get("rebuilt"):
                    q = json.loads(qp.read_text())
                    n2, add2 = tidy(q)
                    n, added = n + n2, added + [s for s in add2 if s not in added]
                    bl = json.loads((OUT / "backlog.json").read_text()) if (OUT / "backlog.json").exists() else {}
                    light_packs(list(q.get("items") or []) + list(bl.get("items") or []), theses, research)
                    rf = RF.run(now, q, theses, research)  # the light refill again, on top of the rebuilt backlog
                    changed = True
            extra["refill"] = rf
            if rf.get("below"):  # still short: has NSE filed anything new since the daily build? (one call; kept once found)
                built, prev = QW.built_at(), QW._load(QW.FILE, {}).get("filings") or {}
                if prev.get("since") == built and (prev.get("new") or 0) > 0:
                    extra["filings"] = prev
                elif (f := RF.new_filings(built, now, {p["s"] for p in picks.get("picks") or []})) is not None:
                    extra["filings"] = f
            print(f"[requeue] refill: {json.dumps({k: v for k, v in rf.items() if k != 'not_added'})}"
                  + (f", filings {extra['filings']}" if extra.get("filings") else ""))
        except Exception as e:  # noqa: BLE001
            print(f"[requeue] refill failed: {type(e).__name__}: {e}")
    try:  # the app's Research queue shows what the feed will serve (feedback #273): queue less the worked items, then backlog
        from . import next as NX
        fp = OUT / "feed.json"
        new = json.dumps(NX.waiting_list(q, theses, now), indent=0, ensure_ascii=False)
        if not fp.exists() or fp.read_text() != new:
            fp.write_text(new)
            changed = True
    except Exception as e:  # noqa: BLE001
        print(f"[requeue] feed list failed: {e}")
    if changed:
        qp.write_text(json.dumps(q, indent=1, ensure_ascii=False))
    wanted = 0
    try:  # items the research packs job would serve with no pack from it yet: republish.yml starts packs.yml (data/packs_trigger.json)
        from . import queuebuild as QB
        t0 = QB.TRIGGER.read_text() if QB.TRIGGER.exists() else ""
        bl = json.loads((OUT / "backlog.json").read_text()) if (OUT / "backlog.json").exists() else {}
        wanted = QB.write_trigger(q, bl, theses, "requeue", now)["wanted"]
        changed = changed or (QB.TRIGGER.read_text() if QB.TRIGGER.exists() else "") != t0
    except Exception as e:  # noqa: BLE001
        print(f"[requeue] packs trigger failed: {type(e).__name__}: {e}")
    try:  # the Worker's research queue watch reads docs/data/queue_status.json (narrativ/queuewatch.py; owner, 30 Nov 2026)
        from . import queuewatch as QW
        changed = QW.write(now, q, theses, extra=extra or None) or changed
    except Exception as e:  # noqa: BLE001
        print(f"[requeue] queue status failed: {e}")
    print(f"[requeue] {n} done item(s) dropped, {len(added)} added ({', '.join(added) or 'none'}), packs wanted {wanted}, "
          f"top: {[x['symbol'] for x in q['items'][:5]]}")
    return {"changed": changed, "dropped": n, "added": added, "refill": rf, "packs_wanted": wanted}


if __name__ == "__main__":
    import os
    import sys
    r = main(refill="--refill" in sys.argv[1:])
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"changed={'true' if r.get('changed') else 'false'}\n")
            f.write(f"packs={'true' if r.get('packs_wanted') else 'false'}\n")
