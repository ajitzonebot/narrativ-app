"""Research feed fixes of 1 Dec 2026 (issue log b7923a00e1 + 02d42bb51c + d3be3d37b8, 308ffcb4d4, 53b6a09065, ee1e776429).

1. Price-break packs held nothing to read (BAYERCROP.NS: documents [], filings [], events []): the item carried filings only
   for run.py's exchange records and never events, and the pack read only calls and presentations. The pack now holds the
   latest results filing and the announcements since the fall began; the feed skips a price break whose pack still holds
   nothing (a "still unknown" price_break must list the documents read: pricebreak.verify).
2. Price breaks answered after the daily build (NBIFIN.NS price_break of 30 Nov) and DSSL.NS's dated-trigger hunt (its
   no_dated_driver of 30 Nov) were served again on 1 Dec.
3. GALAPREC.NS, whose full review passed on 28 Nov and which only a data correction holds, was queued for a full review.
4. IIFL.NS (researched, audited) was served as a first study: the feed read an unreadable theses.json as empty."""
import json
from datetime import date, datetime

import pytest

from narrativ import next as NX
from narrativ import packs as P
from narrativ import pricebreak as PBK
from narrativ import queuewatch as QW
from narrativ import requeue as RQ

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=NX.IST)
TODAY = "2026-12-01"
QDATE = "2026-11-30"
PB_REASON = ("price broken with no visible cause: Unexplained: down 32% since its 52-week high close (15 Apr 2026), 17 points "
             "more than its industry. Find why it fell since 15 Apr 2026 (filings, results, call, credible news) and record "
             "price_break (RESEARCH.md 'Why the price is down')")
EMPTY_PACK = {"symbol": "BAYERCROP.NS", "documents": [], "filings": [], "events": [], "docs_checked": True, "readable_docs": 0,
              "fallback_docs": 0, "fallback_checked": True}  # docs/data/packs/BAYERCROP.NS.json, built 1 Dec 08:25 IST


def it(s, task, pos, **k):
    return {"symbol": s, "task": task, "pos": pos, **k}


def ladder(items, theses=None, packs=None, task="catalyst"):
    out, sk = NX.ladder({"date": QDATE, "items": items}, {}, theses or {}, {}, (packs or {}).get, task, TODAY, NOW)
    return [x["symbol"] for x in out], sk


# ---------------------------------------------------------------- 1. b7923a00e1: price breaks with nothing to read
def test_price_break_with_an_empty_pack_is_skipped_with_a_counted_reason():
    q = [it("BAYERCROP.NS", "enrich", "price_break_other", first_study=True, reason=PB_REASON),
         it("LIGHT.NS", "enrich", "price_break_other", reason=PB_REASON),
         it("NOPACK.NS", "recheck", "price_break", reason=PB_REASON),
         it("OK.NS", "recheck", "price_break_other", reason=PB_REASON)]
    packs = {"BAYERCROP.NS": EMPTY_PACK, "LIGHT.NS": {"light": True},
             "OK.NS": {**EMPTY_PACK, "events": [{"date": "2026-11-05", "url": "https://nsearchives.nseindia.in/x.pdf"}]}}
    got, sk = ladder(q, {"NOPACK.NS": {}, "OK.NS": {}}, packs)
    assert got == ["OK.NS"]
    assert sk == {NX.PB_EMPTY: 1, NX.PB_WAIT: 2}
    assert RQ.pb_readable({"filings": [{"url": "https://x/f.pdf"}]}) and not RQ.pb_readable(EMPTY_PACK)


