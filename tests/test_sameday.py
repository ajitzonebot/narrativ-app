"""Same-day reuse (narrativ/sameday.py; owner, 30 Nov 2026: "it should be check if we have todays latest data - if yes dont
download, if not download"): the rules (day / today / window), the trading-date rollover, atomic writes, a copy that does
not parse, the conditional request (304 / 200), the "not published" and failed-document memos, and one warm-up per NSE
host per run. The mocked two-run simulation is in tests/test_sameday_sim.py."""
import json
import os
from datetime import date, datetime, timedelta, timezone

import pytest
import requests

from narrativ import filings as F
from narrativ import netlog as NL
from narrativ import sameday as SD

IST = SD.IST
# Monday 30 Nov 2026, 18:00 IST (a trading day)
AT = datetime(2026, 11, 30, 18, 0, tzinfo=IST).astimezone(timezone.utc)
TD = date(2026, 11, 30)


@pytest.fixture(autouse=True)
def _counts():
    NL.reset()
    yield
    NL.reset()


def _src(name):
    return {k: v for k, v in (NL.snapshot()["sources"].get(SD.rule(name).source) or {}).items() if v and k in ("reused", "fetched")}


# ------------------------------------------------------------------ trading date
def test_trading_date_weekends_and_holidays():
    assert SD.trading_date(TD, set()) == TD
    assert SD.trading_date(date(2026, 11, 29), set()) == date(2026, 11, 27)  # Sunday -> Friday
    assert SD.trading_date(date(2026, 12, 25), {"2026-12-25"}) == date(2026, 12, 24)  # holiday -> the day before


# ------------------------------------------------------------------ atomic writes
def test_atomic_write_replaces_whole_file_and_leaves_no_temp(tmp_path):
    p = tmp_path / "x" / "copy.bin"
    SD.atomic_write(p, b"old")
    SD.atomic_write(p, "new")
    assert p.read_bytes() == b"new"
    assert [f.name for f in p.parent.iterdir()] == ["copy.bin"]


def test_atomic_write_failure_keeps_the_old_copy(tmp_path, monkeypatch):
    p = tmp_path / "copy.bin"
    SD.atomic_write(p, b"old")

    def boom(a, b):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        SD.atomic_write(p, b"half")
    assert p.read_bytes() == b"old" and [f.name for f in tmp_path.iterdir()] == ["copy.bin"]  # temp removed


# ------------------------------------------------------------------ rules
def test_day_rule_reuses_only_todays_copy_of_the_latest_trading_date():
    SD.done("nse_mcap", covers=TD, data=b"PKdata", at=AT)
    parse = bytes.decode
    assert SD.cached("nse_mcap", parse, expect=TD, at=AT + timedelta(hours=3)) == "PKdata"
    assert SD.cached("nse_mcap", parse, expect=TD + timedelta(days=1), at=AT) is None  # covers an older trading date
    # trading-date rollover: a copy fetched yesterday is never reused, even for the same covered date
    assert SD.cached("nse_mcap", parse, expect=TD, at=AT + timedelta(days=1)) is None
    assert _src("nse_mcap") == {"reused": 1, "fetched": 2}


def test_day_rule_copy_from_before_publication_is_read_again():
    """17:10 run: today's file not out, yesterday's read (covers 27 Nov). 20:10 rerun: must probe again."""
    SD.done("nse_bulk", covers=date(2026, 11, 27), data=b"Date,Symbol\n", at=AT)
    assert SD.cached("nse_bulk", bytes.decode, expect=TD, at=AT + timedelta(hours=3)) is None


