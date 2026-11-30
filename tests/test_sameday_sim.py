"""Same-day reuse, measured on a mocked network (narrativ/sameday.py; owner, 30 Nov 2026). Every fetch the rule touches runs
through the real requests stack against recorded answers (a fake transport under HTTPAdapter.send, counted by
narrativ/netlog.py's own hook; the `bse` library is replaced by a recording fake):

- a first run of the day gives the same outputs with the helper on and off (everything fetched either way);
- a second run the same day reuses, and its outputs equal the first run's;
- requests per source on the second run, before (helper off) and after (helper on): printed with -s, and checked.
"""
import email.message
import gzip
import io
import json
import re
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from requests.adapters import HTTPAdapter
from requests.structures import CaseInsensitiveDict

from narrativ import netlog as NL
from narrativ import sameday as SD

TODAY = SD.ist_day()
NOON = datetime.combine(TODAY, datetime.min.time(), SD.IST) + timedelta(hours=12)  # the helper's clock in these runs
TD = SD.trading_date(TODAY, set())          # no holidays file in the test folder: the latest weekday
YDAY = TODAY - timedelta(days=1)
TODAY_PROBE = int(TODAY.weekday() >= 5)  # today's file is never remembered as missing: on a weekend each run asks for it once


# ------------------------------------------------------------------ recorded answers
def _zip(name: str, text: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(name, text)
    return b.getvalue()


def _bhav(d: date) -> str:
    return ("SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, "
            "TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
            f"AAA, EQ, {d:%d-%b-%Y}, 100, 101, 105, 99, 104, 104, 102, 1000, 1, 10, 500, 50.0\n")


def _idx(d: date) -> str:
    return ("Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume\n"
            f"Nifty 50,{d:%d-%m-%Y},100,110,90,105,5,5,1000\n")


def _fo(d: date) -> bytes:
    return _zip("fo.csv", "TckrSymb,OptnTp,OpnIntrst,TradDt\n"
                f"NIFTY,CE,100,{d}\nNIFTY,PE,80,{d}\n")


EQUITY_L = "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\nAAA,Aaa Ltd,EQ,01-JAN-2010,INE000A01011\nBBB,Bbb Ltd,EQ,02-FEB-2012,INE000B01012\n"
SME_L = "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, ISIN NUMBER\nSMX,Smx Ltd,SM,03-MAR-2020,INE000C01013\n"
MCAP = ("Trade Date,Symbol,Series,Security Name,Category,Last Trade Date,Face Value(Rs.),Issue Size,Close Price/Paid up value(Rs.),Market Cap(Rs.)\n"
        f"{TD:%d %b %Y},AAA,EQ,Aaa Ltd,Listed,{TD:%d %b %Y},10,100000000,500.5,50050000000\n"
        f"{TD:%d %b %Y},BBB,EQ,Bbb Ltd,Listed,{TD:%d %b %Y},10,10000000,300,3000000000\n"
        f"{TD:%d %b %Y},SMX,SM,Smx Ltd,Listed,{TD:%d %b %Y},10,10000000,50,5000000000\n")
IBBI_ROW = "<tr><td>CIRP</td><td>27-11-2026</td><td>x</td><td>Debtor Ltd</td><td>Bank Ltd</td><td>IP One</td></tr>"


def _answer(method: str, url: str, headers) -> tuple[int, bytes, dict]:
    u = urlsplit(url)
    host, path, q = u.hostname or "", u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
    js = lambda x: (200, json.dumps(x).encode(), {"Content-Type": "application/json"})  # noqa: E731
    if host == "www.nseindia.com":
        if not path.startswith("/api/"):  # warm-up pages
            return 200, b"<html></html>", {"Set-Cookie": "nsit=abc; Path=/; Max-Age=7200"}
        api = path[5:]
        if api == "event-calendar":
            return js([{"symbol": "AAA", "purpose": "Financial Results", "date": f"{TODAY + timedelta(days=5):%d-%b-%Y}"}])
        if api == "reportGSM":
            return js([{"symbol": "GGG", "survDesc": "GSM Stage I"}])
        if api == "reportASM":
            return js({"longterm": {"data": [{"symbol": "AAA", "survDesc": "Long Term ASM Stage II", "asmSurvIndicator": "Stage II"}]}})
        if api == "fiidiiTradeReact":
            return js([{"category": "FII/FPI", "date": f"{TD:%d-%b-%Y}", "netValue": "-1200.5"},
                       {"category": "DII", "date": f"{TD:%d-%b-%Y}", "netValue": "900.25"}])
        if api == "holiday-master":
            return js({"CM": [{"tradingDate": "15-Aug-2025"}]})
        if api == "integrated-filing-results":
            if "Governance" in q.get("type", ""):
                return js({"data": [{"symbol": "AAA", "qe_Date": "30-Sep-2026", "xbrl": "https://www.nseindia.com/api/xbrl/GOV_AAA.xml"}], "totalCount": 1})
            return js({"data": [{"symbol": "AAA", "creation_Date": "28-NOV-2026 18:00:00"}], "totalCount": 1})
        if api == "xbrl/GOV_AAA.xml":
            return 200, b"<xbrl></xbrl>", {"Content-Type": "text/xml"}
        if api == "corporate-share-holdings-master":
            return js([{"symbol": "AAA", "date": "30-SEP-2026", "pr_and_prgrp": "55.5", "public_val": "44.5",
                        "xbrl": "https://nsearchives.nseindia.com/corporate/xbrl/-", "revisedData": "N"}])
        if api == "corporate-announcements":
            return js([{"symbol": "AAA", "an_dt": f"{YDAY:%d-%b-%Y} 18:00:00", "desc": "Analysts/Institutional Investor Meet/Con. Call Updates",
                        "attchmntText": "Aaa Ltd has informed the Exchange about the transcript of the earnings call",
                        "attchmntFile": "https://nsearchives.nseindia.com/corporate/AAA_transcript.pdf"}])
        if api == "corporates-corporateActions":
            return js([{"symbol": "AAA", "subject": "Dividend - Rs 2 Per Share", "exDate": f"{YDAY:%d-%b-%Y}"}])
        if api in ("corporate-further-issues-pref", "corporates-pit"):
            return js({"data": []})
        if api == "credit-rating-sdd-reg30":
            return js([])
        return 404, b"", {}
    if host == "nsearchives.nseindia.com":
        name = path.rsplit("/", 1)[-1]
        if name == "EQUITY_L.csv" or name == "SME_EQUITY_L.csv":
            tag = '"' + name + '-v1"'
            if headers.get("If-None-Match") == tag:
                return 304, b"", {"ETag": tag}
            return 200, (EQUITY_L if name == "EQUITY_L.csv" else SME_L).encode(), {"Content-Type": "text/csv", "ETag": tag}
        if name == f"PR{TD:%d%m%y}.zip":
            return 200, _zip(f"mcap{TD:%d%m%Y}.csv", MCAP), {"Content-Type": "application/zip"}
        if name == "bulk.csv":
            return 200, ("Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks\n"
                         f"{TD:%d-%b-%Y},AAA,Aaa Ltd,Fund One,BUY,100000,500.5,-\n").encode(), {"Content-Type": "text/csv"}
        if name == "suspension.csv":
            return 200, b"Symbol,Company Name,Date of Suspension\nZZZ,Zzz Ltd,01-Jan-2020\n", {"Content-Type": "text/csv"}
        for prefix, make in (("sec_bhavdata_full_", _bhav), ("ind_close_all_", _idx)):
            if name.startswith(prefix):
                d = datetime.strptime(name[len(prefix):len(prefix) + 8], "%d%m%Y").date()
                return (200, make(d).encode(), {"Content-Type": "text/csv"}) if d.weekday() < 5 else (404, b"", {})
        if name.startswith("BhavCopy_NSE_FO_"):
            d = datetime.strptime(name.split("_")[6], "%Y%m%d").date()
            return (200, _fo(d), {"Content-Type": "application/zip"}) if d.weekday() < 5 else (404, b"", {})
        return 404, b"", {}
    if host == "www.fpi.nsdl.co.in":
        if path.endswith("Latest.aspx"):
            return 200, (f"<td>Daily Trends in FPI Investments on {YDAY:%d-%b-%Y}</td><td>Equity</td><td>Stock Exchange</td>"
                         "<td>Sub-total</td><td>1,000.00</td><td>2,000.00</td><td>(1,000.00)</td>").encode(), {"Content-Type": "text/html"}
        return 200, f"<p>Calendar Year - {TODAY.year}</p><td>January</td><td>100.00</td><td>February</td><td>(200.00)</td>".encode(), \
            {"Content-Type": "text/html"}
    if host == "ibbi.gov.in":
        return 200, f"<table>{IBBI_ROW}</table>".encode(), {"Content-Type": "text/html"}
    return 404, b"", {}


CALLS: dict[str, int] = {}  # requests per endpoint in the current run (printed with -s)


def _label(url: str) -> str:
    u = urlsplit(url)
    host, name = u.hostname or "", u.path.rsplit("/", 1)[-1]
    if host == "www.nseindia.com":
        return f"nse api/{u.path[5:]}" if u.path.startswith("/api/") else "nse warm-up page"
    if host == "nsearchives.nseindia.com":
        return "archives " + re.sub(r"_?\d{6,8}|PR\d{6}", lambda m: "PR<date>" if m[0].startswith("PR") else "_<date>", name)
    return f"{host} {name}".strip()


def _send(self, request, *a, **k):
    status, body, headers = _answer(request.method, request.url, request.headers)
    CALLS[_label(request.url)] = CALLS.get(_label(request.url), 0) + 1
    r = requests.Response()
    r.status_code, r._content, r.url, r.request = status, body, request.url, request
    r._content_consumed = True
    r.headers = CaseInsensitiveDict(headers)
    r.encoding = requests.utils.get_encoding_from_headers(r.headers)
    msg = email.message.Message()
    if headers.get("Set-Cookie"):
        msg["Set-Cookie"] = headers["Set-Cookie"]
    r.raw = SimpleNamespace(_original_response=SimpleNamespace(msg=msg), close=lambda: None)
    return r


class FakeBSE:
    """The `bse` library's calls the daily run makes, answered from recorded rows and counted as BSE requests."""

    def __init__(self, download_folder=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def _count(self, what):
        NL.record(f"https://api.bseindia.com/BseIndiaAPI/api/{what}", status=200)
        CALLS[f"bse {what}"] = CALLS.get(f"bse {what}", 0) + 1

    def resultCalendar(self, from_date=None, to_date=None):
        self._count("Corpforthresults")
        return [{"short_name": "BBB ", "meeting_date": f"{TODAY + timedelta(days=3):%d %b %Y}", "scrip_Code": 500001}]

    def actions(self, scripcode=None, **_):
        self._count("DefaultData")
        return [{"scrip_code": "500001", "Purpose": "Dividend - Rs 1", "Ex_date": f"{TODAY + timedelta(days=7):%d %b %Y}"}]

    def announcements(self, page_no=1, from_date=None, to_date=None, scripcode=None, **_):
        self._count("AnnSubCategoryGetData")
        return {"Table": [], "Table1": [{"ROWCNT": 0}]}


# ------------------------------------------------------------------ stores as they stand after earlier days' runs
def _months(n: int) -> list[tuple[int, int]]:
    out, y, m = [], TODAY.year, TODAY.month
    for _ in range(n):
        out.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out


def _closed(y: int, m: int) -> str:
    end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    return str(end + timedelta(days=4))


def _seed(folder: Path) -> None:
    from narrativ import comms
    sc = folder / "data" / "source_cache"
    sc.mkdir(parents=True)
    (sc / "bulk_deals.json").write_text(json.dumps({str(TODAY - timedelta(days=5)): [
        {"date": str(TODAY - timedelta(days=5)), "client": "Old Fund", "side": "SELL", "qty": 10.0, "price": 1.0,
         "source": "NSE bulk deals", "symbol": "BBB"}]}))
    cur = (TODAY.year, TODAY.month)

    def months(n):
        return {f"{y}-{m:02d}": (str(YDAY) if (y, m) == cur else _closed(y, m)) for y, m in _months(n)}
    (sc / "announcements.json.gz").write_bytes(gzip.compress(json.dumps(
        {"v": 3, "months": months(25), "rows": {}, "last": str(YDAY)}).encode()))
    (sc / "comms.json.gz").write_bytes(gzip.compress(json.dumps(
        {"v": comms.KIND_V, "months": months(40), "rows": {}, "last": str(YDAY)}).encode()))
    (sc / "ratings_sdd.json.gz").write_bytes(gzip.compress(json.dumps(
        {"rows": {"k": {"symbol": "AAA", "creditRating": "AA"}}, "loaded_to": "2025-08-01"}).encode()))
    (sc / "bse_announcements.json.gz").write_bytes(gzip.compress(json.dumps(
        {"rows": {}, "loaded": {"BBB.BO": str(YDAY)}, "last": str(YDAY), "v": 2}).encode()))
    (sc / "ibbi.json.gz").write_bytes(gzip.compress(json.dumps(
        {"rows": {"2026-11-27|CIRP|Debtor Ltd": {"type": "CIRP", "date": "2026-11-27", "debtor": "Debtor Ltd", "applicant": "Bank Ltd",
                                                 "ip": "IP One", "pdf": None}},
         "next_page": 9, "done": True, "pdf_page": None}).encode()))
    (folder / "data" / "nsdl_fpi.json").write_text(json.dumps(
        {"monthly": {"2025-01": 1.0}, "daily": {}, "years_loaded": list(range(2002, TODAY.year))}))
    pcr = {str(TODAY - timedelta(days=60 + i)): 1.0 for i in range(45)}
    (folder / "data" / "mood_history.json").write_text(json.dumps({"pcr": pcr}))


# ------------------------------------------------------------------ one daily run's fetches (the parts the rule touches)
def _run() -> dict:
    from narrativ import announcements as ANN, bhav, bseann, comms, corpfil, exchange, filings, holidays, ibbi, mood, nsdl, \
        nsedaily, ratings, shp, universe, verify
    filings._warm_jar.clear()  # a new run is a new process
    verify.DEAD.clear()
    NL.reset()
    CALLS.clear()
    out: dict = {}
    out["universe"] = universe.build(TODAY)
    out["bulk"] = exchange.bulk_deals()
    ns = filings.NSESession()
    out["surveillance"] = nsedaily.surveillance(ns)
    probes = []
    for d in [TODAY - timedelta(days=i) for i in range(10, -1, -1)]:  # prices.download_cached's window
        n = bhav.nse(ns, d)
        probes.append([str(d), (n or {}).get("_date"), bhav.index(ns, d) if n else None])
    out["bhav"] = probes
    hist = json.loads(Path("data/mood_history.json").read_text())
    mood._nse_inputs(TODAY, hist)
    Path("data/mood_history.json").write_text(json.dumps(hist))
    out["mood"] = hist
    out["holidays"] = holidays.update(TODAY)
    out["nsdl"] = nsdl.refresh(TODAY)
    out["filers"] = {k: v.isoformat() for k, v in filings.recent_filers(filings.NSESession(), TODAY).items()}
    out["calendar"] = exchange.results_calendar(TODAY)
    out["shp"] = shp.refresh(["AAA.NS"], TODAY)
    out["announcements"] = ANN.refresh(TODAY)
    out["comms"] = comms.refresh(TODAY)
    out["corpfil"] = corpfil.refresh(["AAA.NS"], TODAY, bse_codes={"BBB.BO": "500001"}, insider_filers=set())
    out["ratings"] = ratings.refresh(TODAY)
    out["bseann"] = bseann.refresh({"BBB.BO": "500001"}, TODAY)
    out["ibbi"] = ibbi.refresh()
    out["verify"] = verify._fetch_text("https://www.example.org/dead-link.pdf")
    out = json.loads(json.dumps(out, default=str))
    out["_requests"] = {s: r.get("requests", 0) for s, r in NL.snapshot()["sources"].items() if r.get("requests")}
    out["_endpoints"] = dict(CALLS)
    return out


@pytest.fixture
def net(monkeypatch, tmp_path):
    import bse

    from narrativ import config, universe
    monkeypatch.setattr(HTTPAdapter, "send", _send)
    try:
        from curl_cffi.requests import Session as CurlSession
        monkeypatch.setattr(CurlSession, "request", CurlSession.request)
    except ImportError:
        pass
    NL.install()
    monkeypatch.setattr(bse, "BSE", FakeBSE)
    monkeypatch.setattr(universe, "bse_list", lambda: {})
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "MIN_MCAP", 200 * config.CRORE)
    monkeypatch.setattr(SD, "now_utc", lambda: NOON)

    def runs(folder: str, fresh: bool, n: int) -> list[dict]:
        d = tmp_path / folder
        d.mkdir()
        _seed(d)
        monkeypatch.chdir(d)
        monkeypatch.setattr(SD, "DIR", d / "data" / "source_cache" / "fresh")
        monkeypatch.setenv("NARRATIV_FRESH", "1" if fresh else "0")
        return [_run() for _ in range(n)]
    return runs


def _data(o: dict) -> dict:
    return {k: v for k, v in o.items() if not k.startswith("_")}


def test_first_run_same_with_helper_on_and_off(net):
    off = net("off", False, 1)[0]
    on = net("on", True, 1)[0]
    assert _data(on) == _data(off)
    # the first run of the day fetches every file and list, as before; only the NSE warm-ups are shared within the run
    # (one per host per run: 2 page GETs instead of 2 per session)
    assert {s: n for s, n in on["_requests"].items() if s != "nse_api"} == {s: n for s, n in off["_requests"].items() if s != "nse_api"}
    sessions = (off["_requests"]["nse_api"] - on["_requests"]["nse_api"]) // 2 + 1
    assert off["_requests"]["nse_api"] - on["_requests"]["nse_api"] == 2 * (sessions - 1) and sessions >= 10
    assert on["universe"][1]["asof"] == str(TD) and on["surveillance"]["AAA"]["asm"] == 2  # recorded inputs were read


def test_second_run_same_day_reuses_with_the_same_outputs(net):
    before = net("before", False, 2)
    after = net("after", True, 2)
    assert _data(after[1]) == _data(after[0]) == _data(before[1]) == _data(before[0])
    b, a = before[1]["_requests"], after[1]["_requests"]
    rows = sorted(set(b) | set(a))
    print("\nsecond run the same day, requests per source (mocked network)")
    print(f"{'source':<14}{'before':>8}{'after':>8}")
    for s in rows:
        print(f"{s:<14}{b.get(s, 0):>8}{a.get(s, 0):>8}")
    print(f"{'total':<14}{sum(b.values()):>8}{sum(a.values()):>8}")
    eb, ea = before[1]["_endpoints"], after[1]["_endpoints"]
    print(f"\n{'endpoint':<56}{'before':>8}{'after':>8}")
    for e in sorted(set(eb) | set(ea)):
        print(f"{e:<56}{eb.get(e, 0):>8}{ea.get(e, 0):>8}")
    assert a.get("nse_api", 0) == 2  # one warm-up (2 page GETs); every list read in the last hour reused
    assert a.get("nse_archives", 0) == TODAY_PROBE and a.get("bse", 0) == 0 and a.get("ibbi", 0) == 0 and a.get("other", 0) == 0
    assert a.get("company_site", 0) == 0  # the dead document link is not asked again within the window
    assert sum(a.values()) < sum(b.values())


def test_rerun_after_the_window_asks_again(net, monkeypatch):
    """Past the window: list calls and undated lists are read again (the equity masters by a conditional GET, a 304);
    the latest trading date's market-cap and bulk files are still reused (dated, once a day)."""
    first = net("later", True, 1)[0]
    monkeypatch.setattr(SD, "now_utc", lambda: NOON + timedelta(minutes=SD.DAILY_MINUTES + 1))
    later = _run()
    assert _data(later) == _data(first)
    r = later["_requests"]
    print("\nrerun past the window, requests per source:", r)
    assert r["nse_archives"] == 3 + TODAY_PROBE  # EQUITY_L and SME_EQUITY_L: conditional GETs answered 304; the suspension list
    assert r["other"] == 2 and r["company_site"] == 1 and r["bse"] == 3 and r["ibbi"] == 1  # NSDL, the dead link, BSE lists, IBBI
