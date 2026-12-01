"""Usage-driven research runs (owner, 1 Dec 2026: "usage driven queues, optimal usage"; "weekly usage is consumed properly with
5% left for emergency"; "we also need to track the scheduled tasks").

A research run sizes its work by the account's Claude usage instead of minutes. Claude Code reports the account's usage in
headless mode: `claude -p --output-format stream-json --verbose` prints a `rate_limit_event` whose `unifiedWindows` hold
`five_hour` and `seven_day`, each with `utilization` (0-1, the whole account, so every other job on it is included) and
`resetsAt` (epoch seconds). Checked 1 Dec 2026 in a cloud session (tests/fixtures/usage_stream.jsonl). Each reading costs
one tiny call.

    python3 -m narrativ.usage start --task review --run <start time>     # read, log, print this run's budget
    python3 -m narrativ.usage next  --task review --run <start time> --kind first_study [--symbol X]   # go / stop
    python3 -m narrativ.usage end   --task review --run <start time>     # last reading (closes the last item's cost)
    python3 -m narrativ.usage guard --task watch                          # other scheduled tasks: stop inside the 5% reserve

The live feed (narrativ/next.py --usage-run) calls `check` before it claims an item, so a run only asks the feed.

Rules (RESERVE = 5% of each window, always kept for emergencies):
  weekly share  this run may spend (1 - weekly used - RESERVE - other jobs' expected use until the weekly reset)
                divided by the research runs left before that reset (this one included; schedule in RESEARCH.md)
  5-hour cap    an item is taken only if the 5-hour use after it stays at or under 1 - RESERVE (a window that resets
                before the next run loses what is left, so the 5-hour window is only a cap, never saved for later)
  item cost     learned per item group: the median rise of each window between the reading before an item and the next
                reading in the same run (a window that reset in between counts from zero); DEFAULT_COST until MIN_SAMPLES
  other jobs    the account's other scheduled tasks are not research runs: the weekly rise between one research run's last
                reading and the next run's first reading, per hour, times the hours left until the weekly reset
The two windows are different units (1% of the 5-hour window is not 1% of the week), so each is checked on its own.
When usage cannot be read (no `claude` command, no event, a timeout) every answer is go with the reason, and the run keeps
the 60-minute rule of tasks/review.md and tasks/catalyst.md.
"""
import argparse
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

# one file per run (docs/data/usage/<task>-<run>.jsonl), like the claims files: two runs that overlap (a review run starts while
# a catalyst run is still going, up to MAX_RUN) never edit the same file, so their pushes never conflict on a rebase
LOG = Path("docs/data/usage")
IST = timezone(timedelta(hours=5, minutes=30))
RESERVE = 0.05
MIN_SAMPLES = 3
# until MIN_SAMPLES items of a group are measured: an assumption, replaced by the run's own readings
DEFAULT_COST = {"five_hour": 0.02, "seven_day": 0.003}
SCHEDULE = {"review": ("04:05", "09:05", "14:05", "18:05", "23:05"), "catalyst": ("07:05", "12:05", "16:05")}  # IST, RESEARCH.md
MAX_RUN = timedelta(hours=2)  # wall-clock safety cap of a usage-driven run
PROBE_CMD = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--max-turns", "1", "Reply with the word ok."]
NOT_AVAILABLE = "usage not available: minute limit applies"
WINDOWS = ("five_hour", "seven_day")


def parse(lines) -> dict | None:
    """The usage reading in a stream-json output (lines or text), None when it holds no rate_limit_event."""
    if isinstance(lines, str):
        lines = lines.splitlines()
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get("type") != "rate_limit_event":
            continue
        info = e.get("rate_limit_info") or {}
        win = info.get("unifiedWindows") or {}
        out = {}
        for w in WINDOWS:
            x = win.get(w) or {}
            if x.get("utilization") is None:
                continue
            out[w] = {"used": float(x["utilization"]), "resets": int(x.get("resetsAt") or 0)}
        if len(out) < len(WINDOWS):
            continue
        out["overage"] = bool(info.get("isUsingOverage"))
        return out
    return None