def test_window_rule_and_key():
    SD.done("nse_surveillance", data=b"{}", at=AT)
    assert SD.cached("nse_surveillance", json.loads, at=AT + timedelta(minutes=SD.DAILY_MINUTES - 1)) == {}
    assert SD.cached("nse_surveillance", json.loads, at=AT + timedelta(minutes=SD.DAILY_MINUTES)) is None  # window over, no validator
    SD.done("ratings", key=TD, at=AT)
    assert SD.may_reuse("ratings", key=TD, at=AT + timedelta(minutes=10))
    assert not SD.may_reuse("ratings", key=TD + timedelta(days=1), at=AT + timedelta(minutes=10))  # another window
    assert not SD.may_reuse("ratings", key=TD, at=AT + timedelta(minutes=SD.LIST_MINUTES))


def test_today_rule_once_a_day():
    SD.done("nse_holidays", key=TD, at=AT)
    assert SD.may_reuse("nse_holidays", key=TD, at=AT + timedelta(hours=5))
    assert not SD.may_reuse("nse_holidays", key=TD, at=datetime(2026, 12, 1, 0, 30, tzinfo=IST))  # past midnight IST


def test_disabled_never_reuses(monkeypatch):
    SD.done("nse_surveillance", data=b"{}", at=AT)
    monkeypatch.setenv("NARRATIV_FRESH", "0")
    assert SD.cached("nse_surveillance", json.loads, at=AT) is None
    assert not SD.recent("nse_surveillance", at=AT)
    assert _src("nse_surveillance") == {"fetched": 2}


def test_copy_that_does_not_parse_or_changed_is_fetched_again():
    SD.done("nse_equity_list", data=b"SYMBOL,NAME\nA,a\n", at=AT)
    assert SD.cached("nse_equity_list", lambda b: b.decode() if b.startswith(b"SYMBOL") else None, at=AT) is not None
    SD.copy_path("nse_equity_list").write_bytes(b"<html>blocked</html>")  # changed since the stamp
    assert SD.cached("nse_equity_list", bytes.decode, at=AT) is None
    SD.done("nse_equity_list", data=b"<html>blocked</html>", at=AT)

    def strict(b):
        if not b.startswith(b"SYMBOL"):
            raise ValueError("not the list")
        return b
    assert SD.cached("nse_equity_list", strict, at=AT) is None  # parse failure: fetched fresh


def test_store_file_guard(tmp_path):
    store = tmp_path / "nsdl.json"
    store.write_text("{}")
    SD.done("nsdl_fpi", key=TD, file=store, at=AT)
    assert SD.may_reuse("nsdl_fpi", key=TD, file=store, at=AT)
    store.write_text('{"other": 1}')  # another checkout of the store
    assert not SD.may_reuse("nsdl_fpi", key=TD, file=store, at=AT)


# ------------------------------------------------------------------ conditional request
class _CondSession:
    def __init__(self, status, content=b""):
        self.status, self.content, self.calls = status, content, []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, dict(headers or {})))
        r = requests.Response()
        r.status_code, r._content, r.url, r.encoding = self.status, self.content, url, "utf-8"
        r.headers["ETag"] = '"v2"'
        return r


def _stamp_with_validator():
    r = requests.Response()
    r.headers["ETag"] = '"v1"'
    r.headers["Last-Modified"] = "Mon, 30 Nov 2026 02:00:00 GMT"
    SD.done("nse_equity_list", data=b"SYMBOL\nA\n", resp=r, at=AT)


def test_conditional_get_304_reuses_the_copy():
    _stamp_with_validator()
    later = AT + timedelta(minutes=SD.DAILY_MINUTES + 30)
    s = _CondSession(304)
    assert SD.cached("nse_equity_list", bytes.decode, session=s, url="https://x/EQUITY_L.csv", text=True, at=later) == "SYMBOL\nA\n"
    assert s.calls == [("https://x/EQUITY_L.csv", {"If-None-Match": '"v1"', "If-Modified-Since": "Mon, 30 Nov 2026 02:00:00 GMT"})]
    assert SD.stamp("nse_equity_list")["at"] == later.isoformat(timespec="seconds")  # window starts again
    assert _src("nse_equity_list") == {"reused": 1}