def test_queue_status_counts_the_skipped_price_break(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "docs" / "data"
    (d / "packs").mkdir(parents=True)
    (d / "queue.json").write_text(json.dumps({"date": QDATE, "items": [it("BAYERCROP.NS", "enrich", "price_break_other", reason=PB_REASON)]}))
    (d / "theses.json").write_text(json.dumps({}))
    (d / "packs" / "BAYERCROP.NS.json").write_text(json.dumps(EMPTY_PACK))
    st = QW.build(NOW)
    assert st["queued"] == {"review": 0, "catalyst": 0} and st["skipped"] == {NX.PB_EMPTY: 1}


def test_pb_since_from_the_field_or_the_reason():
    assert RQ.pb_since({"reason": PB_REASON}) == "2026-04-15"
    assert RQ.pb_since({"price_break_since": "2026-08-28", "reason": PB_REASON}) == "2026-08-28"
    assert RQ.pb_since({"reason": "price broken"}) is None
    assert RQ.pb_since({"reason": "new transcript filed", "price_break": PB_REASON}) == "2026-04-15"   # an ask carried by another item
    assert PBK.since_field({"window": ["2026-04-15", QDATE]}) == {"price_break_since": "2026-04-15"}
    assert RQ.PB_RESEARCH_DAYS == PBK.RESEARCH_DAYS


ANN = {"rows": {"NBIFIN.NS": [
    ["2026-11-05", "Outcome of Board Meeting", "Financial results for the half year ended September 30, 2026",
     "https://nsearchives.nseindia.in/corporate/NBIFIN_res.pdf", "event", P.RESULTS_RULE],
    ["2026-09-02", "Clarification", "Clarification sought on price movement", "https://nsearchives.nseindia.in/corporate/NBIFIN_clar.pdf",
     "download", "Litigation / regulatory order"],
    ["2025-10-01", "General Updates", "Before the fall", "https://nsearchives.nseindia.in/corporate/NBIFIN_old.pdf", "event", "x"]]}}
RESULTS_TEXT = "The company reported a net loss for the half year due to lower dividend income from investments. " * 20


def _build(monkeypatch, tmp_path, queue, theses, mem=None, ex=None):
    monkeypatch.setattr(P, "OUT", tmp_path / "packs")
    monkeypatch.setattr(P, "TXT", tmp_path / "txt")
    monkeypatch.setattr("narrativ.filings.NSESession", lambda: object())
    monkeypatch.setattr(P, "_docs_for", lambda *a, **k: [])
    monkeypatch.setattr(P, "_text", lambda u, ns: (RESULTS_TEXT, 4) if u.endswith("_res.pdf") else (None, None))
    P.build(queue, date(2026, 11, 30), ANN, ex or {}, {}, {}, {}, {}, theses, mem or {}, lambda M, k: None)
    return {f.stem: json.loads(f.read_text()) for f in (tmp_path / "packs").glob("*.json")}


def test_price_break_pack_holds_results_and_announcements_since_the_fall(monkeypatch, tmp_path):
    q = [it("NBIFIN.NS", "recheck", "price_break_other", price_break="Unexplained: down 30%.", price_break_since="2025-11-20",
            reason=PB_REASON.replace("15 Apr 2026", "20 Nov 2025")),
         it("MEMO.BO", "recheck", "price_break_other", reason=PB_REASON),
         it("HUNT.NS", "enrich", "no_driver")]
    mem = {"MEMO.BO": {"events": [{"date": "2026-06-01", "type": "Other", "sev": "info", "text": "BSE filing", "url": "https://www.bseindia.com/m.pdf"},
                                  {"date": "2026-01-01", "sev": "info", "text": "before the fall", "url": "https://www.bseindia.com/o.pdf"}]}}
    ex = {"NBIFIN.NS": {"filings": [{"date": "2026-11-06", "text": "Investor presentation", "url": "https://nsearchives.nseindia.in/p.pdf"}]}}
    pk = _build(monkeypatch, tmp_path, q, {"NBIFIN.NS": {}, "MEMO.BO": {}, "HUNT.NS": {}}, mem, ex)
    n = pk["NBIFIN.NS"]
    assert [d["kind"] for d in n["documents"]] == ["results"] and n["documents"][0]["has_text"]
    assert [e["url"].rsplit("/", 1)[1] for e in n["events"]] == ["NBIFIN_res.pdf", "NBIFIN_clar.pdf"]   # not before 20 Nov 2025
    assert n["filings"] == ex["NBIFIN.NS"]["filings"]
    assert [e["url"] for e in pk["MEMO.BO"]["events"]] == ["https://www.bseindia.com/m.pdf"]          # memory record, since 15 Apr
    assert pk["HUNT.NS"]["documents"] == [] and pk["HUNT.NS"]["events"] == []                         # other items unchanged
    assert RQ.pb_readable(n) and RQ.pb_readable(pk["MEMO.BO"])


def test_price_break_fingerprint_moves_with_a_new_announcement():
    q = it("NBIFIN.NS", "recheck", "price_break_other", reason=PB_REASON.replace("15 Apr 2026", "20 Nov 2025"))
    args = ({}, date(2026, 11, 30), {}, {}, {}, {}, {})

    def fp(ann):
        return P.fingerprint(q, ann, *args)
    more = {"rows": {"NBIFIN.NS": [["2026-11-29", "Press Release", "Plant shut", "https://n/new.pdf", "download", "x"]] + ANN["rows"]["NBIFIN.NS"]}}
    assert fp(ANN) != fp(more) and fp(ANN) == fp(ANN)


# ---------------------------------------------------------------- 2. 308ffcb4d4: answered the day before
NBIFIN_TH = {"updated": QDATE, "price_break": {"date": QDATE, "cause": "still unknown", "why": "The chairman died on 3 August 2026, "
                                                "but no source ties the fall to it.", "read": ["https://nsearchives.nseindia.in/x.pdf"]}}


def test_price_break_answered_yesterday_waits_for_a_new_filing_or_30_days():
    q = [it("NBIFIN.NS", "recheck", "price_break_other", reason=PB_REASON)]
    packs = {"NBIFIN.NS": {"events": [{"url": "https://nsearchives.nseindia.in/x.pdf"}]}}
    got, sk = ladder(q, {"NBIFIN.NS": NBIFIN_TH}, packs)
    assert got == [] and sk == {NX.PB_DONE: 1}
    new = [it("NBIFIN.NS", "recheck", "price_break_other", reason=PB_REASON,
              filings=[{"date": TODAY, "text": "Financial results", "url": "https://nsearchives.nseindia.in/new_results.pdf"}])]
    assert ladder(new, {"NBIFIN.NS": NBIFIN_TH}, packs)[0] == ["NBIFIN.NS"]                    # a new filing since
    old = {"NBIFIN.NS": {**NBIFIN_TH, "price_break": {**NBIFIN_TH["price_break"], "date": "2026-10-30"}}}
    assert ladder(q, old, packs)[0] == ["NBIFIN.NS"]                                             # 32 days old
    fresh_fall = [it("NBIFIN.NS", "recheck", "price_break_other", price_break_since=TODAY, reason=PB_REASON)]
    assert ladder(fresh_fall, {"NBIFIN.NS": NBIFIN_TH}, packs)[0] == ["NBIFIN.NS"]              # research of an earlier fall


def test_dated_trigger_hunt_waits_while_its_no_dated_driver_search_holds():
    th = {"DSSL.NS": {"updated": QDATE, "no_dated_driver": {"date": QDATE, "read": ["https://nsearchives.nseindia.in/t.pdf"]}}}
    q = [it("DSSL.NS", "enrich", "trigger", reason="scores say Buy but no dated trigger (RULES.md R4)")]
    got, sk = ladder(q, th, {"DSSL.NS": {"docs_checked": True, "readable_docs": 1}})
    assert got == [] and sk == {NX.NO_DRIVER: 1}
    q[0]["filings"] = [{"date": TODAY, "text": "Transcript of the earnings call", "url": "https://nsearchives.nseindia.in/new_t.pdf"}]
    assert ladder(q, th, {"DSSL.NS": {"docs_checked": True, "readable_docs": 1}})[0] == ["DSSL.NS"]


# ---------------------------------------------------------------- 3. 53b6a09065: a passed review held by a data correction
GALAPREC_DEC = {"d": "Hold", "candidate": "Buy", "verified": "pass", "missing": [],
                "why": ["Rules say Buy, but a number is under correction: pat_owners 2026-09-30, pat_owners 2026-06-30"]}


def test_candidate_whose_review_passed_is_not_served_for_review():
    q = [it("GALAPREC.NS", "review", "candidate", reason="rules say Buy: full review"),
         it("PEND.NS", "review", "candidate", reason="rules say Buy: full review"),
         it("ASK.NS", "review", "requested", requested=True)]
    packs = {"GALAPREC.NS": {"decision": GALAPREC_DEC}, "PEND.NS": {"decision": {**GALAPREC_DEC, "verified": "pending"}},
             "ASK.NS": {"decision": GALAPREC_DEC}}
    got, sk = ladder(q, {}, packs, task="review")
    assert got == ["ASK.NS", "PEND.NS"] and sk == {NX.PASSED: 1}   # the owner's own request is still served


# ---------------------------------------------------------------- 4. ee1e776429: a researched stock is never a first study
IIFL_ITEM = it("IIFL.NS", "enrich", "gaps", reason="scan gaps: 1 without a due date among kill switches")


def test_empty_research_file_makes_a_researched_stock_look_never_studied():
    """The failure mode: with theses read as {} the scan-gap item of IIFL.NS (audit 17 Nov) is served as a first study."""
    assert NX.as_served(IIFL_ITEM, {})["pos"] == "first_study"
    assert NX.as_served(IIFL_ITEM, {"IIFL.NS": {"audit": {"date": "2026-11-17"}}})["group"] == "gaps"


@pytest.fixture
def feed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "docs" / "data"
    (d / "claims").mkdir(parents=True)
    (d / "packs").mkdir()
    (d / "queue.json").write_text(json.dumps({"date": "2026-11-30", "items": [IIFL_ITEM]}))
    (d / "packs" / "IIFL.NS.json").write_text(json.dumps({"docs_checked": True, "readable_docs": 3}))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 30, 22, 1, tzinfo=NX.IST).astimezone(tz)
    monkeypatch.setattr(NX, "datetime", Clock)
    return d


