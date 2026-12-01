"""Cover letters followed for past calls, a browser fallback, and looks at 7, 14 and 30 days for price falls with nothing to
read (owner, 1 Dec 2026: "yeah cover letters should be read"; "price break item if nothing to read, we should give it a
breathing time or recheck"; issue log 652369c101, 3a9c2d969b, 0102ceaf27, e0edc13baa, cb2dbd83a6, d3c0d16b00, b7923a00e1)."""
import json
from datetime import date, datetime

from narrativ import browser as BR
from narrativ import histdocs as HD
from narrativ import next as NX
from narrativ import pblooks as PL
from narrativ import pricebreak as PBK
from narrativ import promisehist as PH

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=NX.IST)
TODAY = "2026-12-15"
QDATE = "2026-12-14"
EMPTY_PACK = {"documents": [], "filings": [], "events": [], "docs_checked": True, "readable_docs": 0}
LETTER = "https://nsearchives.nseindia.in/corporate/AJANTPHARM_01112026_Transcript.pdf"
LETTER2 = "https://nsearchives.nseindia.in/corporate/AJANTPHARM_01082026_Transcript.pdf"


def it(s, task, pos, **k):
    return {"symbol": s, "task": task, "pos": pos, **k}


def ladder(items, theses=None, packs=None):
    out, sk = NX.ladder({"date": QDATE, "items": items}, {}, theses or {}, {}, (packs or {}).get, "catalyst", TODAY, NOW)
    return out, sk


# ---------------------------------------------------------------- 3. looks at 7, 14 and 30 days
def test_look_schedule_carries_and_counts_research():
    first = date(2026, 12, 1)
    lk = PL.carry(None, "2026-08-21", first)
    assert lk == {"since": "2026-08-21", "first": "2026-12-01"}
    assert PL.carry(lk, "2026-08-21", date(2026, 12, 20)) == lk                       # same fall: kept
    assert PL.carry(lk, "2026-11-02", date(2026, 12, 20))["first"] == "2026-12-20"    # new 52-week high: a new fall
    st = PL.state(lk, None, date(2026, 12, 5))
    assert st["next"] == "2026-12-08" and not st["due"] and not st["done"]
    assert PL.state(lk, None, date(2026, 12, 8))["due"]
    r1 = {"date": "2026-12-08", "cause": "still unknown"}
    st = PL.state(lk, r1, date(2026, 12, 10))
    assert st["done_looks"] == ["2026-12-08"] and st["next"] == "2026-12-15" and not st["due"]
    r3 = {"date": "2026-12-31", "cause": "still unknown"}
    assert PL.state(lk, r3, date(2026, 12, 31))["done"]
    assert not PL.state(lk, {"date": "2026-12-31", "cause": "market"}, date(2026, 12, 31))["done"]  # explained: not held
    assert PL.state(lk, {"date": "2026-08-01", "cause": "still unknown"}, date(2026, 12, 8))["due"]  # research of an older fall


def test_daily_build_marks_due_looks_and_no_reason_found():
    out = {}
    res = {"cls": "researched: still unknown", "window": ["2026-08-21", "2026-12-14"], "head": "down 20% since its 52-week high close (21 Aug 2026)",
           "line": "Research (8 Dec 2026), still unknown: nothing filed. Down 20% since its 52-week high close (21 Aug 2026)."}
    prev = {"since": "2026-08-21", "first": "2026-12-01"}
    PL.track("X.NS", res, prev, {"date": "2026-12-08", "cause": "still unknown"}, date(2026, 12, 15), out)
    assert out["X.NS"] == prev and res["look_due"] and res["cls"] == "researched: still unknown"
    assert [s for s, _ in PBK.to_research({"X.NS": res}, {}, {})] == ["X.NS"]  # queued although researched a week ago
    res2 = {**res}
    res2.pop("look_due")
    PL.track("X.NS", res2, prev, {"date": "2026-12-31", "cause": "still unknown"}, date(2027, 1, 2), out)
    assert res2["cls"] == PBK.NO_REASON_CLS
    assert res2["line"].startswith("No reason found: down 20% since its 52-week high close (21 Aug 2026).")
    assert "8 Dec 2026, 15 Dec 2026 and 31 Dec 2026" in res2["line"]
    explained = {"cls": "market-driven", "window": ["2026-08-21", "2026-12-14"]}
    PL.track("Y.NS", explained, None, None, date(2026, 12, 15), out)
    assert "Y.NS" not in out


