"""Outbound request counting (narrativ/netlog.py; owner, 30 Nov 2026): classification, outcomes, thread safety, stages,
alarms, history, other jobs' files, and that counting never breaks a fetch."""
import json
import socket
import threading
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest
import requests
from requests.adapters import HTTPAdapter

from narrativ import health as H
from narrativ import netlog as NL

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _fresh():
    NL.reset()
    yield
    NL.reset()


def _resp(status: int, url: str = "https://www.nseindia.com/api/x") -> requests.Response:
    r = requests.Response()
    r.status_code, r.url, r._content = status, url, b"{}"
    return r


def _hooked(monkeypatch, fake_send):
    """install() over a fake transport; monkeypatch puts the real requests / curl_cffi methods back afterwards."""
    monkeypatch.setattr(HTTPAdapter, "send", fake_send)
    try:
        from curl_cffi.requests import Session as CurlSession
        monkeypatch.setattr(CurlSession, "request", CurlSession.request)
    except ImportError:
        pass
    NL.install()


def test_sources_by_host():
    c = NL.classify
    assert c("https://www.nseindia.com/api/corporate-announcements") == "nse_api"
    assert c("https://www.nseindia.in/api/x") == "nse_api"
    assert c("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv") == "nse_archives"
    assert c("https://api.bseindia.com/BseIndiaAPI/api/x") == "bse" and c("https://www.bseindia.com/download/x.csv") == "bse"
    assert c("https://query1.finance.yahoo.com/v8/finance/chart/X") == "yahoo" and c("https://fc.yahoo.com") == "yahoo"
    assert c("https://ibbi.gov.in/public-announcement?page=1") == "ibbi"
    assert c("https://ipowatch.in/ipo-grey-market-premium-latest-ipo-gmp/") == "ipo_sites"
    assert c("https://www.rbi.org.in/pressreleases_rss.xml") == "news" and c("https://www.livemint.com/rss/markets") == "news"
    assert c("https://www.fpi.nsdl.co.in/web/Reports/Latest.aspx") == "other"
    assert c("https://raw.githubusercontent.com/BennyThadikaran/eod2_data/main/daily/tcs.csv") == "other"
    assert c("https://www.ongcindia.com/investor/transcript.pdf") == "company_site"
    for skip in ("https://api.github.com/repos/x", "https://raw.githubusercontent.com/me/repo/main/f.json",
                 "https://generativelanguage.googleapis.com/v1beta/models", "https://api.cloudflare.com/client/v4", "", None):
        assert c(skip) is None  # not data sources: not counted


def test_outcomes():
    o = NL.outcome
    assert [o(s) for s in (200, 204, 301, 304)] == ["ok"] * 4
    assert o(401) == o(403) == "403" and o(429) == "429" and o(500) == o(503) == "5xx"
    assert o(404) == o(418) == "other_4xx"
    assert o(exc=requests.ReadTimeout("read timed out")) == "timeout"
    assert o(exc=requests.ConnectTimeout("x")) == "timeout"
    assert o(exc=requests.ConnectionError("Max retries exceeded: Read timed out.")) == "timeout"
    assert o(exc=requests.ConnectionError("connection reset by peer")) == "network"
    assert o(exc=TimeoutError()) == "timeout"
    assert o(exc=urllib.error.URLError(socket.timeout("timed out"))) == "timeout"
    assert o(exc=urllib.error.HTTPError("https://x", 429, "Too Many", {}, None)) == "429"  # type: ignore[arg-type]
    assert o(exc=ValueError("bad")) == "network"