def test_conditional_get_200_replaces_the_copy():
    _stamp_with_validator()
    later = AT + timedelta(minutes=SD.DAILY_MINUTES + 30)
    s = _CondSession(200, b"SYMBOL\nA\nB\n")
    assert SD.cached("nse_equity_list", bytes.decode, session=s, url="https://x/EQUITY_L.csv", text=True, at=later) == "SYMBOL\nA\nB\n"
    assert SD.copy_path("nse_equity_list").read_bytes() == b"SYMBOL\nA\nB\n" and SD.stamp("nse_equity_list")["etag"] == '"v2"'
    assert _src("nse_equity_list") == {"fetched": 1}


def test_no_conditional_get_across_days():
    _stamp_with_validator()
    s = _CondSession(304)
    assert SD.cached("nse_equity_list", bytes.decode, session=s, url="https://x/E.csv", at=AT + timedelta(days=1)) is None
    assert s.calls == []  # yesterday's copy: fetched in full, as before


# ------------------------------------------------------------------ memos
def test_missing_weekend_remembered_for_the_day_today_for_a_window():
    sat, url = date(2026, 11, 28), "https://nsearchives.nseindia.com/x_28112026.csv"
    SD.mark_missing(url, sat, at=AT)
    assert SD.missing(url, sat, at=AT + timedelta(hours=5))
    assert not SD.missing(url, sat, at=datetime(2026, 12, 1, 9, 0, tzinfo=IST))  # next IST day
    today_url = "https://nsearchives.nseindia.com/x_30112026.csv"
    SD.mark_missing(today_url, TD, at=AT)
    assert not SD.missing(today_url, TD, at=AT + timedelta(minutes=1))  # today's file is never taken as missing
    fri = date(2026, 11, 27)  # a past trading day: only the window
    SD.mark_missing("u_fri", fri, at=AT)
    assert SD.missing("u_fri", fri, at=AT + timedelta(minutes=SD.MISSING_MINUTES - 1))
    assert not SD.missing("u_fri", fri, at=AT + timedelta(minutes=SD.MISSING_MINUTES))


def test_failed_documents_are_per_job(monkeypatch):
    url = "https://www.example.org/a.pdf"
    monkeypatch.setenv("GITHUB_WORKFLOW", "daily-funnel")
    SD.mark_failed(url, at=AT)
    assert SD.failed(url, at=AT + timedelta(minutes=30))
    assert not SD.failed(url, at=AT + timedelta(minutes=SD.FAILED_MINUTES))
    monkeypatch.setenv("GITHUB_WORKFLOW", "republish")
    assert not SD.failed(url, at=AT + timedelta(minutes=30))  # research filed since may cite a link that now answers


# ------------------------------------------------------------------ one warm-up per NSE host per run
class _WarmSession:
    def __init__(self, log):
        self.log, self.headers, self.cookies = log, {}, requests.cookies.RequestsCookieJar()

    def get(self, url, **_):
        self.log.append(url)
        if "/api/" not in url:
            self.cookies.set("nsit", "abc", domain="www.nseindia.com", path="/", expires=int(datetime.now().timestamp()) + 7200)
        r = requests.Response()
        r.status_code, r._content = (401 if self.log.count(url) == 1 and "/api/" in url else 200), b"{}"
        return r


def test_warm_up_once_per_host_then_shared(monkeypatch):
    log = []
    monkeypatch.setattr(F.requests, "Session", lambda: _WarmSession(log))
    a = F.NSESession()
    b = F.NSESession()
    assert log == ["https://www.nseindia.com/companies-listing/corporate-integrated-filing"]  # one page, not the home page (e14b955870)
    assert b.s.cookies.get("nsit") == "abc"
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    assert b.get("https://www.nseindia.com/api/x") == {}  # a 401 still warms the session itself, as before
    assert log[1:] == ["https://www.nseindia.com/api/x", "https://www.nseindia.com/companies-listing/corporate-integrated-filing",
                       "https://www.nseindia.com/api/x"]
    assert a.s.cookies.get("nsit") == "abc"
    row = NL.snapshot()["sources"]["nse_api"]
    assert (row["fetched"], row["reused"]) == (2, 1)  # warm-ups: a's, b's after the 401; b's first one reused


