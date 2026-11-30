"""Outbound request counts per source and outcome (owner, 30 Nov 2026: "1 could be built": request counting with refusal
alarms; TPRM.md sections 12 to 15). Measurement only: nothing here changes what is fetched, when, or how often.

Hooks (install()): every `requests` call goes through requests.adapters.HTTPAdapter.send (our own sessions, NSESession, and
the `bse` and `nselib` packages); yfinance goes through curl_cffi.requests.Session.request. Both are wrapped once per process.
news.py reads its feeds with urllib and records each one itself (record()). Retries and the seconds waited before them are
recorded where our code retries (retry()); reuse of a cached copy vs a download where our code caches (cache()).

Sources by host (HOSTS; first match wins, a host matches itself and its subdomains): nse_api, nse_archives, bse, yahoo, ibbi,
ipo_sites, news, other; any other host is company_site (transcripts, presentations, investor pages). AI, GitHub and
Cloudflare hosts are not data sources and are not counted (SKIP).
Outcomes: ok (status below 400), 403 (401 and 403: NSE answers a block with either), 429, 5xx, other_4xx, timeout, network.

Stages: health.mark(name) closes the counts since the previous mark under `name` (stage_end), as it does for the times.
Output: the daily run's health.json `network` section (section(): this run, other jobs' runs of the last 24 hours, a 7-day
history and alarms). Other jobs append one line per run to data/netlog/<job>.jsonl (job(); the news job to its Actions cache,
data/news_cache/netlog_news.jsonl), committed with their own data (each job owns its file, so two jobs never conflict).
Alarms (alarms()): refusals (403 + 429) over REFUSAL_PCT % of a source's requests in a run with MIN_REQUESTS or more; a source
with no success in a run with MIN_ZERO or more requests; a source's 24-hour refusal rate at least double its 7-day median.

Counting never breaks or slows a fetch: every hook calls the original first and records after it in a try/except, with no I/O.
"""
import atexit
import json
import statistics
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

SOURCES = ("nse_api", "nse_archives", "bse", "yahoo", "ibbi", "company_site", "news", "ipo_sites", "other")
OUTCOMES = ("ok", "403", "429", "5xx", "timeout", "network", "other_4xx")
FIELDS = ("requests", *OUTCOMES, "retries", "wait_s", "reused", "fetched")
HOSTS = (  # (source, host suffixes); first match wins
    ("nse_archives", ("nsearchives.nseindia.com", "archives.nseindia.com", "nsearchives.nseindia.in", "archives.nseindia.in")),
    ("nse_api", ("nseindia.com", "nseindia.in")),
    ("bse", ("bseindia.com",)),
    ("yahoo", ("yahoo.com", "yahooapis.com", "yimg.com")),
    ("ibbi", ("ibbi.gov.in",)),
    ("ipo_sites", ("ipowatch.in", "ipomarket.in")),
    ("news", ("economictimes.indiatimes.com", "business-standard.com", "thehindubusinessline.com", "moneycontrol.com",
              "livemint.com", "rbi.org.in", "pib.gov.in")),
    ("other", ("nsdl.co.in", "worldbank.org", "alphastreet.co.in", "nseix.com")),
)
SKIP = ("github.com", "githubusercontent.com", "googleapis.com", "openrouter.ai", "groq.com", "cloudflare.com",
        "cloudflarestorage.com", "ntfy.sh", "pypi.org", "pythonhosted.org", "localhost", "127.0.0.1")
DIR = Path("data/netlog")
NEWS_FILE = Path("data/news_cache/netlog_news.jsonl")
KEEP_DAYS = 8          # lines kept in a job file
HISTORY_DAYS = 7       # days kept in health.json network.history
REFUSAL_PCT = 5.0      # alarm: refusals over this share of a source's requests ...
MIN_REQUESTS = 50      # ... in a run with at least this many requests from it (also the floor for the median rule)
MIN_ZERO = 3           # alarm: no success at all in a run with at least this many requests from the source
MEDIAN_DAYS = 3        # the median rule needs this many earlier days with requests from the source

_lock = threading.Lock()
_total: dict[str, dict] = {}
_cur: dict[str, dict] = {}            # counts of the stage running now (closed by stage_end)
_stages: dict[str, dict[str, dict]] = {}
_t0 = time.time()