CONFLICT = '{\n<<<<<<< HEAD\n "IIFL.NS": {"updated": "2026-11-30"}\n=======\n "IIFL.NS": {"updated": "2026-11-17"}\n>>>>>>> research\n}'


def test_feed_serves_nothing_from_an_unreadable_theses_file(feed):
    (feed / "theses.json").write_text(CONFLICT)   # a `git pull --rebase` stopped on a conflict in theses.json
    r = NX.main(["--task", "catalyst", "--run", "2026-11-30T21:32+05:30"])
    assert "theses.json cannot be read" in r["error"] and "item" not in r
    assert list((feed / "claims").iterdir()) == []                  # nothing claimed
    (feed / "theses.json").write_text(json.dumps({"IIFL.NS": {"updated": "2026-11-17", "audit": {"date": "2026-11-17"}}}))
    r = NX.main(["--task", "catalyst", "--run", "2026-11-30T21:32+05:30"])
    assert r["item"]["symbol"] == "IIFL.NS" and r["item"]["group"] == "gaps" and r["item"]["pos"] == "gaps"


def test_feed_serves_nothing_from_an_unreadable_claims_file(feed):
    (feed / "theses.json").write_text(json.dumps({"IIFL.NS": {"updated": "2026-11-17"}}))
    (feed / "claims" / "catalyst-2026-11-30T21-32-05-30.json").write_text("<<<<<<< HEAD\n{}")
    r = NX.main(["--task", "catalyst", "--peek", "3"])
    assert "cannot be read" in r["error"] and r["waiting"] == 0
    assert NX.load_claims(NOW) == {"items": {}}                     # the app's lists stay lenient