def test_feed_serves_an_empty_pack_fall_only_when_a_look_is_due():
    looks = {"since": "2026-08-21", "first": "2026-12-01"}
    q = [it("WAIT.NS", "recheck", "price_break", pb_looks={"since": "2026-08-21", "first": "2026-12-10"}),
         it("DUE.NS", "recheck", "price_break", pb_looks=looks),
         it("OLD.NS", "recheck", "price_break")]
    th = {"WAIT.NS": {}, "DUE.NS": {"price_break": {"date": "2026-12-08", "cause": "still unknown"}}, "OLD.NS": {}}
    packs = {s: EMPTY_PACK for s in ("WAIT.NS", "DUE.NS", "OLD.NS")}
    # before the free lane first ran (no docs/data/pb_free.json): as before
    out, sk = ladder(q, th, packs)
    assert [x["symbol"] for x in out] == ["DUE.NS"] and sk == {NX.PB_LOOK_WAIT: 1, NX.PB_EMPTY: 1}
    # with the lane on, the look due on 15 Dec is the free models' turn first (narrativ/pblane.py, owner 1 Dec 2026)
    keep = NX.pb_free
    NX.pb_free = lambda: {}
    try:
        out, sk = ladder(q, th, packs)
        assert out == [] and sk == {NX.PB_FREE_WAIT: 1, NX.PB_LOOK_WAIT: 1, NX.PB_EMPTY: 1}
        # not answered by the free models within pblane.WAIT_DAYS: Claude looks, as before
        later = datetime(2026, 12, 17, 9, 0, tzinfo=NX.IST)
        out, sk = NX.ladder({"date": QDATE, "items": q}, {}, th, {}, packs.get, "catalyst", "2026-12-17", later)
    finally:
        NX.pb_free = keep
    assert [x["symbol"] for x in out] == ["DUE.NS"]
    assert out[0]["pb_look"] == {"n": 2, "of": 3, "due": "2026-12-15", "first": "2026-12-01"} and "Look 2 of 3" in out[0]["reason"]
    assert sk == {NX.PB_FREE_WAIT: 1, NX.PB_EMPTY: 1}


def test_feed_holds_a_fall_with_no_reason_found_until_a_document_is_filed():
    looks = {"since": "2026-08-21", "first": "2026-11-01"}
    th = {"H.NS": {"price_break": {"date": "2026-12-02", "cause": "still unknown"}}}
    readable = {"documents": [], "filings": [{"url": "https://x/f.pdf"}], "events": []}
    out, sk = ladder([it("H.NS", "recheck", "price_break", pb_looks=looks)], th, {"H.NS": readable})
    assert out == [] and sk == {NX.PB_NO_REASON: 1}
    filed = [{"date": "2026-12-10", "url": "https://nsearchives.nseindia.in/corporate/H_results.pdf", "text": "Financial Results",
              "category": "Financial Results"}]
    out, sk = ladder([it("H.NS", "recheck", "price_break", pb_looks=looks, filings=filed)], th, {"H.NS": readable})
    assert [x["symbol"] for x in out] == ["H.NS"]


