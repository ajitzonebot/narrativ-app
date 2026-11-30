"""Research-queue hygiene: what is overdue, what is missing, and whether a recheck has anything to check.

Overdue (past its due date, not resolved): kill switches and must-go-right items of the deep scan, promises still
pending / unverified, drivers' forward targets with no graded `outcome` (owner, 30 Nov 2026: "on the promise tracking, can
we also add them in queue"; read from the verified research, where the verifier also dates a driver from its quote),
results checkpoints. These go first among the rechecks (a kill switch on a Buy or Hold above everything
except reviews). Gaps: kill switches / must-go-right items with no quote or source, or no due date: an `enrich` task fills them.
A recheck needs a reason to exist: a new document (narrativ.packs.new_documents) or an overdue item.
Grading (`plan`'s "grade"): a stock whose only overdue items are forward targets is its own queue group, after the other
groups (run.py, requeue.POS "grade"); a stock with other overdue items carries its targets in the same recheck.
"""
from datetime import date

KIND_RANK = {"kill_switch": 0, "must_go_right": 1, "promise": 2, "target": 3, "results": 4}
KIND_NAME = {"kill_switch": "kill switch", "must_go_right": "must-go-right item", "promise": "promise", "target": "forward target",
             "results": "results checkpoint"}
OPEN_STATES = ("open", "due", "expired")  # checkpoint states that mean "nobody has checked it yet"
GRADED = ("delivered", "beat", "partly", "missed", "delayed")  # a driver's `outcome.status` that settles it (RESEARCH.md)


STALE_REASON = "thesis older than 90 days and something new is filed"


def researched_on(th: dict | None) -> str:
    """The stock's last research day: the newest of `updated` and the scan dates ("2000-01-01" when never)."""
    th = th or {}
    return max(x for x in (th.get("updated"), (th.get("scan") or {}).get("date"), (th.get("scan_raw") or {}).get("date"),
                           "2000-01-01") if x)[:10]


def events_since(events: list | None, th: dict | None) -> bool:
    """Any announcement filed after the last research (the stock's memory events)."""
    r = researched_on(th)
    return any((e.get("date") or "") > r for e in events or [])


def stale_due(th: dict | None, today: date, stale_days: int, something_new) -> bool:
    """The daily run's "stale" recheck: research older than `stale_days` and something new to read (an overdue item, a new
    document or a new announcement). `something_new()` is asked only for old research."""
    u = str((th or {}).get("updated") or "")[:10]
    try:
        old = (today - date.fromisoformat(u)).days > stale_days
    except ValueError:
        return False
    return old and bool(something_new())


def _days(due, today: date) -> int | None:
    try:
        return (today - date.fromisoformat(str(due)[:10])).days
    except (TypeError, ValueError):
        return None


def past_due(th: dict | None, mem_rec: dict | None, today: date, vth: dict | None = None, sym: str = "") -> list[dict]:
    """Unresolved items whose due date has passed, hardest first (kill switch, must-go-right, promise, forward target, results
    checkpoint). `vth`: the stock's verified research (docs/data/research.json): its drivers carry the due dates the verifier
    read from the quotes; without it the drivers of `th` are read. A driver counts when its due is confirmed (`due_verified`,
    or no verifier field on raw research) and its `outcome` is missing or `unverified`."""
    th = th or {}
    resolved = th.get("resolved") or {}
    cps = {c.get("id"): c for c in (mem_rec or {}).get("checkpoints") or []}
    sc = th.get("scan") or th.get("scan_raw") or {}
    out = []
    for kind, key in (("kill_switch", "kill_switches"), ("must_go_right", "must_go_right")):
        for n, w in enumerate(sc.get(key) or []):
            due = w.get("due")
            late = _days(due, today) if due else None
            cid = f"{kind}-{n}-{due}"
            if late is None or late <= 0 or cid in resolved or (cps.get(cid) or {}).get("status", "open") not in OPEN_STATES:
                continue
            out.append({"kind": kind, "id": cid, "what": w.get("text", ""), "due": str(due)[:10], "days_late": late})
    for p in th.get("promises") or []:
        late = _days(p.get("due"), today) if p.get("due") else None
        if late and late > 0 and p.get("status") in ("unverified", "pending") and f"promise-{p.get('id')}" not in resolved:
            out.append({"kind": "promise", "id": f"promise-{p.get('id')}", "what": p.get("promise", ""), "due": str(p["due"])[:10], "days_late": late})
    for d in (vth if vth is not None else th).get("drivers") or []:
        late = _days(d.get("due"), today) if d.get("due") and d.get("due_verified", True) else None
        if late and late > 0 and d.get("text") and (d.get("outcome") or {}).get("status") not in GRADED:
            from .ledger import item_id
            out.append({"kind": "target", "id": f"target-{item_id(sym, 'claude', [d['text'], d.get('due')])}", "what": d["text"],
                        "due": str(d["due"])[:10], "days_late": late})
    for c in (mem_rec or {}).get("checkpoints") or []:
        late = _days(c.get("due"), today) if c.get("due") else None
        if c.get("type") == "results" and c.get("status") in ("open", "due") and late and late > 0 and c.get("id") not in resolved:
            out.append({"kind": "results", "id": c["id"], "what": c.get("what", ""), "due": c["due"], "days_late": late})
    return sorted(out, key=lambda x: (KIND_RANK[x["kind"]], -x["days_late"]))


