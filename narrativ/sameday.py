"""Same-day reuse of exchange downloads (owner, 30 Nov 2026: "it should be check if we have todays latest data - if yes dont
download, if not download. This check can save additional download times"; approved "yes we can do 1 2 3").

Why: NSE's terms prohibit automated collection and a block is the biggest data risk (TPRM.md section 12); a rerun on the
same day repeated requests whose answers could not have changed. Correctness first: a copy is reused only when its rule
says it is today's latest; otherwise the source is fetched exactly as before. The first run of a day fetches everything,
because every rule needs a stamp written earlier the same IST day.

Stamps: data/source_cache/fresh/<name>.json (the sources cache the daily job restores and saves), one per named source:
{"name", "day" (IST calendar day of the fetch), "at" (UTC time the fetch ended), "key" (the window or day it was for),
"covers" (the trading date a dated file covers), "etag", "last_modified", "length" (the server's own version marker, from
the response headers), "sha1" (of the copy)}. A downloaded file's copy sits next to it (<name>.bin, checked by sha1).
Rules (RULES, per source; the reason for each is in its `why`):
  day     a dated once-a-day file: reused when fetched today (IST) and it covers the latest trading date (trading_date():
          a weekday that is not an NSE holiday in docs/data/holidays.json; a year NSE has not published counts every
          weekday, so a holiday then never matches and the file is fetched as before)
  today   once a day: reused when fetched today (IST) for the same key
  window  can change within the day: reused when fetched today (IST) for the same key less than `minutes` ago; after that,
          when the stamp holds a validator (ETag / Last-Modified), one conditional GET: 304 reuses the copy, 200 replaces it
A stamp from another IST day is never reused (trading-date rollover). A copy that is missing, changed or does not parse is
fetched again. Writes are atomic (temp file, then rename). Every decision is counted by narrativ/netlog.py as reused or
fetched. NARRATIV_FRESH=0 turns reuse off (everything fetched; stamps are still written).

Also here: "no file published" answers for dated daily files (missing(); bhav / index / F&O probes) and failed document
URLs (failed(); narrativ/verify.py), remembered for the day or a short window as their rules say.
"""
import hashlib
import json
import os
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import holidays, netlog

DIR = Path("data/source_cache/fresh")
IST = timezone(timedelta(hours=5, minutes=30))
LIST_MINUTES = 60      # market-wide filing lists: new filings arrive all day, so a rerun reuses a list read in the last hour
DAILY_MINUTES = 120    # undated daily lists NSE / NSDL revise outside market hours
MISSING_MINUTES = 60   # "not published" for a past trading day's file (it can still appear); today's file is never remembered
FAILED_MINUTES = 120   # a document URL that failed in this job today is not asked again within this window


@dataclass(frozen=True)
class Rule:
    kind: str            # day | today | window
    source: str          # netlog source the decision is counted under
    minutes: int = 0     # window only
    why: str = ""


