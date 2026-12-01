"""Red events and review flags without a filing link (issue log 5b56412333 / GitHub #293, e55e10201b / GitHub #292)."""
from datetime import date

from narrativ import announcements, events

CHOLA = ("Members of the Exchange are hereby informed that the trading in Non-Convertible Debentures of Cholamandalam "
         "Investment and Finance Company Limited shall be suspended w.e.f. November 20, 2026")


def test_dash_url_is_no_link_and_red_is_unsourced():  # 5b56412333
    ev = events.from_announcements([
        {"date": "2026-11-17", "text": CHOLA, "category": "Suspension of Trading", "url": "-"},
        {"date": "2026-11-16", "text": "Spurt in volume", "category": "Spurt in Volume", "url": "-"},
        {"date": "2026-11-10", "text": "SEBI order and penalty", "category": "Action(s) taken",
         "url": "https://nsearchives.nseindia.com/corporate/X.pdf"}])
    assert len(ev) == 3  # "-" no longer de-duplicates every unlinked notice into one
    red = ev[0]
    assert red["sev"] == "red" and red["url"] is None and red["unsourced"] is True and not events.sourced(red)
    assert "unsourced" not in ev[1]  # info: no mark
    assert events.sourced(ev[2]) and "unsourced" not in ev[2]
    # a stored "-" event and the same event from the source share one key (no duplicate in memory)
    assert events._key({"date": "2026-11-17", "text": CHOLA, "url": "-"}) == events._key(red)


def test_refresh_keeps_every_unlinked_notice(tmp_path, monkeypatch):  # 5b56412333
    monkeypatch.setattr(announcements, "STORE", tmp_path / "ann.json.gz")
    monkeypatch.setattr(announcements, "NSESession", lambda: None)
    monkeypatch.setattr(announcements, "_roid_rows", lambda st, ns, today: 0)
    rows = [{"an_dt": "17-Nov-2026 18:00:00", "symbol": "CHOLAFIN", "desc": "Suspension of Trading", "attchmntText": CHOLA, "attchmntFile": "-"},
            {"an_dt": "17-Nov-2026 19:00:00", "symbol": "FOO", "desc": "Suspension of Trading",
             "attchmntText": "Trading in Non-Convertible Debentures of Foo Limited shall be suspended", "attchmntFile": "-"}]

    def fetch(ns, idx, a, b, depth=0):
        return ([x for x in rows if a.isoformat() <= announcements._pdate(x["an_dt"]) <= b.isoformat()] if idx == "equities" else []), 1
    monkeypatch.setattr(announcements, "_fetch_range", fetch)
    monkeypatch.setattr(announcements.time, "sleep", lambda s: None)
    st = announcements.refresh(date(2026, 11, 28))
    assert st["rows"]["CHOLAFIN.NS"][0][3] is None and st["rows"]["FOO.NS"][0][3] is None  # both kept, no "-" link
    ev = announcements.recent_events(st, "CHOLAFIN.NS")
    assert ev[0]["sev"] == "red" and ev[0]["unsourced"] is True


def test_hit_with_dash_url_has_no_link():  # 5b56412333
    st = {"months": {str(i): 1 for i in range(announcements.MONTHS)},
          "rows": {"FOO.NS": [["2026-11-01", "Updates", "Default in payment of interest on NCDs", "-", "x", None]]}}
    a2 = announcements.checks(st, "FOO.NS", date(2026, 11, 28))["A2"]
    assert a2[0] == 1 and a2[3] is None


# BSE AnnGetData row for INDIAHOMES.BO (scrip 513361), 2 Oct 2026, as served on 29 Nov 2026: XBRL only, no attachment
XBRL_ROW = {"NEWSID": "9e8ed957-e9e9-4562-833c-3ac1e6ffc007", "SCRIP_CD": 513361, "ATTACHMENTNAME": "", "PDFFLAG": 1,
            "NEWSSUB": "Quarterly Disclosures By Listed Entities Of Defaults On Payment Of Interest/ Repayment Of Principal Amount On "
                       "Loans From Banks / Financial Institutions And Unlisted Debt Securities",
            "HEADLINE": "Quarterly Disclosures by listed entities of defaults on payment of interest/ repayment of principal amount on "
                        "loans from banks / financial institutions and unlisted debt securities",
            "NEWS_DT": "2026-10-02T12:49:25.677", "CATEGORYNAME": "Others", "SUBCATNAME": "Quarterly Disclosures by listed entities of defaults"}