def probe(timeout: int = 90) -> tuple[dict | None, str | None]:
    """(reading, None), or (None, why it could not be read)."""
    if not shutil.which(PROBE_CMD[0]):
        return None, "claude not found"
    try:
        r = subprocess.run(PROBE_CMD, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError as e:
        return None, f"claude failed: {e}"
    got = parse(r.stdout)
    return (got, None) if got else (None, "no rate_limit_event")


# ---------- ledger ----------

def run_path(task: str, run: str, path: Path = LOG) -> Path:
    """This run's file in the folder `path` (a .jsonl `path` is one file, for tests)."""
    p = Path(path)
    if p.suffix == ".jsonl":
        return p
    return p / f"{task}-{re.sub(r'[^0-9A-Za-z]+', '-', run).strip('-')}.jsonl"


def read_log(path: Path = LOG) -> list[dict]:
    """Every reading: all run files in the folder (or the one .jsonl file), oldest file first."""
    p = Path(path)
    files = sorted(p.glob("*.jsonl")) if p.is_dir() else [p]
    lines = []
    for f in files:
        try:
            lines += f.read_text().splitlines()
        except OSError:
            continue
    out = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def append(row: dict, path: Path = LOG) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _rise(a: dict, b: dict, w: str) -> float | None:
    """Use of window `w` between readings a and b (a window that reset in between counts from zero)."""
    x, y = a.get(w), b.get(w)
    if not x or not y:
        return None
    if y.get("resets") != x.get("resets"):
        return max(0.0, y["used"])
    return max(0.0, y["used"] - x["used"])


def _runs(rows: list[dict]) -> dict:
    """Readings per run, in order (rows without a reading are skipped)."""
    by = {}
    for r in rows:
        if r.get("five_hour") and r.get("seven_day"):
            by.setdefault((r.get("task"), r.get("run")), []).append(r)
    return by


def costs(rows: list[dict]) -> dict:
    """{group: {window: median cost}} from item readings: an item's cost is the rise to the next reading of its run."""
    samples = {}
    for rs in _runs(rows).values():
        for a, b in zip(rs, rs[1:]):
            if a.get("phase") != "item" or not a.get("kind"):
                continue
            for w in WINDOWS:
                if (v := _rise(a, b, w)) is not None:
                    samples.setdefault(a["kind"], {}).setdefault(w, []).append(v)
    return {k: {w: median(v) for w, v in ws.items() if len(v) >= MIN_SAMPLES} for k, ws in samples.items()}


def cost_of(kind: str | None, learned: dict) -> dict:
    got = learned.get(kind or "") or {}
    return {w: got.get(w, DEFAULT_COST[w]) for w in WINDOWS}


def _at(r: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(r.get("at")))
    except ValueError:
        return None


def other_rate(rows: list[dict]) -> tuple[float, int]:
    """(weekly use of the account's other jobs per hour, gaps measured): weekly rise between one research run's last
    reading and the next run's first reading, over the hours between them. Gaps across a weekly reset are skipped."""
    ends = []
    for rs in _runs(rows).values():
        if (t0 := _at(rs[0])) and (t1 := _at(rs[-1])):
            ends.append((t0, t1, rs[0], rs[-1]))
    ends.sort(key=lambda x: x[0])
    rise = hours = 0.0
    n = 0
    for (_, e1, _, last), (s2, _, first, _) in zip(ends, ends[1:]):
        h = (s2 - e1).total_seconds() / 3600
        a, b = last.get("seven_day") or {}, first.get("seven_day") or {}
        if h <= 0 or a.get("resets") != b.get("resets"):
            continue
        rise += max(0.0, b["used"] - a["used"])
        hours += h
        n += 1
    return (rise / hours if hours else 0.0), n


def runs_left(now: datetime, until: datetime) -> int:
    """Research runs that start after `now` and before `until`, plus this one."""
    n = 1
    day = now.astimezone(IST).date()
    while True:
        for t in sorted(x for ts in SCHEDULE.values() for x in ts):
            h, m = map(int, t.split(":"))
            s = datetime(day.year, day.month, day.day, h, m, tzinfo=IST)
            if s >= until:
                return n
            if s > now:
                n += 1
        day += timedelta(days=1)


def budget(reading: dict, now: datetime, rows: list[dict]) -> dict:
    """This run's weekly share and the reasons (fractions of each window)."""
    reset = datetime.fromtimestamp(reading["seven_day"]["resets"], timezone.utc)
    hours = max(0.0, (reset - now).total_seconds() / 3600)
    rate, gaps = other_rate(rows)
    others = rate * hours
    left = 1 - reading["seven_day"]["used"] - RESERVE - others
    n = runs_left(now, reset)
    return {"weekly_share": round(max(0.0, left) / n, 5), "weekly_used": reading["seven_day"]["used"],
            "five_hour_used": reading["five_hour"]["used"], "five_hour_room": round(max(0.0, 1 - RESERVE - reading["five_hour"]["used"]), 5),
            "others_reserve": round(others, 5), "others_gaps": gaps, "runs_left": n, "weekly_reset": reset.isoformat(),
            "five_hour_reset": datetime.fromtimestamp(reading["five_hour"]["resets"], timezone.utc).isoformat()}


def spent(rs: list[dict]) -> dict:
    """Each window's use since the run's first reading."""
    return {w: round(sum(v for a, b in zip(rs, rs[1:]) if (v := _rise(a, b, w)) is not None), 5) for w in WINDOWS}


def decide(reading: dict, start: dict | None, this_run: list[dict], kind: str | None, rows: list[dict], now: datetime) -> dict:
    """go / stop for the next item of group `kind`, given this run's readings so far (oldest first, without `reading`)."""
    c = cost_of(kind, costs(rows))
    used = spent(this_run + [reading])
    share = (start or {}).get("budget", {}).get("weekly_share")
    out = {"go": True, "spent": used, "next_cost": c, "allowance": {"weekly_share": share, "five_hour_cap": 1 - RESERVE},
           "five_hour_used": reading["five_hour"]["used"], "weekly_used": reading["seven_day"]["used"], "reason": "within budget"}
    t0 = _at(start) if start else None
    if t0 and now - t0 > MAX_RUN:
        return {**out, "go": False, "reason": f"wall-clock cap: {MAX_RUN} since the run started"}
    if reading["five_hour"]["used"] + c["five_hour"] > 1 - RESERVE:
        return {**out, "go": False, "reason": "5-hour window: the next item would pass the 5% reserve"}
    if reading["seven_day"]["used"] + c["seven_day"] > 1 - RESERVE:
        return {**out, "go": False, "reason": "weekly window: the next item would pass the 5% reserve"}
    if share is not None and used["seven_day"] + c["seven_day"] > share:
        return {**out, "go": False, "reason": "this run's weekly share is spent"}
    return out


def _row(task, run, phase, now, reading=None, **kw) -> dict:
    r = {"at": now.isoformat(timespec="seconds"), "task": task, "run": run, "phase": phase}
    if reading:
        r.update({w: reading[w] for w in WINDOWS})
    return {**r, **{k: v for k, v in kw.items() if v is not None}}


def check(task: str, run: str, phase: str = "item", kind: str | None = None, symbol: str | None = None,
          now: datetime | None = None, read=probe, path: Path = LOG) -> dict:
    """Read usage, log it and answer. phase start: this run's budget; item: go / stop for the next item; end: last reading."""
    now = now or datetime.now(IST)
    rows = read_log(path)
    mine_file = run_path(task, run, path)
    reading, why = read()
    if not reading:
        append(_row(task, run, phase, now, kind=kind, symbol=symbol, unavailable=why), mine_file)
        return {"go": True, "reason": f"{NOT_AVAILABLE} ({why})"}
    mine = [r for r in rows if r.get("task") == task and r.get("run") == run and r.get("five_hour")]
    start = next((r for r in mine if r.get("phase") == "start"), None)
    if phase == "start":
        b = budget(reading, now, rows)
        append(_row(task, run, "start", now, reading, budget=b), mine_file)
        return {"go": b["weekly_share"] > 0 and b["five_hour_room"] > 0, **b,
                "reason": "budget set" if b["weekly_share"] > 0 and b["five_hour_room"] > 0 else "no budget left above the 5% reserve"}
    if phase == "end":
        append(_row(task, run, "end", now, reading), mine_file)
        return {"go": False, "spent": spent(mine + [reading]), "reason": "run ended"}
    d = decide(reading, start, mine, kind, rows, now)
    append(_row(task, run, "item" if d["go"] else "stop", now, reading, kind=kind if d["go"] else None, symbol=symbol,
                reason=None if d["go"] else d["reason"]), mine_file)
    return d


# the account's other scheduled tasks that read this repo (tasks/README.md): they only guard the 5% reserve, write nothing,
# and their use is counted in the other jobs' share (other_rate) like any other job on the account
GUARDED = ("weekly", "watch", "tprm")


def guard(task: str, read=probe) -> dict:
    """go / stop for a whole run of another scheduled task: stop when either window is already past 1 - RESERVE. Writes
    nothing (tasks/tprm.md may change only TPRM.md)."""
    reading, why = read()
    if not reading:
        return {"go": True, "task": task, "reason": f"{NOT_AVAILABLE} ({why})"}
    five, week = reading["five_hour"]["used"], reading["seven_day"]["used"]
    over = [n for n, u in (("5-hour", five), ("weekly", week)) if u >= 1 - RESERVE]
    return {"go": not over, "task": task, "five_hour_used": five, "weekly_used": week,
            "reason": f"{' and '.join(over)} window already in the 5% reserve" if over else "within the 95% limit"}


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("phase", choices=("start", "next", "end", "guard"))
    ap.add_argument("--task", choices=tuple(SCHEDULE) + GUARDED, required=True)
    ap.add_argument("--run", help="this run's start time (ISO), the same as the feed's --run (not for guard)")
    ap.add_argument("--kind", help="the next item's group (the feed's `group`)")
    ap.add_argument("--symbol")
    a = ap.parse_args(argv)
    if a.phase == "guard":
        r = guard(a.task)
        print(json.dumps(r, ensure_ascii=False))
        return r
    if a.task not in SCHEDULE or not a.run:
        ap.error("start / next / end are for the research tasks (review, catalyst) and need --run")
    r = check(a.task, a.run, "item" if a.phase == "next" else a.phase, a.kind, a.symbol)
    print(json.dumps(r, ensure_ascii=False))
    return r


if __name__ == "__main__":
    main()