def test_warm_up_not_shared_when_off_or_old(monkeypatch):
    log = []
    monkeypatch.setattr(F.requests, "Session", lambda: _WarmSession(log))
    monkeypatch.setenv("NARRATIV_FRESH", "0")
    F.NSESession()
    F.NSESession()
    assert len(log) == 2
    monkeypatch.delenv("NARRATIV_FRESH")
    F._warm_jar.clear()
    F.NSESession()
    t, c = F._warm_jar["https://www.nseindia.com"]
    F._warm_jar["https://www.nseindia.com"] = (t - F.WARM_MINUTES * 60, c)
    F.NSESession()
    assert len(log) == 4  # cookies older than WARM_MINUTES: warmed again


class _FailWarm(_WarmSession):
    def get(self, url, **_):
        self.log.append(url)
        raise requests.ConnectionError("down")


def test_failed_warm_up_shares_no_cookies(monkeypatch):  # code review, 30 Nov 2026
    log = []
    F._warm_jar.clear()
    monkeypatch.setattr(F.requests, "Session", lambda: _FailWarm(log))
    F.NSESession()
    assert "https://www.nseindia.com" not in F._warm_jar
    F.NSESession()
    assert len(log) == 4  # nothing shared: the second session warms up itself


def test_filer_list_without_total_is_not_kept(monkeypatch):  # code review, 30 Nov 2026
    from datetime import date
    kept = []
    monkeypatch.setattr(F.sameday, "cached", lambda *a, **k: None)
    monkeypatch.setattr(F.sameday, "done", lambda *a, **k: kept.append(k))

    class NS:
        def __init__(self, ans):
            self.ans = ans

        def get(self, url, params=None):
            return self.ans
    row = {"symbol": "ABC", "creation_Date": "01-Nov-2026 10:00"}
    F.recent_filers(NS({"data": [row]}), date(2026, 11, 30))
    assert kept == []  # no totalCount: a page may be missing, so the read is not reused
    F.recent_filers(NS({"data": [row], "totalCount": 1}), date(2026, 11, 30))
    assert len(kept) == 1


class _HomeRefused(_WarmSession):  # what NSE answered on 1 Dec 2026: the home page 403 (AkamaiGHost), other pages 200
    fail_first = False

    def get(self, url, **_):
        self.log.append(url)
        r = requests.Response()
        path = url.split("nseindia.com", 1)[1]
        r.status_code, r._content = (403 if path == "/" or (self.fail_first and path == F.WARM_PAGES[0]) else 200), b"{}"
        if r.status_code == 200 and "/api/" not in url:
            self.cookies.set("nsit", "abc", domain="www.nseindia.com", path="/", expires=int(datetime.now().timestamp()) + 7200)
        return r


def test_warm_up_asks_no_refused_page(monkeypatch):  # issue log e14b955870: one 403 per session from the home page
    log = []
    monkeypatch.setattr(F.requests, "Session", lambda: _HomeRefused(log))
    ns = F.NSESession()
    assert ns.get("https://www.nseindia.com/api/x") == {}
    assert "https://www.nseindia.com/" not in log and len(log) == 2
    # the first page refused: the second one warms the session, and its cookies are shared
    log.clear()
    F._warm_jar.clear()
    monkeypatch.setattr(_HomeRefused, "fail_first", True)
    F.NSESession()
    assert log == ["https://www.nseindia.com" + p for p in F.WARM_PAGES] and "https://www.nseindia.com" in F._warm_jar
