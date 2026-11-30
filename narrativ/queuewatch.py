"""Research queue status for the Worker's queue watch (owner, 30 Nov 2026: "we would also need monitoring jobs like research
queue jobs which keeps the research up always").

    python3 -m narrativ.queuewatch          # write docs/data/queue_status.json now and print it

docs/data/queue_status.json (worker/worker.js `queueWatch` reads it every 10 minutes, from R2 first):
  at         IST ISO time of this write
  waiting    {review: n, catalyst: n}: what `python3 -m narrativ.next --task <task> --peek` counts now. The same ladder
             (narrativ/next.py), the same claims and the same blocked list; nothing is claimed and no file of the feed is written
  by_group   {group: n}: the waiting items of the review ladder (every task) by serve group
  skipped    {reason: n}: why the other queue items are not served (review ladder)
  last_runs  {review: {start, end, done, stopped}, catalyst: {...}}: the newest line of each task in research_runs.jsonl
             (done = items listed as done)
  starts     {review: [IST ISO], catalyst: [...]}: run starts of the last STARTS_HOURS hours from the run log and from the
             claims files (docs/data/claims/<task>-<run>.json): a run claims its first item minutes after it starts and
             commits the claims with its first stocks, while its log line comes only at the end
  history    [{at, review, catalyst}]: the waiting counts of every write of the last KEEP_HOURS hours (the Worker's "idle
             with work waiting" check reads the count at a run's start; dbsync keeps every write in D1 `queue_status`)

Written by narrativ/requeue.py (every 30 minutes, republish.yml) and by the daily run (run.py, "Claude queue"); both are
fail-soft. To keep commits down the file is rewritten only when something other than `at` / `history` changed or the last
write is REFRESH_MIN old (the Worker flags a status older than 90 minutes as stale).
"""
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

OUT = Path("docs/data")
FILE = OUT / "queue_status.json"
IST = timezone(timedelta(hours=5, minutes=30))
TASKS = ("review", "catalyst")
REFRESH_MIN = 50     # rewrite at least this often (two republish runs at most), so the Worker's 90-minute stale check holds
KEEP_HOURS = 96      # history: covers a long weekend between two daily runs (dbsync copies it to D1 once a day)
STARTS_HOURS = 36
D1_COLS = ["at", "review", "catalyst", "by_group", "skipped"]


def _ist(t: datetime | None) -> str | None:
    return t.astimezone(IST).isoformat(timespec="minutes") if t else None


def _load(p: Path, default):
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except ValueError:
        return default


def waiting(queue: dict, backlog: dict, theses: dict, now: datetime) -> tuple[dict, Counter, Counter]:
    """({task: n}, by_group, skipped) exactly as the live feed counts them (narrativ/next.py main, --peek)."""
    from . import next as NX
    from .blocked import live
    claims, blocked, today = NX.load_claims(now), live(theses, now.date()), str(now.date())
    packs: dict = {}

    def pack_of(s):
        if s not in packs:
            packs[s] = NX._load(NX.OUT / "packs" / f"{s}.json", None)
        return packs[s]
    out, by_group, skipped = {}, Counter(), Counter()
    for t in TASKS:
        items, sk = NX.ladder(queue, backlog, theses, claims, pack_of, t, today, now, blocked)
        out[t] = len(items)
        if t == "review":  # the review ladder holds every task; catalyst runs leave out the review tasks
            by_group = Counter(NX._group(x, theses) or "other" for x in items)
            skipped = sk
    return out, by_group, skipped


def runs(now: datetime) -> tuple[dict, dict]:
    """(last_runs, starts) from docs/data/research_runs.jsonl and the claims files."""
    from . import runlog
    from .runlog import parse_time
    last: dict = {}
    starts: dict = {t: set() for t in TASKS}
    cut = now - timedelta(hours=STARTS_HOURS)
    for r in runlog.read(OUT / "research_runs.jsonl"):
        t = r.get("task")
        if t not in TASKS:
            continue
        s, e = parse_time(r.get("start_utc")), parse_time(r.get("end_utc"))
        last[t] = {"start": _ist(s), "end": _ist(e), "done": len(r.get("done") or []), "stopped": str(r.get("stopped") or "")[:200]}
        if s and s >= cut:
            starts[t].add(_ist(s))
    for f in sorted((OUT / "claims").glob("*.json")):
        t = f.name.split("-", 1)[0]
        if t not in TASKS:
            continue
        ats = [parse_time(c.get("at")) for c in (_load(f, {}).get("items") or {}).values() if isinstance(c, dict)]
        first = min((a for a in ats if a), default=None)
        if first and first >= cut:
            starts[t].add(_ist(first))
    return last, {t: sorted(v) for t, v in starts.items()}


def build(now: datetime | None = None, queue: dict | None = None, theses: dict | None = None, prev: dict | None = None) -> dict:
    """The status as it would be written now; `prev` (the file before) gives the history."""
    now = (now or datetime.now(IST)).astimezone(IST)
    queue = queue if queue is not None else _load(OUT / "queue.json", {})
    theses = theses if theses is not None else _load(OUT / "theses.json", {})
    w, by_group, skipped = waiting(queue or {}, _load(OUT / "backlog.json", {}), theses or {}, now)
    last, starts = runs(now)
    at = _ist(now)
    cut = _ist(now - timedelta(hours=KEEP_HOURS)) or ""
    hist = [h for h in (prev or {}).get("history") or [] if isinstance(h, dict) and str(h.get("at") or "") >= cut]
    hist.append({"at": at, **w})
    return {"at": at, "waiting": w, "by_group": dict(sorted(by_group.items())), "skipped": dict(sorted(skipped.items())),
            "last_runs": last, "starts": starts, "history": hist,
            "source": "narrativ/queuewatch.py: the live research feed's counts (narrativ/next.py), read by the Worker's queue watch"}


def _core(st: dict) -> dict:
    return {k: v for k, v in st.items() if k not in ("at", "history")}


def write(now: datetime | None = None, queue: dict | None = None, theses: dict | None = None, path: Path | None = None) -> bool:
    """Write the status when it changed or the last write is REFRESH_MIN old. Returns True when the file was written."""
    path = path or FILE
    now = (now or datetime.now(IST)).astimezone(IST)
    prev = _load(path, {})
    st = build(now, queue, theses, prev)
    try:
        age = now - datetime.fromisoformat(str(prev.get("at")))
    except (TypeError, ValueError):
        age = None
    if prev and _core(prev) == _core(st) and age is not None and age < timedelta(minutes=REFRESH_MIN):
        return False
    path.write_text(json.dumps(st, indent=1, ensure_ascii=False))
    return True


def d1_rows(path: Path | None = None) -> list[list]:
    """Rows for the D1 table `queue_status` (db/schema.sql): one per write in the history; the newest also carries by_group
    and skipped (JSON)."""
    st = _load(path or FILE, {})
    out = []
    for h in st.get("history") or []:
        if not isinstance(h, dict) or not h.get("at"):
            continue
        newest = h["at"] == st.get("at")
        out.append([h["at"], h.get("review"), h.get("catalyst"), st.get("by_group") if newest else None,
                    st.get("skipped") if newest else None])
    return out


if __name__ == "__main__":
    write()
    print(FILE.read_text())