# ---------------------------------------------------------------- classification
def _match(host: str, suffixes) -> bool:
    return any(host == d or host.endswith("." + d) for d in suffixes)


def classify(url: str) -> str | None:
    """Source of a URL, or None for a host that is not a data source (SKIP)."""
    p = urlsplit(str(url or ""))
    host = (p.hostname or "").lower()
    if not host:
        return None
    if host == "raw.githubusercontent.com" and "/eod2_data/" in p.path:  # the weekly split cross-check's third-party data
        return "other"
    if _match(host, SKIP):
        return None
    for src, suffixes in HOSTS:
        if _match(host, suffixes):
            return src
    return "company_site"


def outcome(status=None, exc: BaseException | None = None) -> str:
    """ok, 403 (401 or 403), 429, 5xx, other_4xx, timeout or network."""
    if exc is not None:
        code = getattr(exc, "code", None)  # urllib's HTTPError carries the status
        if isinstance(code, int) and code >= 100:
            return outcome(code)
        reason = getattr(exc, "reason", None)
        text = f"{type(exc).__name__} {exc} {reason or ''}".lower()
        return "timeout" if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError) or "timeout" in text \
            or "timed out" in text else "network"
    s = int(status or 0)
    if s < 400:
        return "ok"
    if s in (401, 403):
        return "403"
    if s == 429:
        return "429"
    return "5xx" if s >= 500 else "other_4xx"


def _source(where: str) -> str | None:
    return where if where in SOURCES else classify(where)


# ---------------------------------------------------------------- counting (never raises)
def _add(src: str, **kv) -> None:
    with _lock:
        for d in (_total, _cur):
            row = d.setdefault(src, {})
            for k, v in kv.items():
                row[k] = row.get(k, 0) + v


def record(url: str, status=None, exc: BaseException | None = None) -> None:
    """One outbound request and how it ended."""
    try:
        src = classify(url)
        if src:
            _add(src, requests=1, **{outcome(status, exc): 1})
    except Exception:  # noqa: BLE001  counting must never break a fetch
        pass


def retry(where: str, seconds: float = 0, again: bool = True) -> None:
    """A wait of `seconds` after a failed try (where = URL or source); a retry when another try follows (`again`)."""
    try:
        src = _source(where)
        if src:
            _add(src, retries=int(bool(again)), wait_s=float(seconds or 0))
    except Exception:  # noqa: BLE001
        pass


def cache(where: str, reused: int = 0, fetched: int = 0) -> None:
    """Items served from our own cached copy (reused) vs items that needed a download (fetched)."""
    try:
        src = _source(where)
        if src and (reused or fetched):
            _add(src, reused=int(reused), fetched=int(fetched))
    except Exception:  # noqa: BLE001
        pass


def stage_end(name: str) -> None:
    """Counts since the previous stage_end belong to stage `name` (called by health.mark)."""
    global _cur
    try:
        with _lock:
            done, _cur = _cur, {}
            st = _stages.setdefault(str(name), {})
            for src, row in done.items():
                tgt = st.setdefault(src, {})
                for k, v in row.items():
                    tgt[k] = tgt.get(k, 0) + v
    except Exception:  # noqa: BLE001
        pass


def reset() -> None:
    global _total, _cur, _stages, _t0
    with _lock:
        _total, _cur, _stages, _t0 = {}, {}, {}, time.time()


# ---------------------------------------------------------------- hooks
def install() -> None:
    """Wrap requests' HTTPAdapter.send and curl_cffi's Session.request (each once)."""
    try:
        from requests.adapters import HTTPAdapter
        if not getattr(HTTPAdapter.send, "_netlog", False):
            HTTPAdapter.send = _wrap_send(HTTPAdapter.send)
    except Exception:  # noqa: BLE001
        pass
    try:
        from curl_cffi.requests import Session as CurlSession
        if not getattr(CurlSession.request, "_netlog", False):
            CurlSession.request = _wrap_curl(CurlSession.request)
    except Exception:  # noqa: BLE001  no curl_cffi: yfinance then uses requests, counted above
        pass


def _wrap_send(orig):
    def send(self, request, *a, **k):
        try:
            r = orig(self, request, *a, **k)
        except Exception as e:
            record(getattr(request, "url", ""), exc=e)
            raise
        record(getattr(request, "url", ""), status=getattr(r, "status_code", None))
        return r
    send._netlog = True  # type: ignore[attr-defined]
    return send