# ---------------------------------------------------------------- 1. past calls: cover letters followed
class FakePacks:
    """narrativ.packs, as histdocs.resolve uses it."""
    BLOCKED_STATUS = (401, 403, 406, 429)

    def __init__(self, texts, links=None, site=None, status=None, no_pdf=()):
        self.texts, self.links, self.site = texts, links or {}, site or {}
        self.WEB_STATUS, self.SCRIPT_PAGES, self.NO_PDF_PAGES = dict(status or {}), set(), set(no_pdf)

    def _text(self, u, ns):
        return self.texts.get(u), None

    @staticmethod
    def thin_text(t):
        return not t or len(t) < 100

    def doc_text(self, u, ns, kind):
        for v in self.links.get(u, []):
            if self.texts.get(v) and not self.thin_text(self.texts[v]):
                return self.texts[v], None, v
        return self.texts.get(u), None, u

    def letter_links(self, u, ns, txt):
        return self.links.get(u, [])

    def website_docs(self, pages, cap=2):
        return [w for p in pages for w in self.site.get(p, [])]


FULL = "Moderator: Good morning. " + "x" * 200


def test_resolve_follows_letters_and_names_why_not():
    pdf = "https://www.ajantapharma.com/files/Q2FY27_Transcript.pdf"
    P = FakePacks({LETTER: "Transcript available at link", pdf: FULL}, {LETTER: [pdf]})
    assert HD.resolve(LETTER, "2026-11-01", None, P) == {"url": pdf}
    assert HD.resolve(LETTER2, "2026-08-01", None, FakePacks({LETTER2: FULL})) == {"url": LETTER2}  # a real transcript
    assert HD.resolve(LETTER, "2026-11-01", None, FakePacks({LETTER: "letter"})) == {"why": HD.WHY_NO_LINK}
    page = "https://www.ranegroup.com/investors/rane-madras-limited-2/"
    P = FakePacks({LETTER: "letter"}, {LETTER: [page]}, status={page: "unreachable"})
    assert HD.resolve(LETTER, "2026-11-01", None, P) == {"why": HD.WHY_BLOCKED}
    ir = "https://www.lichousing.com/investors/concall-transcript"
    P = FakePacks({LETTER: "letter"}, {LETTER: [ir]}, status={ir: 200}, no_pdf=[ir])
    assert HD.resolve(LETTER, "2026-11-06", None, P) == {"why": HD.WHY_SCRIPTS}  # no browser here


def test_resolve_takes_the_call_s_own_transcript_from_the_page():
    page = "https://www.ajantapharma.com/investors/quarterly_results"
    new, old = "https://cdn.example.com/Q2-FY27-Earnings-Call-Transcript.pdf", "https://cdn.example.com/Q1-FY27-Earnings-Call-Transcript.pdf"
    site = {page: [{"url": new, "title": "Transcript", "kind": "transcript"}, {"url": old, "title": "Transcript", "kind": "transcript"}]}
    P = FakePacks({LETTER: "letter", new: FULL, old: FULL}, {LETTER: [page]}, site=site, status={page: 200})
    assert HD.resolve(LETTER2, "2026-08-01", None, FakePacks({LETTER2: "letter", new: FULL, old: FULL}, {LETTER2: [page]}, site=site)) == {"url": old}
    assert HD.resolve(LETTER, "2026-11-01", None, P) == {"url": new}
    assert HD.call_tokens("2026-02-05") >= {"q3fy26", "feb2026"} and "q4fy26" in HD.call_tokens("2026-05-20")