def gaps(th: dict | None) -> list[dict]:
    """Kill switches / must-go-right items of the scan that have no quote or no source, or no due date."""
    sc = (th or {}).get("scan") or (th or {}).get("scan_raw") or {}
    out = []
    for kind, key in (("kill_switch", "kill_switches"), ("must_go_right", "must_go_right")):
        for n, w in enumerate(sc.get(key) or []):
            miss = [m for m, ok in (("quote", w.get("quote")), ("source", w.get("source")), ("due", w.get("due"))) if not ok]
            if miss:
                out.append({"kind": kind, "n": n, "what": w.get("text", ""), "missing": miss})
    return out


def sort_key(items: list[dict]) -> tuple:
    """Order of stocks with overdue items: hardest kind first, then more items, then longest overdue."""
    return (min(KIND_RANK[x["kind"]] for x in items), -len(items), -max(x["days_late"] for x in items))


def reason(items: list[dict]) -> str:
    n = {}
    for x in items:
        n[x["kind"]] = n.get(x["kind"], 0) + 1
    parts = ", ".join(f"{v} {KIND_NAME[k]}{'s' if v > 1 else ''}" for k, v in sorted(n.items(), key=lambda kv: KIND_RANK[kv[0]]))
    return f"overdue: {parts} past due and not resolved (oldest {max(x['days_late'] for x in items)} days late): find the filed evidence and resolve each"


def grade_reason(items: list[dict]) -> str:
    """The grading group's reason (plain words, shown in the app): promises and forward targets past due and not graded."""
    n = len(items)
    kinds = [w for k, w in (("promise", "promise"), ("target", "forward target")) if any(x["kind"] == k for x in items)]
    words = " or ".join(f"{w}s" if n > 1 else w for w in kinds)
    return (f"grade: {n} {words} past due and not graded (oldest {max(x['days_late'] for x in items)} days late): find the filed "
            "results or filing and grade each delivered / beat / partly / missed / delayed with the quote (unverified when "
            "nothing is filed yet)")


def gap_reason(gp: list[dict]) -> str:
    q = sum(1 for g in gp if "quote" in g["missing"] or "source" in g["missing"])
    d = sum(1 for g in gp if "due" in g["missing"])
    bits = ([f"{q} without a quote or source"] if q else []) + ([f"{d} without a due date"] if d else [])
    return f"scan gaps: {' and '.join(bits)} among kill switches / must-go-right items: add the verbatim quote, its source link and the due date"


def plan(raw_theses: dict, mem: dict, today: date, new_docs_of, hold_buy: set, cooldown_days: int,
         verified: dict | None = None) -> dict:
    """-> {"overdue": [(sym, items, top)] in queue order, "grade": [(sym, items)] (only forward targets overdue) in queue
    order, "gaps": [(sym, gaps)] in queue order}. `verified`: the verified research (drivers' due dates and outcomes).
    `new_docs_of(sym)` -> the real documents filed since the thesis was last updated. An overdue stock researched within
    `cooldown_days` is skipped unless a new document arrived (the last run found nothing to resolve it with).
    Results checkpoints alone count only when the results document is out (a new document exists)."""
    od, gr, gp = [], [], []
    for s, th in raw_theses.items():
        u = (th or {}).get("updated")
        recent = bool(u) and (today - date.fromisoformat(str(u)[:10])).days < cooldown_days
        nd = new_docs_of(s)
        vth = (verified or {}).get(s) if verified is not None else None
        items = [x for x in past_due(th, (mem or {}).get(s), today, vth, s) if x["kind"] != "results" or nd]
        if items and (nd or not recent):
            if all(x["kind"] == "target" for x in items):
                gr.append((s, items))
            else:
                od.append((s, items, s in hold_buy and any(x["kind"] == "kill_switch" for x in items)))
        g = gaps(th)
        if g and not recent:
            gp.append((s, g))
    od.sort(key=lambda r: (not r[2], sort_key(r[1])))
    gr.sort(key=lambda r: sort_key(r[1]))
    gp.sort(key=lambda r: (-sum("quote" in g["missing"] for g in r[1]), -len(r[1])))
    return {"overdue": od, "grade": gr, "gaps": gp}