def _wrap_curl(orig):
    def request(self, method, url, *a, **k):
        try:
            r = orig(self, method, url, *a, **k)
        except Exception as e:
            record(url, exc=e)
            raise
        record(url, status=getattr(r, "status_code", None))
        return r
    request._netlog = True  # type: ignore[attr-defined]
    return request


# ---------------------------------------------------------------- summaries
def summary(row: dict | None) -> dict:
    """Counts of one source with every field and the refusal % ((403 + 429) / requests)."""
    row = row or {}
    out = {k: (round(row.get(k, 0), 1) if k == "wait_s" else int(row.get(k, 0))) for k in FIELDS}
    n = out["requests"]
    out["refusal_pct"] = round((out["403"] + out["429"]) / n * 100, 1) if n else None
    return out


def _compact(rows: dict) -> dict:
    """{source: non-zero counts} (job files and stages stay small)."""
    return {s: {k: (round(v, 1) if k == "wait_s" else v) for k, v in r.items() if v} for s, r in sorted(rows.items()) if any(r.values())}


def snapshot() -> dict:
    with _lock:
        total = {s: dict(r) for s, r in _total.items()}
        stages = {n: {s: dict(r) for s, r in st.items()} for n, st in _stages.items()}
    return {"sources": total, "stages": stages}


def merge(*rows_list: dict) -> dict:
    out: dict[str, dict] = {}
    for rows in rows_list:
        for s, r in (rows or {}).items():
            tgt = out.setdefault(s, {})
            for k, v in (r or {}).items():
                if k in FIELDS:
                    tgt[k] = tgt.get(k, 0) + (v or 0)
    return out


# ---------------------------------------------------------------- other jobs
def path_of(job: str) -> Path:
    return NEWS_FILE if job == "news" else DIR / f"{job}.jsonl"