RULES: dict[str, Rule] = {
    # (2) universe, narrativ/universe.py
    "nse_mcap": Rule("day", "nse_archives", 0, "archives/equities/bhavcopy/pr/PR<DDMMYY>.zip: one file per trading day, named "
                     "by its date (universe._nse_mcap); covers = that date"),
    "nse_equity_list": Rule("window", "nse_archives", DAILY_MINUTES, "content/equities/EQUITY_L.csv: no date in the file, "
                            "so it may change within the day; past the window a conditional GET"),
    "nse_sme_list": Rule("window", "nse_archives", DAILY_MINUTES, "emerge/corporates/content/SME_EQUITY_L.csv: as EQUITY_L"),
    # (3) daily files
    "nse_bulk": Rule("day", "nse_archives", 0, "content/equities/bulk.csv: 'the latest trading day' (exchange.bulk_deals), "
                     "every row dated; covers = the newest row date, so a file still holding yesterday's deals is read again"),
    "nse_surveillance": Rule("window", "nse_api", DAILY_MINUTES, "api/reportGSM, api/reportASM and content/equities/"
                             "suspension.csv: 'current lists' with no date (nsedaily.surveillance); when NSE changes them "
                             "is not recorded here, so a window, not once a day"),
    "nse_holidays": Rule("today", "nse_api", 0, "api/holiday-master: NSE lists one calendar year at a time "
                         "(holidays.py); once a day, and only when docs/data/holidays.json says it was updated today"),
    "nsdl_fpi": Rule("window", "other", DAILY_MINUTES, "NSDL Latest.aspx + Yearwise.aspx: settlement-reported (nsdl.py), "
                     "publication time not recorded here: window; the store is in git, so its sha1 is checked too"),
    # (4) market-wide filing lists: a rerun within LIST_MINUTES skips the call; the stores' own windows and overlaps are kept
    "filings_list": Rule("window", "nse_api", LIST_MINUTES, "integrated-filing-results (Financials), filings.recent_filers"),
    "nse_results_calendar": Rule("window", "nse_api", LIST_MINUTES, "api/event-calendar, exchange.results_calendar"),
    "bse_results_calendar": Rule("window", "bse", LIST_MINUTES, "BSE result calendar, exchange.results_calendar"),
    "shp_list": Rule("window", "nse_api", LIST_MINUTES, "corporate-share-holdings-master market-wide, shp._market_wide"),
    "nse_announcements": Rule("window", "nse_api", LIST_MINUTES, "corporate-announcements, announcements.refresh"),
    "nse_comms": Rule("window", "nse_api", LIST_MINUTES, "corporate-announcements (investor communication), comms.refresh"),
    "corp_dividends": Rule("window", "nse_api", LIST_MINUTES, "corporates-corporateActions, corpfil._dividends"),
    "corp_splits": Rule("window", "nse_api", LIST_MINUTES, "corporates-corporateActions, corpfil._splits"),
    "corp_pref": Rule("window", "nse_api", LIST_MINUTES, "corporate-further-issues-pref, corpfil._preferential"),
    "corp_gov_list": Rule("window", "nse_api", LIST_MINUTES, "integrated-filing-results (Governance), corpfil._governance"),
    "bse_actions": Rule("window", "bse", LIST_MINUTES, "BSE upcoming corporate actions, corpfil._bse_dividends"),
    "ratings": Rule("window", "nse_api", LIST_MINUTES, "credit-rating-sdd-reg30, last DAILY_DAYS, ratings.refresh"),
    "bse_announcements": Rule("window", "bse", LIST_MINUTES, "BSE announcements, market-wide days since the last run, bseann"),
    "ibbi": Rule("window", "ibbi", LIST_MINUTES, "IBBI public announcements, newest pages, ibbi.refresh"),
}

_lock = threading.Lock()


def enabled() -> bool:
    return os.environ.get("NARRATIV_FRESH", "1") != "0"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def ist_day(at: datetime | None = None) -> date:
    return (at or now_utc()).astimezone(IST).date()


def trading_date(day: date, hol: set[str] | None = None) -> date:
    """The latest NSE trading day on or before `day`: a weekday that is not a stored NSE holiday."""
    hol = holidays.load() if hol is None else hol
    d = day
    for _ in range(15):
        if holidays.is_trading_day(d, hol):
            return d
        d -= timedelta(days=1)
    return day