def test_counter_is_thread_safe():
    def work():
        for _ in range(500):
            NL.record("https://nsearchives.nseindia.com/a.csv", status=200)
            NL.record("https://www.nseindia.com/api/x", status=403)
    th = [threading.Thread(target=work) for _ in range(8)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    src = NL.snapshot()["sources"]
    assert src["nse_archives"] == {"requests": 4000, "ok": 4000}
    assert src["nse_api"] == {"requests": 4000, "403": 4000}


def test_retry_wait_and_cache_counts():
    NL.retry("https://www.nseindia.com/api/x", 10)
    NL.retry("https://www.nseindia.com/api/x", 20, again=False)  # the last wait: no try follows
    NL.cache("yahoo", reused=1800, fetched=60)
    NL.cache("https://nsearchives.nseindia.com/products/content/x.csv", reused=1)
    NL.cache("https://api.github.com/x", fetched=5)  # not a data source: ignored
    x = {s: NL.summary(r) for s, r in NL.snapshot()["sources"].items()}
    assert x["nse_api"]["retries"] == 1 and x["nse_api"]["wait_s"] == 30.0
    assert (x["yahoo"]["reused"], x["yahoo"]["fetched"]) == (1800, 60) and x["nse_archives"]["reused"] == 1
    assert set(x) == {"nse_api", "yahoo", "nse_archives"}


def test_stage_attribution_follows_health_marks(monkeypatch):
    monkeypatch.setattr(H, "stages", [])
    NL.record("https://www.nseindia.com/api/x", status=200)
    H.mark("universe")
    NL.record("https://query1.finance.yahoo.com/v8/x", status=429)
    NL.record("https://query1.finance.yahoo.com/v8/x", status=200)
    H.mark("prices")
    H.mark("charts")  # nothing fetched: no entry
    H.mark("prices")  # a name used twice adds up
    st = NL.snapshot()["stages"]
    assert st["universe"] == {"nse_api": {"requests": 1, "ok": 1}}
    assert st["prices"] == {"yahoo": {"requests": 2, "429": 1, "ok": 1}}
    assert st["charts"] == {}
    assert [s[0] for s in H.stages] == ["universe", "prices", "charts", "prices"]


def test_hooks_count_requests_and_keep_results(monkeypatch):
    calls = []

    def fake_send(self, request, **kw):
        calls.append(request.url)
        if "timeout" in request.url:
            raise requests.ReadTimeout("read timed out")
        return _resp(403 if "blocked" in request.url else 200, request.url)
    _hooked(monkeypatch, fake_send)
    NL.install()  # twice: wrapped once
    s = requests.Session()
    assert s.get("https://www.nseindia.com/api/ok").status_code == 200
    assert s.get("https://www.nseindia.com/api/blocked").status_code == 403
    with pytest.raises(requests.ReadTimeout):
        s.get("https://nsearchives.nseindia.com/timeout.csv")
    s.get("https://api.github.com/repos/x")  # skipped host
    assert len(calls) == 4
    src = NL.snapshot()["sources"]
    assert src["nse_api"] == {"requests": 2, "ok": 1, "403": 1}
    assert src["nse_archives"] == {"requests": 1, "timeout": 1}


def test_curl_hook_counts_yahoo(monkeypatch):
    curl = pytest.importorskip("curl_cffi.requests")

    def fake_request(self, method, url, *a, **k):
        if "fail" in url:
            raise curl.exceptions.Timeout("Operation timed out")
        return type("R", (), {"status_code": 429})()
    monkeypatch.setattr(curl.Session, "request", fake_request)
    monkeypatch.setattr(HTTPAdapter, "send", HTTPAdapter.send)
    NL.install()
    s = curl.Session()
    assert s.get("https://query2.finance.yahoo.com/v10/x").status_code == 429
    with pytest.raises(curl.exceptions.Timeout):
        s.get("https://query2.finance.yahoo.com/fail")
    assert NL.snapshot()["sources"]["yahoo"] == {"requests": 2, "429": 1, "timeout": 1}


def test_counting_errors_never_break_a_fetch(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("counter broken")
    monkeypatch.setattr(NL, "_add", broken)
    monkeypatch.setattr(NL, "classify", broken)

    def fake_send(self, request, **kw):
        if "down" in request.url:
            raise requests.ConnectionError("refused")
        return _resp(200, request.url)
    _hooked(monkeypatch, fake_send)
    s = requests.Session()
    assert s.get("https://www.nseindia.com/api/x").status_code == 200
    with pytest.raises(requests.ConnectionError):  # the fetch's own error, not the counter's
        s.get("https://www.nseindia.com/down")
    NL.record("https://x", status=200)
    NL.retry("nse_api", 5)
    NL.cache("bse", reused=1)
    NL.stage_end("x")


def test_nse_session_retry_is_counted_and_unchanged(monkeypatch):
    from narrativ import filings as F
    slept = []
    monkeypatch.setattr(F.time, "sleep", slept.append)
    answers = iter([_resp(429), _resp(200)])

    class S:
        def get(self, url, params=None, timeout=None):
            r = next(answers)
            NL.record(url, status=r.status_code)  # what the adapter hook does for a real session
            return r
    ns = F.NSESession.__new__(F.NSESession)
    ns.s, ns.calls = S(), 0
    assert ns._get("https://www.nseindia.com/api/x", None, True, 3) == {}
    assert slept == [10] and ns.calls == 2
    x = NL.summary(NL.snapshot()["sources"]["nse_api"])
    assert (x["requests"], x["429"], x["ok"], x["retries"], x["wait_s"], x["refusal_pct"]) == (2, 1, 1, 1, 10.0, 50.0)
    monkeypatch.setattr(NL, "_add", lambda *a, **k: 1 / 0)  # a broken counter: same answer, same waits
    answers = iter([_resp(503), _resp(200)])
    assert ns._get("https://www.nseindia.com/api/x", None, True, 3) == {} and slept == [10, 2]


def _rows(n, ok=0, r403=0, r429=0, **kw):
    return {"requests": n, "ok": ok, "403": r403, "429": r429, **kw}


def test_alarm_thresholds():
    a = NL.alarms
    assert a({"nse_api": _rows(49, ok=39, r403=10)}, "daily run") == []  # under 50 requests
    hit = a({"nse_api": _rows(50, ok=47, r403=2, r429=1)}, "daily run")  # 6%
    assert [(x["source"], x["rule"]) for x in hit] == [("nse_api", "refusals")] and "6.0% of 50" in hit[0]["line"]
    assert a({"bse": _rows(100, ok=95, r403=5)}, "daily run") == []  # exactly 5%: not over
    zero = a({"ibbi": _rows(3, timeout=3)}, "daily run")
    assert [(x["source"], x["rule"]) for x in zero] == [("ibbi", "no success")]
    assert a({"ibbi": _rows(2, timeout=2)}, "daily run") == []  # under MIN_ZERO
    both = a({"yahoo": _rows(60, r429=60)}, "ipo job")
    assert {x["rule"] for x in both} == {"refusals", "no success"} and all("ipo job" in x["line"] for x in both)


def test_median_rule():
    hist = [{"date": f"2026-11-{d}", "sources": {"nse_api": {"requests": 900, "refusal_pct": 2.0}}} for d in (27, 26, 25)]
    day = {"nse_api": _rows(100, ok=96, r403=4)}
    assert [x["rule"] for x in NL.median_alarms(day, hist)] == ["above median"]
    assert NL.median_alarms({"nse_api": _rows(100, ok=97, r403=3)}, hist) == []  # 3% < 2 x 2%
    assert NL.median_alarms(day, hist[:2]) == []  # too few days
    assert NL.median_alarms({"nse_api": _rows(40, ok=36, r403=4)}, hist) == []  # under 50 requests
    zero = [{"date": h["date"], "sources": {"nse_api": {"requests": 900, "refusal_pct": 0.0}}} for h in hist]
    assert NL.median_alarms(day, zero) == []  # a zero median: the 5% rule covers it


def test_jobs_file_and_section_history(tmp_path):
    f = tmp_path / "ipo.jsonl"
    old = (NOW - timedelta(days=9)).isoformat(timespec="seconds")
    f.write_text(json.dumps({"job": "ipo", "at": old, "sources": {"ipo_sites": {"requests": 1, "ok": 1}}}) + "\n")
    assert NL.save_job("ipo", f, now=NOW) is False  # nothing counted: no line, no commit
    for _ in range(60):
        NL.record("https://www.nseindia.com/api/ipo", status=403)
    NL.record("https://ipowatch.in/gmp", status=200)
    assert NL.save_job("ipo", f, now=NOW - timedelta(hours=2)) is True
    lines = [json.loads(x) for x in f.read_text().splitlines()]
    assert len(lines) == 1 and lines[0]["job"] == "ipo"  # the 9-day-old line was dropped
    assert lines[0]["sources"]["nse_api"] == {"requests": 60, "403": 60}
    assert NL.snapshot()["sources"] == {}  # saved, then counting starts again
    NL.record("https://www.nseindia.com/api/x", status=200)  # the daily run's own request
    prev = {"network": {"history": [{"date": "2026-11-30", "sources": {}}]
                        + [{"date": f"2026-11-{d:02d}", "sources": {}} for d in range(29, 20, -1)]}}
    net = NL.section(prev, "2026-11-30", now=NOW, files=[f])
    assert net["run"]["nse_api"]["requests"] == 1
    assert net["last_24h"]["nse_api"]["requests"] == 61 and net["last_24h"]["ipo_sites"]["ok"] == 1
    assert [j["job"] for j in net["jobs"]] == ["ipo"]
    assert any(a["rule"] == "refusals" and "ipo job" in a["line"] for a in net["alarms"])
    assert [h["date"] for h in net["history"]] == ["2026-11-30", "2026-11-29", "2026-11-28", "2026-11-27", "2026-11-26",
                                                   "2026-11-25", "2026-11-24"]  # today first, a rerun replaces it, 7 days
    assert net["history"][0]["sources"]["nse_api"] == {"requests": 61, "ok": 1, "403": 60, "429": 0, "refusal_pct": 98.4}
    assert NL.recent_jobs(NOW + timedelta(hours=23), files=[f]) == []  # older than 24 hours


def test_health_write_adds_network_section_and_problem(tmp_path, monkeypatch):
    out = tmp_path / "health.json"
    out.write_text(json.dumps({"network": {"history": [{"date": "2026-11-29", "sources": {}}]}}))
    monkeypatch.setattr(H, "OUT", out)
    monkeypatch.setattr(H, "stages", [])
    monkeypatch.setattr(H, "problems", [])
    monkeypatch.setattr(H, "sources", {})
    monkeypatch.setattr(NL, "DIR", tmp_path / "netlog")
    monkeypatch.setattr(NL, "NEWS_FILE", tmp_path / "news.jsonl")
    for _ in range(50):
        NL.record("https://query1.finance.yahoo.com/v8/x", status=429)
    H.write("2026-11-30", {})
    d = json.loads(out.read_text())
    assert d["network"]["run"]["yahoo"]["429"] == 50 and d["network"]["stages"]["finish"]["yahoo"]["requests"] == 50
    assert [h["date"] for h in d["network"]["history"]] == ["2026-11-30", "2026-11-29"]
    assert any(p.startswith("[network] yahoo: 100.0% of 50 requests refused") for p in d["problems"])
    assert "50 requests, 100% refused" in d["sources"]["outbound requests, last 24 hours"]["yahoo"]
    its = NL.issues(H.network)
    assert [i["title"] for i in its] == ["network: yahoo requests refused or failing"] and "no successful request" in its[0]["detail"]


def test_health_write_survives_a_broken_section(tmp_path, monkeypatch):
    out = tmp_path / "health.json"
    monkeypatch.setattr(H, "OUT", out)
    monkeypatch.setattr(H, "stages", [])
    monkeypatch.setattr(H, "problems", [])
    monkeypatch.setattr(NL, "section", lambda *a, **k: 1 / 0)
    H.write("2026-11-30", {})
    d = json.loads(out.read_text())
    assert "network" not in d and d["date"] == "2026-11-30"
