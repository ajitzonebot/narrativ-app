"""How much each research run slot gets done (owner, 2 Dec 2026, on measuring the new run times: "what helps here";
"build both").

From the run log (docs/data/research_runs.jsonl: task, start, done, stopped) and the usage readings (docs/data/usage/<task>-<run>.jsonl,
from 1 Dec 2026: the weekly window's use at the run's start, before each item and at its end), per task and IST start hour,
over the last 7 days and the 7 before: runs, items done, runs that did nothing, and the share of the weekly Claude limit
used per item. A slot on the current schedule (narrativ/usage.py SCHEDULE) that did nothing in IDLE_ALARM or more of its
runs in the last 7 days is an alarm (the quality report shows it yellow): the slot is probably in the wrong place.

    python -m narrativ.runyield            # the table, both weeks
"""
from __future__ import annotations

import json
import re
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RUNS = Path("docs/data/research_runs.jsonl")
USAGE = Path("docs/data/usage")
IST = timezone(timedelta(hours=5, minutes=30))
IDLE_ALARM = 4   # runs of one slot in the last 7 days that did nothing


def _start(r: dict) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(r.get("start") or ""))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=IST)).astimezone(IST)


def usage_used(task: str, run: str, base: Path = USAGE) -> float | None:
    """Share of the weekly limit the run used (end reading less start reading), or None without both readings."""
    f = base / f"{task}-{re.sub(r'[:+]', '-', run)}.jsonl"
    try:
        rows = [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
    except (OSError, ValueError):
        return None
    used = [((r.get("seven_day") or {}).get("used")) for r in rows]
    used = [u for u in used if isinstance(u, (int, float))]
    return max(0.0, used[-1] - used[0]) if len(used) >= 2 else None


def runs(path: Path = RUNS) -> list[dict]:
    out = []
    for ln in (path.read_text().splitlines() if path.exists() else []):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        t = _start(r) if isinstance(r, dict) else None
        if t and r.get("task") in ("review", "catalyst"):
            out.append({"task": r["task"], "run": str(r["start"]), "at": t, "items": len(r.get("done") or []),
                        "stopped": str(r.get("stopped") or "")[:80]})
    return out


def table(rs: list[dict], since: date, until: date, base: Path = USAGE) -> dict:
    """{"review 23h": {runs, items, idle, median, usage_pct, usage_per_item_pct}} for runs started since..until (IST days)."""
    g: dict[str, list[dict]] = defaultdict(list)
    for r in rs:
        if since <= r["at"].date() <= until:
            g[f"{r['task']} {r['at']:%H}h"].append(r)
    out = {}
    for k, xs in sorted(g.items()):
        us = [(u, x["items"]) for x in xs if (u := usage_used(x["task"], x["run"], base)) is not None]
        used, done = sum(u for u, _ in us), sum(n for _, n in us)
        out[k] = {"runs": len(xs), "items": sum(x["items"] for x in xs), "idle": sum(1 for x in xs if x["items"] == 0),
                  "median": statistics.median(x["items"] for x in xs),
                  "usage_pct": round(used * 100, 1) if us else None,
                  "usage_per_item_pct": round(used * 100 / done, 2) if us and done else None}
    return out


def report(today: date | None = None, path: Path = RUNS, base: Path = USAGE) -> dict:
    from .usage import SCHEDULE
    today = today or datetime.now(IST).date()
    rs = runs(path)
    now = table(rs, today - timedelta(days=6), today, base)
    before = table(rs, today - timedelta(days=13), today - timedelta(days=7), base)
    alarms = []
    for task, slots in SCHEDULE.items():
        for s in slots:
            k = f"{task} {s[:2]}h"
            r = now.get(k)
            if r and r["idle"] >= IDLE_ALARM:
                alarms.append(f"{task} {s} IST did nothing in {r['idle']} of its {r['runs']} runs in the last 7 days")
    return {"date": str(today), "last7": now, "prev7": before, "alarms": alarms}


def _sum(t: dict) -> tuple[int, int, int]:
    return sum(r["runs"] for r in t.values()), sum(r["items"] for r in t.values()), sum(r["idle"] for r in t.values())


def lines(rep: dict) -> list[str]:
    out = []
    for name in ("last7", "prev7"):
        n, items, idle = _sum(rep[name])
        out.append(f"{'Last 7 days' if name == 'last7' else 'The 7 days before'}: {n} runs, {items} items, {idle} did nothing")
        for k, r in rep[name].items():
            u = f", {r['usage_per_item_pct']}% of the week per item" if r.get("usage_per_item_pct") is not None else ""
            out.append(f"  {k}: {r['runs']} runs, {r['items']} items (median {r['median']:g}), {r['idle']} did nothing{u}")
    return out


if __name__ == "__main__":
    rep = report()
    print("\n".join(lines(rep)))
    for a in rep["alarms"]:
        print(f"ALARM: {a}")