def atomic_write(path: Path, data: bytes | str) -> None:
    """Write to a temp file in the same folder, then rename over the target: a reader sees the old or the new copy, never
    half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data.encode() if isinstance(data, str) else data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def rule(name: str) -> Rule:
    return RULES.get(name) or Rule("window", "other", LIST_MINUTES)


def stamp_path(name: str) -> Path:
    return DIR / f"{name}.json"


def copy_path(name: str) -> Path:
    return DIR / f"{name}.bin"


def stamp(name: str) -> dict | None:
    try:
        s = json.loads(stamp_path(name).read_text())
        return s if isinstance(s, dict) else None
    except (OSError, ValueError):
        return None


def _sha1(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def _count(where: str, reused: bool) -> None:
    netlog.cache(where, reused=int(reused), fetched=int(not reused))


def note(name: str, reused: bool) -> None:
    """Count one decision for `name` (for callers that check is_fresh() and their own store themselves)."""
    _count(rule(name).source, reused)


def _file_sha1(path) -> str | None:
    try:
        return _sha1(Path(path).read_bytes())
    except OSError:
        return None


def is_fresh(name: str, st: dict | None, key=None, expect=None, at: datetime | None = None, file=None) -> bool:
    """The rule check of a stamp (nothing counted). `file`: a store kept outside the sources cache (in git); the stamp
    holds its sha1 from the fetch, and a store that changed since (another checkout) is not reused."""
    if not st:
        return False
    at = at or now_utc()
    if st.get("day") != str(ist_day(at)):
        return False  # fetched on another IST day: never reused
    if key is not None and st.get("key") != str(key):
        return False
    if file is not None and (not st.get("file_sha1") or st.get("file_sha1") != _file_sha1(file)):
        return False
    r = rule(name)
    if r.kind == "day":
        return expect is not None and st.get("covers") == str(expect)
    if r.kind == "today":
        return True
    try:
        t = datetime.fromisoformat(str(st.get("at")))
    except ValueError:
        return False
    return timedelta(0) <= at - t < timedelta(minutes=r.minutes)


def may_reuse(name: str, key=None, expect=None, at: datetime | None = None, file=None) -> bool:
    """recent() without counting: for callers that count their own items (months, pages)."""
    return enabled() and is_fresh(name, stamp(name), key, expect, at, file)


def recent(name: str, key=None, expect=None, at: datetime | None = None, file=None) -> bool:
    """True when `name` may be reused (counted as reused); False when it must be fetched (counted as fetched). For sources
    whose own store is the cached copy (filing lists, NSDL): the caller skips the request on True."""
    ok = enabled() and is_fresh(name, stamp(name), key, expect, at, file)
    _count(rule(name).source, ok)
    return ok


def done(name: str, key=None, covers=None, data: bytes | str | None = None, resp=None, at: datetime | None = None,
         file=None) -> None:
    """Stamp a successful fetch (call only when the whole fetch succeeded); with `data`, the copy is written first; with
    `file`, that store's sha1 (written already). Never raises: a stamp that cannot be written only means no reuse."""
    try:
        at = at or now_utc()
        rec = {"name": name, "day": str(ist_day(at)), "at": at.isoformat(timespec="seconds"),
               "key": None if key is None else str(key), "covers": None if covers is None else str(covers)}
        if file is not None:
            rec["file_sha1"] = _file_sha1(file)
        if data is not None:
            b = data.encode() if isinstance(data, str) else data
            atomic_write(copy_path(name), b)
            rec["sha1"] = _sha1(b)
        h = getattr(resp, "headers", None) or {}
        for k, hk in (("etag", "ETag"), ("last_modified", "Last-Modified"), ("length", "Content-Length")):
            if h.get(hk):
                rec[k] = h.get(hk)
        atomic_write(stamp_path(name), json.dumps(rec))
    except Exception as e:  # noqa: BLE001
        print(f"[sameday] {name}: stamp not written: {e}")


def _renew(name: str, st: dict, at: datetime) -> None:
    try:
        atomic_write(stamp_path(name), json.dumps({**st, "day": str(ist_day(at)), "at": at.isoformat(timespec="seconds")}))
    except Exception as e:  # noqa: BLE001
        print(f"[sameday] {name}: stamp not renewed: {e}")


def load_copy(name: str, parse, st: dict | None = None):
    """parse(bytes of the copy), or None when the copy is missing, differs from its stamp's sha1, or does not parse."""
    st = st if st is not None else stamp(name)
    try:
        b = copy_path(name).read_bytes()
        if not st or st.get("sha1") != _sha1(b):
            return None
        return parse(b)
    except Exception:  # noqa: BLE001  a copy that does not parse is fetched fresh
        return None