def test_run_records_outcomes_and_the_feed_swaps_links(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pdf = "https://www.ajantapharma.com/files/Q2FY27_Transcript.pdf"
    P = FakePacks({LETTER: "Transcript available at link", pdf: FULL, LETTER2: "letter"}, {LETTER: [pdf]})
    item = it("AJANTPHARM.NS", "promise_history", "history", history_docs=[{"date": "2026-11-01", "url": LETTER},
                                                                             {"date": "2026-08-01", "url": LETTER2}])
    rep = HD.run([item], lambda: None, date(2026, 12, 14), P=P)
    assert rep == {"checked": 2, "readable": 1, "letters_followed": 1, "unreadable": 1, "not_reached": 0}
    store = json.loads((tmp_path / "docs/data/history_docs.json").read_text())
    assert store["checked"][LETTER2]["why"] == HD.WHY_NO_LINK
    again = HD.run([item], lambda: None, date(2026, 12, 15), P=P)  # nothing new to check: failures wait RETRY_DAYS
    assert again["checked"] == 0
    monkeypatch.setattr(NX, "OUT", tmp_path / "docs" / "data")
    out, sk = ladder([item], {"AJANTPHARM.NS": {"updated": "2026-11-20"}})
    served = out[0]
    assert served["history_docs"] == [{"date": "2026-11-01", "url": pdf, "filing": LETTER, "source_note": HD.NOTE}]
    assert served["unreadable_calls"] == [{"date": "2026-08-01", "url": LETTER2, "why": HD.WHY_NO_LINK}]
    only_bad = it("AJANTPHARM.NS", "promise_history", "history", history_docs=[{"date": "2026-08-01", "url": LETTER2}])
    out, sk = ladder([only_bad], {"AJANTPHARM.NS": {"updated": "2026-11-20"}})
    assert out == [] and sk == {NX.HIST_UNREADABLE: 1}


def test_queue_walks_past_unreadable_calls():
    rows = [["2026-11-01", "transcript", "Transcript", LETTER], ["2026-08-01", "transcript", "Transcript", LETTER2],
            ["2026-05-10", "transcript", "Transcript", "https://nsearchives.nseindia.in/corporate/A_May.pdf"]]
    th = {"promise_history": {"calls": [{"date": "2026-11-20", "url": "https://x/nov.pdf"}]}}
    h = PH.item("A.NS", "A", th, rows, date(2026, 12, 14), {LETTER, LETTER2})
    assert [d["date"] for d in h["history_docs"]] == ["2026-05-10"]
    assert PH.item("A.NS", "A", th, rows[:2], date(2026, 12, 14), {LETTER, LETTER2}) is None  # nothing readable left


# ---------------------------------------------------------------- 2. browser fallback is off outside the packs job
def test_browser_is_off_without_the_switch(monkeypatch):
    monkeypatch.delenv("NARRATIV_BROWSER", raising=False)
    assert not BR.enabled()
    assert BR.links("https://www.lichousing.com/investors/concall-transcript") is None
    assert BR.pdf("https://investor.ihcltata.com/files/x.pdf") is None


def test_browser_tries_a_url_once_a_day(tmp_path, monkeypatch):
    monkeypatch.setattr(BR, "CACHE", tmp_path / "browser.json")
    monkeypatch.setattr(BR, "_PW", {})
    monkeypatch.setattr(BR, "enabled", lambda: True)
    calls = []

    class Page:
        def goto(self, url, **k):
            calls.append(url)
            raise TimeoutError("slow")

        def close(self):
            pass

    class Ctx:
        def new_page(self):
            return Page()
    monkeypatch.setattr(BR, "_context", lambda: Ctx())
    u = "https://www.kalpataruprojects.com/investors/financials"
    assert BR.links(u, "2026-12-01") is None and BR.links(u, "2026-12-01") is None
    assert calls == [u]
    assert BR.tried_today(u, "links", "2026-12-01")["why"].startswith("TimeoutError")
    BR.links(u, "2026-12-02")
    assert calls == [u, u]


def test_promise_history_without_a_listed_call_is_held(monkeypatch, tmp_path):
    """1 Dec 2026: two runs ended on promise_history items with no past call listed (the runs cannot search the exchange
    archives themselves); such an item waits, and the next one with listed calls is served."""
    monkeypatch.setattr(NX, "OUT", tmp_path / "docs" / "data")
    bare = it("AEROENTER.NS", "promise_history", "history", history_docs=[])
    listed = it("APOLLOHOSP.NS", "promise_history", "history",
                history_docs=[{"date": "2026-11-11", "url": "https://nsearchives.nseindia.in/corporate/APOLLOHOSP_11112026095054_transcript_let.pdf"}])
    out, sk = ladder([bare, listed], {"AEROENTER.NS": {"updated": "2026-11-20"}, "APOLLOHOSP.NS": {"updated": "2026-11-20"}})
    assert [x["symbol"] for x in out] == ["APOLLOHOSP.NS"]
    assert sk[NX.HIST_NO_DOCS] == 1