def test_usage_run_stops_before_claiming_when_the_budget_is_spent(feed, monkeypatch):  # owner, 1 Dec 2026: usage-driven runs
    (feed / "theses.json").write_text(json.dumps({"IIFL.NS": {"updated": "2026-11-17", "audit": {"date": "2026-11-17"}}}))
    asked = []

    def stop(task, run, kind, symbol):
        asked.append((task, run, kind, symbol))
        return {"go": False, "reason": "this run's weekly share is spent"}
    monkeypatch.setattr(NX, "usage_go", stop)
    r = NX.main(["--task", "catalyst", "--run", "2026-11-30T21:32+05:30", "--usage-run", "2026-11-30T21:32+05:30"])
    assert r["stop"] is True and r["reason"] == "this run's weekly share is spent" and "item" not in r
    assert asked == [("catalyst", "2026-11-30T21:32+05:30", "gaps", "IIFL.NS")]
    assert list((feed / "claims").iterdir()) == []                  # nothing claimed
    monkeypatch.setattr(NX, "usage_go", lambda *a: {"go": True, "reason": "within budget"})
    r = NX.main(["--task", "catalyst", "--run", "2026-11-30T21:32+05:30", "--usage-run", "2026-11-30T21:32+05:30"])
    assert r["item"]["symbol"] == "IIFL.NS"


def test_a_failing_usage_check_never_stops_a_run(monkeypatch):
    import narrativ.usage as U

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(U, "check", boom)
    assert NX.usage_go("review", "r", "gaps", "A")["go"] is True