def cached(name: str, parse, key=None, expect=None, session=None, url: str | None = None, text: bool = False,
           at: datetime | None = None, timeout: float = 60):
    """The parsed copy of a downloaded file when its rule allows reuse, else None (the caller then fetches exactly as
    before and calls done(name, ..., data=what it read)). parse(bytes) returns the value, or None / raises when the bytes
    are not a good copy. A window source past its window, fetched earlier today with a validator, gets one conditional
    GET through `session`: 304 reuses the copy; 200 is parsed and replaces it (text=True stores resp.text as UTF-8, as the
    caller reads it)."""
    if not enabled():
        _count(rule(name).source, False)
        return None
    at = at or now_utc()
    st = stamp(name)
    val = load_copy(name, parse, st)
    if val is None or not st:
        _count(rule(name).source, False)
        return None
    if is_fresh(name, st, key, expect, at):
        _count(rule(name).source, True)
        return val
    same_day = st.get("day") == str(ist_day(at)) and (key is None or st.get("key") == str(key))
    if rule(name).kind == "window" and same_day and session is not None and url and (st.get("etag") or st.get("last_modified")):
        h = {k: v for k, v in (("If-None-Match", st.get("etag")), ("If-Modified-Since", st.get("last_modified"))) if v}
        try:
            r = session.get(url, headers=h, timeout=timeout)
        except Exception:  # noqa: BLE001
            r = None
        if r is not None and r.status_code == 304:
            _renew(name, st, at)
            _count(rule(name).source, True)
            return val
        if r is not None and r.status_code == 200:
            data = r.text.encode() if text else r.content
            try:
                new = parse(data)
            except Exception:  # noqa: BLE001
                new = None
            if new is not None:
                done(name, key=key, covers=st.get("covers"), data=data, resp=r, at=at)
                _count(rule(name).source, False)
                return new
    _count(rule(name).source, False)
    return None


# ------------------------------------------------------------------ memos: "no file published", failed documents
def _memo_path(kind: str) -> Path:
    return DIR / f"{kind}.json"


def _memo(kind: str) -> dict:
    try:
        m = json.loads(_memo_path(kind).read_text())
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _memo_put(kind: str, k: str, rec: dict, at: datetime) -> None:
    try:
        with _lock:
            today = str(ist_day(at))
            m = {x: v for x, v in _memo(kind).items() if isinstance(v, dict) and v.get("day") == today}  # other days dropped
            m[k] = rec
            atomic_write(_memo_path(kind), json.dumps(m, separators=(",", ":")))
    except Exception as e:  # noqa: BLE001
        print(f"[sameday] {kind}: not written: {e}")


def missing(url: str, d: date, at: datetime | None = None) -> bool:
    """True when the file for day `d` at `url` answered "not published" earlier today and still counts as missing (counted
    as reused; on False nothing is counted, the caller fetches): a past day that is not a trading day (weekend, NSE
    holiday) for the rest of the IST day; a past trading day's file for MISSING_MINUTES. Today's file is never taken as
    missing: NSE publishes the day's files in the evening, the daily run retries at 20:10 and 22:10 IST for them, and the
    workflow's skip step probes today's file minutes before the run."""
    if not enabled():
        return False
    at = at or now_utc()
    if d >= ist_day(at):
        return False
    x = _memo("missing").get(url)
    if not isinstance(x, dict) or x.get("day") != str(ist_day(at)):
        return False
    try:
        age = at - datetime.fromisoformat(str(x.get("at")))
    except ValueError:
        return False
    whole_day = d < ist_day(at) and not holidays.is_trading_day(d, holidays.load())
    ok = age >= timedelta(0) and (whole_day or age < timedelta(minutes=MISSING_MINUTES))
    if ok:
        netlog.cache(url, reused=1)
    return ok


def mark_missing(url: str, d: date, at: datetime | None = None) -> None:
    at = at or now_utc()
    if d >= ist_day(at):
        return  # today's file: never remembered as missing
    _memo_put("missing", url, {"day": str(ist_day(at)), "at": at.isoformat(timespec="seconds"), "d": str(d)}, at)


def _job() -> str:
    return os.environ.get("GITHUB_WORKFLOW") or "local"


def failed(url: str, at: datetime | None = None) -> bool:
    """True when this job (GITHUB_WORKFLOW) failed to fetch `url` today less than FAILED_MINUTES ago (counted as reused).
    Other jobs (republish) ask again: research filed since may cite a link that now answers."""
    if not enabled():
        return False
    at = at or now_utc()
    x = _memo("failed").get(url)
    if not isinstance(x, dict) or x.get("day") != str(ist_day(at)) or x.get("job") != _job():
        return False
    try:
        age = at - datetime.fromisoformat(str(x.get("at")))
    except ValueError:
        return False
    ok = timedelta(0) <= age < timedelta(minutes=FAILED_MINUTES)
    if ok:
        netlog.cache(url, reused=1)
    return ok


def mark_failed(url: str, at: datetime | None = None) -> None:
    at = at or now_utc()
    _memo_put("failed", url, {"day": str(ist_day(at)), "at": at.isoformat(timespec="seconds"), "job": _job()}, at)
