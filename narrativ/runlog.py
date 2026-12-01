"""Tolerant reader of docs/data/research_runs.jsonl (one line per Claude research run, appended by the research task).

Times were written in mixed formats: "18:06 IST", "22:36 IST+0 (UTC 22:35)", "08:36 UTC (14:06 IST)", "23:00 UTC".
tasks/review.md and tasks/catalyst.md ask for ISO-8601 (and a "task" field: review / catalyst) with offset ("2026-11-20T18:06+05:30"); old lines stay as they are, so every reader goes
through parse_time(). A time without a date takes the date from `day` (the line's queue_date: an approximation, flagged `approx`).
Nothing here raises on a bad line or a bad time.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

FILE = Path("docs/data/research_runs.jsonl")
IST = timezone(timedelta(hours=5, minutes=30))
ISO = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})[T ](\d{1,2}):(\d{2})(?::(\d{2}))?\s*(Z|UTC|IST|[+-]\d{2}(?::?\d{2})?)?\s*$", re.I)
UTC_TIME = re.compile(r"UTC\s*(\d{1,2}):(\d{2})|(\d{1,2}):(\d{2})\s*UTC", re.I)
IST_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*IST", re.I)
ANY_TIME = re.compile(r"(\d{1,2}):(\d{2})")


def _offset(tz: str | None) -> timezone:
    if not tz or tz.upper() in ("Z", "UTC"):
        return timezone.utc
    if tz.upper() == "IST":
        return IST
    sign = -1 if tz[0] == "-" else 1
    digits = tz[1:].replace(":", "")
    return timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0)))


def parse_time(s, day=None) -> datetime | None:
    """-> timezone-aware UTC datetime, or None. Accepts ISO-8601 with offset ("2026-11-20T18:06+05:30", "...Z") and the legacy
    "HH:MM IST" / "HH:MM UTC" / "HH:MM IST+0 (UTC HH:MM)" / "HH:MM UTC (HH:MM IST)" texts. A legacy time needs `day` (date or
    "YYYY-MM-DD"); an explicit UTC time in the text wins over the IST one."""
    if s is None:
        return None
    if isinstance(s, datetime):
        return (s if s.tzinfo else s.replace(tzinfo=IST)).astimezone(timezone.utc)
    text = str(s).strip()
    m = ISO.match(text)
    try:
        if m:
            d = date.fromisoformat(m.group(1))
            return datetime(d.year, d.month, d.day, int(m.group(2)), int(m.group(3)), int(m.group(4) or 0),
                            tzinfo=_offset(m.group(5) or "+05:30")).astimezone(timezone.utc)  # no offset: the research task runs in IST
        d = day if isinstance(day, date) else date.fromisoformat(str(day)[:10])
        u = UTC_TIME.search(text)
        if u:
            hh, mm, tz = int(u.group(1) or u.group(3)), int(u.group(2) or u.group(4)), timezone.utc
        else:
            t = IST_TIME.search(text) or ANY_TIME.search(text)
            hh, mm, tz = int(t.group(1)), int(t.group(2)), IST
        return datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz).astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def read(path: Path | str = FILE) -> list[dict]:
    """Every run line as a dict with `start_utc` / `end_utc` (ISO strings or None) added and `approx` True when a time had no date
    of its own. Unreadable lines are skipped."""
    out, prev_end = [], None
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        day = r.get("queue_date")
        s, e = parse_time(r.get("start"), day), parse_time(r.get("end"), day)
        r["approx"] = not (ISO.match(str(r.get("start") or "")) and ISO.match(str(r.get("end") or "")))
        if r["approx"] and s and prev_end:  # dateless times: the file is chronological, so move the guessed day next to the previous run
            while s > prev_end + timedelta(hours=24):
                s, e = s - timedelta(days=1), e - timedelta(days=1) if e else e
            while s < prev_end - timedelta(hours=1):
                s, e = s + timedelta(days=1), e + timedelta(days=1) if e else e
        if r["approx"] and s and e and e < s:  # the run crossed midnight
            e += timedelta(days=1)
        prev_end = e or s or prev_end
        r["start_utc"], r["end_utc"] = (s.isoformat(timespec="minutes") if s else None), (e.isoformat(timespec="minutes") if e else None)
        out.append(r)
    return out


PROVISIONAL = re.compile(r"\bprovisional\b", re.I)
CLOSE_HOURS = 3  # a run takes 60 minutes plus its log: a provisional line this old is from a run that has ended
ENDED = "ended without a final log"


def close_provisional(path: Path | str = FILE, now: datetime | None = None, hours: float = CLOSE_HOURS) -> int:
    """Close out run lines left provisional (the review run of 28 Nov 2026 23:05 IST wrote "provisional entry, updated at
    the end of the run" and never wrote its final line): a line whose `stopped` says provisional and whose last known end
    (else start) is more than `hours` ago gets "ended without a final log", with that end time. Called by the live feed (narrativ/next.py),
    so the next research run commits it with its own run log. Other lines are kept byte for byte. Returns lines closed."""
    now = now or datetime.now(timezone.utc)
    p = Path(path)
    try:
        lines = p.read_text().splitlines(keepends=True)
    except OSError:
        return 0
    n = 0
    for i, ln in enumerate(lines):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        why = str((r.get("stopped") if isinstance(r, dict) else None) or "")
        if not PROVISIONAL.search(why) or why.startswith(ENDED):
            continue
        t = parse_time(r.get("end"), r.get("queue_date")) or parse_time(r.get("start"), r.get("queue_date"))
        if not t or now - t < timedelta(hours=hours):
            continue
        r["stopped"] = f"{ENDED} (the provisional entry was never updated; last known end {r.get('end') or 'unknown'})"
        lines[i] = json.dumps(r, ensure_ascii=False) + ("\n" if ln.endswith("\n") else "")
        n += 1
    if n:
        p.write_text("".join(lines))
    return n


def summary(runs: list[dict] | None = None) -> dict:
    """Runs logged, runs that stopped on an error or without work, and the last logged run (for health.json)."""
    runs = read() if runs is None else runs
    last = runs[-1] if runs else {}
    return {"runs": len(runs), "last_end": last.get("end_utc"), "last_done": len(last.get("done") or []),
            "last_stopped": str(last.get("stopped") or "")[:120] or None}


DONE = Path("docs/data/research_done.json")
# an exchange code as the runs write it: "CAPLIPOINT", "J&KBANK", "BAJAJ-AUTO", "SIMMOND.BO" (upper case, digits, & and -)
_CODE = re.compile(r"^(?=[^.]*[A-Z])[A-Z0-9][A-Z0-9&-]*(?:\.(?:NS|BO))?$")  # at least one letter: not a date
# several codes joined by "/", "," or "and" ("A.NS/B.NS:..."), read per stock below
_CODES = re.compile(r"^[A-Z0-9][A-Z0-9&.-]*(?:\s*(?:/|,|\s(?:and|&|\+)\s)\s*[A-Z0-9][A-Z0-9&.-]*)+$")
# a sentence or clause end: ". " before a capital, bracket or quote (not "Rs. 1" or "e.g. the"), "; ", or the text's end
_SENT_END = re.compile(r"[.!?](?=\s+[A-Z(\"“‘'₹]|\s*$)|;(?=\s)")
HARD_CAP = 600  # a single sentence longer than this is cut at a word, with "…"


def whole(s, cap: int) -> str | None:
    """The text kept to about `cap` characters at a sentence end, never mid-sentence (feedback #354: Completed rows showed
    reviews, red-flag notes and filing reasons cut mid-word, "the company says the probe does not"). Whole sentences that
    fit; when the first sentence is already longer, that whole sentence (up to HARD_CAP, then cut at a word with "…")."""
    s = " ".join(str(s or "").split())
    if len(s) <= cap:
        return s or None
    ends = [m.end() for m in _SENT_END.finditer(s)]
    fit = [e for e in ends if e <= cap]
    longer = [e for e in ends if cap < e <= HARD_CAP]
    if fit or longer:
        e = fit[-1] if fit else longer[0]
        out = s[:e].rstrip()
        return out[:-1] + "." if out.endswith(";") else out
    if len(s) <= HARD_CAP:  # one sentence with no end mark: kept whole
        return s
    cut = s[:HARD_CAP].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut + "…"


def detail(th: dict | None) -> dict | None:
    """What the research holds now, for the expandable Completed row (owner, 28 Nov 2026: "clicking ... shows what happened
    in detail, e.g. dated record found: what that dated record is"): the dated drivers (text, kind, due, said on), the latest
    full review (verdict, date, checks, summary), red-flag reviews, the warning filings read (news_reviews: real or false
    alarm, why, the filing's words), the quick check's finding (owner, 30 Nov 2026: "study no story priced ... could have been
    more clear on what actually happened"), the story check and what R8 still needs."""
    th = th or {}
    if not th:
        return None
    from .funnel import research_missing
    out = {}
    dr = [{"t": whole(d.get("text"), 160) or "", "k": d.get("kind"), "due": str(d.get("due") or "")[:10] or None,
           "on": str(d.get("date") or "")[:10] or None, "src": d.get("source")}
          for d in th.get("drivers") or [] if d.get("due_verified")]
    if dr:
        out["drivers"] = sorted(dr, key=lambda x: x["due"] or "9999")[:6]
    au = th.get("audit") or {}
    if au.get("verdict"):
        out["review"] = {"v": au["verdict"], "date": str(au.get("date") or "")[:10] or None, "checks": len(au.get("checks") or []),
                         "ok": sum(1 for c in au.get("checks") or [] if c.get("ok")), "summary": whole(au.get("summary"), 300)}
    fl = {k: {"v": v.get("verdict"), "note": whole(v.get("note"), 300) or ""} for k, v in (th.get("flag_reviews") or {}).items() if isinstance(v, dict)}
    if fl:
        out["flags"] = fl
    # feedback #326 (29 Nov 2026, "don't know what is false alarm here"): the warning filings the research read, newest
    # first, one per filing (the same file is often listed on both NSE archive hosts, or under two events with one review),
    # with why and the filing's words
    news, seen = [], set()
    for n in sorted((x for x in th.get("news_reviews") or [] if isinstance(x, dict)), key=lambda x: str(x.get("date") or ""), reverse=True):
        f = str(n.get("source") or n.get("url") or "").rsplit("/", 1)[-1]  # the file name: one per filing, on either NSE host
        key = f or f"{n.get('filed')}|{n.get('why')}"  # no link: the filed date and why together, never why alone
        if key in seen:
            continue
        seen.add(key)
        news.append({"v": n.get("verdict"), "filed": str(n.get("filed") or "")[:10] or None, "why": whole(n.get("why"), 300),
                     "quote": whole(n.get("quote"), 300), "src": n.get("source") or n.get("url")})
    if news:
        out["news"] = news[:4]
    tr = th.get("triage") or {}  # the quick check / first study (RESEARCH.md): what it found, in one plain sentence
    if tr.get("outcome") in ("story", "no_story"):
        out["triage"] = {"o": tr["outcome"], "f": tr.get("fails_on"), "t": whole(tr.get("story"), 400),
                         "date": str(tr.get("date") or "")[:10] or None, "basis": tr.get("basis")}
    st = th.get("story") or {}
    if st.get("status"):
        out["story"] = {"status": st["status"], "t": whole(st.get("text"), 160) or ""}
    if th.get("scan") or th.get("scan_raw"):
        out["scan"] = True
    if au.get("verdict") == "pass" and (gaps := research_missing({**th, "scan_raw": th.get("scan") or th.get("scan_raw")})):
        out["pending"] = [g.replace("R8 ", "") for g in gaps]
    return out or None


def plain_result(v: str | None) -> str:
    """A run's result word in plain words after its first token (feedback #282, 28 Nov 2026: "some statements have _"):
    "recheck news_read" -> "recheck news read", "scan+no_dated_driver" -> "scan + no dated driver". The first token stays
    as written: the app and republish.prune_queue read it ("review_flag", "first_study")."""
    v = (v or "done").strip()
    m = re.match(r"[A-Za-z_]+", v)
    head = m.group(0) if m else ""
    rest = v[len(head):].replace("_", " ")
    rest = re.sub(r"\s*\+\s*", " + ", rest)
    return (head + rest).strip()


def completed(days: int = 7, now: datetime | None = None, path: Path | None = None, out_path: Path | None = None,
              theses: dict | None = None) -> dict:
    """docs/data/research_done.json for the app's Research queue > Completed: every item a research run finished in the last
    `days` days, newest run first. Each `done` entry "SYMBOL:result" becomes {"s", "r"} (r: pass / caution / fail for a full
    review, else the task, e.g. enrich, recheck, dismissed); "industries:..." stays a text line. `task` is review / catalyst
    (older lines have none). With `theses` (the verified research) each stock row carries `dated`: its drivers whose due date
    the verifier confirmed, now (feedback #219, 27 Nov 2026: the app said "Dated driver found" for enrich runs that found
    none, e.g. WINDLAS, DSSL, VENKEYS, or had no call to read)."""
    now = now or datetime.now(timezone.utc)
    cut = now - timedelta(days=days)
    runs = []
    for r in read(path or FILE):
        t = r.get("start_utc") or r.get("end_utc")
        if not t or datetime.fromisoformat(t) < cut or not r.get("done"):
            continue
        items = []
        for d in r["done"]:
            k, _, v = str(d).partition(":")
            if k == "industries":
                items.append({"industries": v})
            elif k and not _CODE.match(k.strip()) and not _CODES.match(k.strip()):
                # "price_break (still unknown unless noted):NAM-INDIA SHRIRAMFIN ..." (a label, then many stocks) becomes one
                # row per stock with the label as its result: the label was shown as one stock with every symbol run
                # together (feedback #406, 1 Dec 2026, "details were merged"). A label naming no stock ("review_flag items: all
                # flags already reviewed") finished no item and is left out: the app's text line reads "Industry notes updated"
                label = plain_result(" ".join(k.split()))  # its first word as written: prune_queue reads "promise_history"
                syms = [x for x in re.split(r"[\s,/]+", re.sub(r"\([^)]*\)", " ", v)) if _CODE.match(x)]
                for one in syms:
                    sym = one if "." in one else f"{one}.NS"
                    it = {"s": sym, "r": label}
                    if theses is not None:
                        it["dated"] = sum(1 for x in (theses.get(sym) or {}).get("drivers") or [] if x.get("due_verified"))
                        if (dt := detail(theses.get(sym))):
                            it["detail"] = dt
                    items.append(it)
            elif k:
                # "A.NS/B.NS:..." (one note for two stocks) becomes one row per stock: the app opens each row's stock page,
                # and "BONDADA.NS/CAPLIPOINT.NS" opened an empty page (feedback #136, 26 Nov 2026)
                for one in re.split(r"\s*/\s*|\s*,\s*|\s+(?:and|&|\+)\s+", k):  # "&" only with spaces: J&KBANK and M&M are symbols (review 26 Nov 2026)
                    one = one.strip()  # noqa: PLW2901 strip in place
                    if one:
                        sym = one if "." in one else f"{one}.NS"
                        it = {"s": sym, "r": plain_result(v)}
                        if theses is not None:
                            it["dated"] = sum(1 for x in (theses.get(sym) or {}).get("drivers") or [] if x.get("due_verified"))
                            if (dt := detail(theses.get(sym))):
                                it["detail"] = dt
                        items.append(it)
        runs.append({"task": r.get("task"), "start": t, "approx": r.get("approx", False), "items": items})
    runs.sort(key=lambda x: x["start"], reverse=True)
    out = {"since": cut.date().isoformat(), "days": days, "runs": runs}
    (out_path or DONE).write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    return out


def put(row: dict, path: Path | str = FILE) -> str:
    """Write this run's line (owner, 1 Dec 2026: the run log is written after every item, so stopping at any point is safe):
    the line with the same task and start is replaced, else the line is added at the end. Other lines are kept byte for
    byte. Returns "replaced" or "added"."""
    p = Path(path)
    try:
        lines = p.read_text().splitlines(keepends=True)
    except OSError:
        lines = []
    new = json.dumps(row, ensure_ascii=False) + "\n"
    for i, ln in enumerate(lines):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("task") == row.get("task") and r.get("start") == row.get("start"):
            lines[i] = new if ln.endswith("\n") else new.rstrip("\n")
            p.write_text("".join(lines))
            return "replaced"
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(lines) + new)
    return "added"


if __name__ == "__main__":  # python3 -m narrativ.runlog put '<the run's JSON line>'
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "put":
        raise SystemExit("usage: python3 -m narrativ.runlog put '<JSON line with task and start>'")
    line = json.loads(sys.argv[2])
    if not isinstance(line, dict) or not line.get("task") or not line.get("start"):
        raise SystemExit("the line needs task and start")
    print(put(line))