XBRL_URL = "https://www.bseindia.com/Msource/90D/CorpXbrlGen.aspx?Bsenewid=9e8ed957-e9e9-4562-833c-3ac1e6ffc007&Scripcode=513361"


def test_bse_xbrl_filing_gets_its_link():  # e55e10201b
    from narrativ import bseann
    assert bseann.url_of(XBRL_ROW) == XBRL_URL
    assert bseann.url_of(dict(XBRL_ROW, ATTACHMENTNAME="a.pdf")) == bseann.ATT + "a.pdf"
    assert bseann.url_of({"ATTACHMENTNAME": ""}) is None
    r = bseann._row(XBRL_ROW)
    a2 = announcements.checks({}, "INDIAHOMES.BO", date(2026, 11, 28), {"loaded": {"INDIAHOMES.BO": 1}, "rows": {"INDIAHOMES.BO": [r]}})["A2"]
    assert a2[0] == 1 and a2[3] == XBRL_URL


def test_bse_store_reloads_unlinked_stocks_once(tmp_path, monkeypatch):  # e55e10201b
    import gzip
    import json
    import sys
    import types

    from narrativ import bseann
    monkeypatch.setattr(bseann, "STORE", tmp_path / "bse.json.gz")
    old = [["2026-10-02", "Others", "Quarterly Disclosures By Listed Entities Of Defaults On Payment Of Interest", None, "x", None]]
    bseann.STORE.write_bytes(gzip.compress(json.dumps({"rows": {"INDIAHOMES.BO": old}, "loaded": {"INDIAHOMES.BO": "2026-01-01"},
                                                       "last": "2026-11-28"}).encode()))

    class FakeBSE:
        def __init__(self, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def announcements(self, page_no=1, from_date=None, to_date=None, scripcode=None):
            rows = [XBRL_ROW] if scripcode and from_date.date() <= date(2026, 10, 2) <= to_date.date() else []
            return {"Table": rows, "Table1": [{"ROWCNT": len(rows)}]}
    monkeypatch.setitem(sys.modules, "bse", types.SimpleNamespace(BSE=FakeBSE))
    st = bseann.refresh({"INDIAHOMES.BO": "513361"}, date(2026, 11, 29))
    assert st["v"] == 2 and st["redo"] == [] and st["rows"]["INDIAHOMES.BO"][0][3] == XBRL_URL


def test_exchange_news_query_is_a_watch_not_a_fraud_red():  # YESBANK 16 Nov 2026: a news-verification query quoting "fraud"
    from narrativ.events import classify
    q = ("The Exchange has sought clarification from YES Bank Limited with respect to news item captioned "
         "\"YES Bank denies fraud allegations\"")
    assert classify(q) == ("Exchange query on a news report", "watch")
    assert classify("The Exchange has sought clarification with reference to significant movement in price")[1] == "info"
    assert classify("Forensic audit initiated by the lenders")[1] == "red"


def test_old_queue_recheck_on_an_unlinked_red_is_not_served():  # 5b56412333: CHOLAFIN served from a queue built before #301
    from datetime import datetime

    from narrativ import next as NX
    now, today = datetime(2026, 11, 29, 16, 0, tzinfo=NX.IST), "2026-11-29"
    dash = {"date": "2026-11-17", "type": "Regulatory action", "sev": "red", "url": "-", "category": "Suspension of Trading",
            "text": "trading in Non-Convertible Debentures of Cholamandalam ... shall be suspended (ISIN No. INE121A07RO8)"}
    linked = {**dash, "url": "https://nsearchives.nseindia.com/corporate/X_order.pdf"}
    reason = "bad news filed since the last research: check kill switches and the thesis"
    items = [{"symbol": "CHOLAFIN.NS", "task": "recheck", "reason": reason, "events": [dash]},  # no pos: an old queue
             {"symbol": "B.NS", "task": "recheck", "pos": "bad_news", "reason": reason, "events": [dash, linked]},
             {"symbol": "C.NS", "task": "recheck", "pos": "bad_news", "reason": reason, "events": [{**dash, "url": None}]}]
    got, sk = NX.ladder({"date": "2026-11-27", "items": items}, {}, {"CHOLAFIN.NS": {}, "B.NS": {}, "C.NS": {}}, {}, {}.get,
                        "catalyst", today, now)
    assert [x["symbol"] for x in got] == ["B.NS"]
    assert sk["bad news without a filing link (nothing to quote)"] == 2