def save_job(job: str, path: Path | None = None, now: datetime | None = None) -> bool:
    """Append this process's counts as one line to the job's file (lines older than KEEP_DAYS dropped), then start again
    from zero. Nothing is written when no request was counted (no commit just for an empty line)."""
    try:
        snap = snapshot()["sources"]
        if not any(r.get("requests") for r in snap.values()):
            return False
        now = now or datetime.now(timezone.utc)
        p = Path(path or path_of(job))
        p.parent.mkdir(parents=True, exist_ok=True)
        cut = (now - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
        keep = [ln for ln in (p.read_text().splitlines() if p.exists() else []) if ln.strip() and _at(ln) >= cut]
        line = {"job": job, "at": now.isoformat(timespec="seconds"), "minutes": round((time.time() - _t0) / 60, 1),
                "sources": _compact(snap)}
        p.write_text("".join(x + "\n" for x in [*keep, json.dumps(line, separators=(",", ":"))]))
        reset()
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[netlog] {job}: counts not saved: {e}")
        return False


def _at(ln: str) -> str:
    try:
        return str(json.loads(ln).get("at") or "")
    except Exception:  # noqa: BLE001
        return ""


def job(name: str) -> None:
    """For a job's entry point: count this process's requests and save them to the job's file when it exits."""
    install()
    atexit.register(save_job, name)


def recent_jobs(now: datetime | None = None, hours: int = 24, files: list[Path] | None = None) -> list[dict]:
    """Other jobs' runs of the last `hours` hours, newest first."""
    now = now or datetime.now(timezone.utc)
    cut = (now - timedelta(hours=hours)).isoformat(timespec="seconds")
    out = []
    for f in files if files is not None else [*sorted(DIR.glob("*.jsonl")), NEWS_FILE]:
        try:
            lines = f.read_text().splitlines() if f.exists() else []
        except Exception:  # noqa: BLE001
            continue
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and str(r.get("at") or "") >= cut and isinstance(r.get("sources"), dict):
                out.append(r)
    return sorted(out, key=lambda r: str(r.get("at")), reverse=True)


# ---------------------------------------------------------------- alarms and the health section
def alarms(rows: dict, run: str) -> list[dict]:
    """The per-run rules for one run's counts {source: counts}."""
    out = []
    for src, r in sorted(rows.items()):
        x = summary(r)
        n, ref = x["requests"], x["403"] + x["429"]
        if n >= MIN_REQUESTS and x["refusal_pct"] is not None and x["refusal_pct"] > REFUSAL_PCT:
            out.append({"source": src, "rule": "refusals", "run": run,
                        "line": f"[network] {src}: {x['refusal_pct']}% of {n} requests refused (403 {x['403']}, 429 {x['429']}) "
                                f"in the {run} (alarm: over {REFUSAL_PCT:g}% with {MIN_REQUESTS}+ requests)"})
        if n >= MIN_ZERO and x["ok"] == 0:
            out.append({"source": src, "rule": "no success", "run": run,
                        "line": f"[network] {src}: no successful request of {n} in the {run} (refused {ref}, 5xx {x['5xx']}, "
                                f"timeouts {x['timeout']}, network errors {x['network']}, other 4xx {x['other_4xx']})"})
    return out


def median_alarms(day: dict, history: list[dict]) -> list[dict]:
    """A source whose refusal rate over the last 24 hours is at least double its median over the earlier days."""
    out = []
    for src, r in sorted(day.items()):
        x = summary(r)
        if x["requests"] < MIN_REQUESTS or not x["refusal_pct"]:
            continue
        prior = [h["sources"][src]["refusal_pct"] for h in history[:HISTORY_DAYS]
                 if isinstance((h.get("sources") or {}).get(src), dict) and h["sources"][src].get("refusal_pct") is not None]
        if len(prior) < MEDIAN_DAYS:
            continue
        med = statistics.median(prior)
        if med > 0 and x["refusal_pct"] >= 2 * med:
            out.append({"source": src, "rule": "above median", "run": "last 24 hours",
                        "line": f"[network] {src}: {x['refusal_pct']}% of {x['requests']} requests refused in the last 24 hours, "
                                f"at least double its {len(prior)}-day median of {med:g}%"})
    return out


def section(prev: dict | None, today: str, now: datetime | None = None, files: list[Path] | None = None) -> dict:
    """health.json `network`: this run (per source and per stage), other jobs' runs of the last 24 hours, their sum, a
    HISTORY_DAYS history (carried from the previous health.json; a rerun replaces the same day) and the alarms."""
    snap = snapshot()
    jobs = recent_jobs(now, files=files)
    day = merge(snap["sources"], *[j["sources"] for j in jobs])
    history = [h for h in ((prev or {}).get("network") or {}).get("history") or [] if isinstance(h, dict) and h.get("date") != today]
    found = alarms(snap["sources"], "daily run")
    for j in jobs:
        found += alarms(j["sources"], f"{j.get('job')} job of {str(j.get('at'))[:16]}")
    found += median_alarms(day, history)
    entry = {"date": today, "sources": {s: {k: v for k, v in summary(r).items() if k in ("requests", "ok", "403", "429", "refusal_pct")}
                                        for s, r in sorted(day.items())}}
    return {"run": {s: summary(r) for s, r in sorted(snap["sources"].items())},
            "stages": {n: _compact(st) for n, st in snap["stages"].items() if _compact(st)},
            "jobs": [{"job": j.get("job"), "at": j.get("at"), "sources": j["sources"]} for j in jobs],
            "last_24h": {s: summary(r) for s, r in sorted(day.items())},
            "alarms": found, "history": [entry, *history][:HISTORY_DAYS],
            "rules": {"refusal_pct": REFUSAL_PCT, "min_requests": MIN_REQUESTS, "min_zero": MIN_ZERO, "median_days": MEDIAN_DAYS}}


def screen(net: dict) -> dict:
    """One line per source for the Data pipeline screen's sources list (scalars only)."""
    out = {}
    for s, x in (net.get("last_24h") or {}).items():
        reuse = f", {x['reused']} reused / {x['fetched']} fetched" if x["reused"] or x["fetched"] else ""
        out[s] = f"{x['requests']} requests, {x['refusal_pct'] or 0:g}% refused, {x['retries']} retries{reuse}"
    return out


def issues(net: dict | None) -> list[dict]:
    """One issue-log entry per source with an alarm: a stable title, so the log adds a sighting instead of a new row."""
    by: dict[str, list[str]] = {}
    for a in (net or {}).get("alarms") or []:
        by.setdefault(a["source"], []).append(a["line"])
    return [{"title": f"network: {s} requests refused or failing", "detail": "\n".join(v[:5])} for s, v in sorted(by.items())]
