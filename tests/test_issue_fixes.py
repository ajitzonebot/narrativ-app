"""Fixes for the shared issue log rows of 28 Nov 2026 (docs/data/issues/fixer-2026-11-28-reports.jsonl)."""
import json
from datetime import date

import requests

from narrativ import announcements, ibbi, issues, verify
from narrativ.verify import scaled_in, value_check

HUDCO_Q = "By 2030, we had given an initial guidance two years back that we will be achieving around INR3 lakh crores loan book."


def test_lakh_crore_quote_matches_crore_value():  # 9e29b9c983
    assert value_check(300000, "cr", HUDCO_Q) is None
    assert value_check(3, "lakh crore", HUDCO_Q) is None
    assert value_check(30000, "cr", HUDCO_Q) == "value 30000 not in quote"
    assert scaled_in(300000, "crore", HUDCO_Q) == "3 lakh crore"


def test_no_conversion_across_counting_systems():
    assert value_check(12, "cr", "we won orders of $120 million") == "value 12 not in quote"
    assert value_check(1200, "million", "a 1.2 billion plan") is None
    assert value_check(12, "cr", "a 1,200 lakh order") is None


def test_other_nse_host_on_failure(monkeypatch):  # ba6f426bfb
    seen = []

    class R:
        status_code = 200

    def get(url, **_):
        seen.append(url)
        if "nseindia.in/" in url:
            raise requests.ConnectionError("HTTP/2 INTERNAL_ERROR")
        return R()

    monkeypatch.setattr(verify.requests, "get", get)
    assert verify._get("https://nsearchives.nseindia.in/corporate/X.pdf").status_code == 200
    assert seen == ["https://nsearchives.nseindia.in/corporate/X.pdf", "https://nsearchives.nseindia.com/corporate/X.pdf"]


def test_flag_takes_newest_hit_with_a_link():  # 2626cc8427
    subj = "Quarterly Disclosures By Listed Entities Of Defaults On Payment Of Interest/ Repayment Of Principal Amount On Loans"
    rows = [["2026-10-02", "Company Update", subj, None, "x", None],
            ["2026-07-02", "Company Update", subj, "https://www.bseindia.com/xml-data/corpfiling/AttachLive/a.pdf", "x", None]]
    st = {"rows": {"FOO.BO": rows}}
    r = announcements.checks({}, "FOO.BO", date(2026, 11, 28), {"loaded": {"FOO.BO": 1}, "rows": st["rows"]})
    a2 = r["A2"]
    assert a2[0] == 1 and a2[3].endswith("/a.pdf") and a2[1].startswith("2026-07-02") and "(+1 more)" in a2[1]


def test_rupee_found_value_closes_when_app_reads_it(tmp_path, monkeypatch):  # 28e675b3dc
    out = tmp_path / "data_issues.json"
    out.write_text(json.dumps({"issues": {"i1": {"symbol": "B.NS", "field": "de.lease_liabilities_cr", "found_value": 1128500000,
                                                  "unit": "₹", "status": "corrected"}}}))
    monkeypatch.setattr(issues, "OUT", out)
    mx = {"B.NS": {"de": {"in": {"lease_liabilities_cr": 112.85}}}}
    r = issues.update({}, mx, lambda m, f: None, date(2026, 11, 29))
    assert r["issues"]["i1"]["status"] == "fixed"


def test_ibbi_pdf_link_unquoted_and_private_debtor(monkeypatch):  # 2776d3d5f0
    html = ("<table><tr><td>Public Announcement of Corporate Insolvency Resolution Process</td><td>21-06-2026</td><td>02-07-2026</td>"
            "<td>VIKRAM SOLAR LIMITED</td><td>Tripti Agarwal</td><td>Tripti Agarwal</td>"
            "<td><a href=https://ibbi.gov.in//uploads/announcement/187c.pdf download>x</a></td></tr></table>")

    class R:
        text = html
        status_code = 200

        def raise_for_status(self):
            pass

    monkeypatch.setattr(requests, "get", lambda *a, **k: R())
    rows = ibbi.page(1)
    assert rows[0]["pdf"] == "https://ibbi.gov.in//uploads/announcement/187c.pdf"
    st = {"rows": {"a": {**rows[0]}, "b": {**rows[0], "debtor": "Vikram Solar Private Limited", "date": "2026-07-01"}}}
    m = ibbi.match(st, {"VIKRAMSOLR.NS": "Vikram Solar Limited"}, date(2026, 11, 28))
    assert [x["url"] for x in m["VIKRAMSOLR.NS"]["as_debtor"]] == ["https://ibbi.gov.in//uploads/announcement/187c.pdf"]


def test_ibbi_404_past_the_last_page_ends_quietly(monkeypatch, capsys):  # health "[ibbi] page 755: 404"
    from narrativ.health import PROBLEM

    def get(url, params=None, **_):
        r = requests.Response()
        r.status_code, r.url = (404 if params["page"] > 1 else 500), f"{url}?page={params['page']}"
        return r
    monkeypatch.setattr(requests, "get", get)
    assert ibbi.page(755) == []                     # the backfill loop marks the list done
    assert not PROBLEM.search(capsys.readouterr().out)
    assert ibbi.page(1) is None                     # a real error is still reported
    assert PROBLEM.search(capsys.readouterr().out)


def test_company_website_down_is_tried_once_per_run(monkeypatch, capsys):  # health: ongcindia.com timed out 6 times in one run
    from narrativ import packs
    monkeypatch.setattr(packs, "_DEAD_HOSTS", {})
    seen = []

    def get(url, timeout=None, **_):
        seen.append((url, timeout))
        if "ongcindia" in url:
            raise requests.ReadTimeout("HTTPSConnectionPool(host='ongcindia.com', port=443): Read timed out.")
        raise ValueError("bad page")
    monkeypatch.setattr(requests, "get", get)
    assert packs._pdf_bytes("https://ongcindia.com/web/eng/transcription", None) is None
    assert packs._pdf_bytes("https://www.ongcindia.com", None) is None   # same site: not tried again
    assert packs._page_links("https://ongcindia.com/web/eng/media/presentation") == []
    assert seen == [("https://ongcindia.com/web/eng/transcription", packs.WEB_TIMEOUT)]
    out = capsys.readouterr().out
    assert out.count("timed out") == 1 and "not tried again this run" in out
    assert packs._page_links("https://www.kcp.co.in") == []            # a different error is still printed, every time
    assert packs._page_links("https://www.kcp.co.in") == []
    assert capsys.readouterr().out.count("bad page") == 2 and "kcp.co.in" not in packs._DEAD_HOSTS


def test_bse_dividends_timeout_is_not_a_corp_failure(monkeypatch, capsys):  # issue log 1f5d20fce3
    import re

    import bse
    from narrativ import corpfil
    calls = []

    class FakeBSE:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def actions(self, scripcode=None):
            calls.append(scripcode)
            raise TimeoutError("Request timed out")
    monkeypatch.setattr(bse, "BSE", FakeBSE)
    st = {"ca": {"asof": "2026-11-27", "rows": {"X.BO": [["2026-08-01", "Dividend - Rs 2 Per Share"]]}}, "ca_bse": {"loaded": ["X.BO"]}}
    corpfil._bse_dividends(st, date(2026, 11, 29), {"X.BO": "500001", "Y.BO": "500002", "Z.BO": "500003"})
    assert st["ca"]["rows"]["X.BO"] == [["2026-08-01", "Dividend - Rs 2 Per Share"]] and st["ca_bse"]["loaded"] == ["X.BO"]
    assert calls == [None]                          # BSE not answering: no per-stock calls after the timeout
    out = capsys.readouterr().out
    assert out.count("timed out") == 1
    assert not re.search(r"\[corp\][^\n]*\bfailed\b", out)   # run.py files "daily run: corp failed" from such a line


def test_provisional_run_line_is_closed_out(tmp_path):  # review run of 28 Nov 2026 23:05 IST never wrote its final line
    from datetime import datetime, timezone
    from narrativ import runlog
    old = {"task": "review", "start": "2026-11-28T23:05+05:30", "end": "2026-11-28T23:41+05:30", "queue_date": "2026-11-27",
           "remaining": 223, "done": ["RISHABH.NS:story+scan"], "stopped": "provisional entry, updated at the end of the run"}
    fresh = {**old, "task": "catalyst", "start": "2026-11-29T09:05+05:30", "end": "2026-11-29T09:20+05:30"}
    done = {"task": "review", "start": "2026-11-29T04:06+05:30", "end": "2026-11-29T04:58+05:30", "done": [], "stopped": "limit"}
    f = tmp_path / "runs.jsonl"
    f.write_text(json.dumps(old) + "\n" + json.dumps(done, separators=(",", ":")) + "\n" + json.dumps(fresh) + "\n")
    now = datetime(2026, 11, 29, 4, 30, tzinfo=timezone.utc)  # 10:00 IST: the catalyst run of 09:05 may still be running
    assert runlog.close_provisional(f, now) == 1
    lines = f.read_text().splitlines()
    r = json.loads(lines[0])
    assert r["stopped"] == ("ended without a final log (the provisional entry was never updated; last known end "
                            "2026-11-28T23:41+05:30)")
    assert {k: v for k, v in r.items() if k != "stopped"} == {k: v for k, v in old.items() if k != "stopped"}
    assert lines[1] == json.dumps(done, separators=(",", ":")) and json.loads(lines[2]) == fresh   # others untouched
    assert runlog.close_provisional(f, now) == 0


def test_price_metrics_in_a_synthesis_allow_the_daily_move():  # 0cf62f842f
    dos = {"metrics": {"pe": {"v": 42.5}, "roe_pct": {"v": 18.0}}}
    pt = {"text": "P/E 42.1 with ROE 18", "facts": [{"path": "metrics.pe.v", "value": 42.1}, {"path": "metrics.roe_pct.v", "value": 18}]}
    assert verify._check_point(pt, dos) is None
    far = {**pt, "text": "P/E 30 with ROE 18", "facts": [{"path": "metrics.pe.v", "value": 30}, pt["facts"][1]]}
    assert "not 30" in verify._check_point(far, dos)
    filed = {**pt, "text": "P/E 42.5 with ROE 17", "facts": [pt["facts"][0], {"path": "metrics.roe_pct.v", "value": 17}]}
    assert "not 17" in verify._check_point(filed, dos)  # filed numbers keep the exact match


def test_price_level_item_in_a_synthesis_allows_the_daily_move():  # 2993ae2be4 (SAKAR V1 26.9 -> 27.2)
    v1 = "EV / mid-cycle EBITDA {} vs own 13.1–26.1 (100th percentile, 13 quarters) · history is plain EV/EBITDA"
    dos = {"metrics": {"ev_midcycle_ebitda": {"v": 27.2}, "roce_3y_avg_pct": {"v": 8.7}},
           "levels": {"val": {"items": [{"id": "V1", "v": v1.format("27.2"), "k": "ev_midcycle_ebitda"},
                                        {"id": "X1", "v": "ROCE 8.7 vs 12.0", "k": "roce_3y_avg_pct"}]}}}
    roce = {"path": "metrics.roce_3y_avg_pct.v", "value": 8.7}
    pt = {"text": "The valuation sits at the top of its history.", "facts": [{"path": "levels.val.items.V1.v", "value": v1.format("26.9")}, roce]}
    assert verify._check_point(pt, dos) is None
    far = {**pt, "facts": [{"path": "levels.val.items.V1.v", "value": v1.format("20.0")}, roce]}
    assert "in the dossier" in verify._check_point(far, dos)
    other = {**pt, "facts": [{"path": "levels.val.items.V1.v", "value": v1.format("27.2").replace("13.1", "12.0")}, roce]}
    assert "in the dossier" in verify._check_point(other, dos)  # the own-history range is not the price number
    plain = {**pt, "facts": [{"path": "levels.val.items.X1.v", "value": "ROCE 8.6 vs 12.0"}, roce]}
    assert "in the dossier" in verify._check_point(plain, dos)  # items on filed metrics keep the exact match


def test_split_ratio_and_repair():  # feedback #281: BANSALWIRE 5-for-1 split left as a fall from 323 to 65
    import pandas as pd
    from narrativ.corpfil import split_ratio
    from narrativ.prices import repair_splits
    assert split_ratio("Face Value Split (Sub-Division) - From Rs 5/- Per Share To Re 1/- Per Share") == 5
    assert split_ratio("Bonus 1:1") == 2 and split_ratio("Dividend - Rs 2 Per Share") is None
    idx = pd.DatetimeIndex(["2026-10-14", "2026-10-15", "2026-10-16"])
    df = pd.DataFrame({"Open": [320, 65, 66], "High": [325, 66, 67], "Low": [318, 64, 65], "Close": [323.05, 65.14, 66.0],
                       "Volume": [1000, 5000, 5200]}, index=idx)
    store, applied = {"BANSALWIRE.NS": df}, set()
    assert repair_splits(store, {"BANSALWIRE.NS": [["2026-10-15", 5.0]]}, applied) == [["BANSALWIRE.NS", "2026-10-15", 5.0]]
    s = store["BANSALWIRE.NS"]
    assert abs(s["Close"].iloc[0] - 64.61) < 0.01 and s["Volume"].iloc[0] == 5000 and s["Close"].iloc[1] == 65.14
    # already adjusted (no jump), or applied before: left alone
    assert repair_splits(store, {"BANSALWIRE.NS": [["2026-10-15", 5.0]]}, applied) == []
    assert repair_splits(store, {"BANSALWIRE.NS": [["2026-10-15", 5.0]]}, set()) == []
    # marked applied while the history still holds the jump (the live BANSALWIRE case): the jump decides, so it is repaired
    store2, marked = {"BANSALWIRE.NS": df}, {"BANSALWIRE.NS|2026-10-15|ca"}
    assert repair_splits(store2, {"BANSALWIRE.NS": [["2026-10-15", 5.0]]}, marked) == [["BANSALWIRE.NS", "2026-10-15", 5.0]]
    from narrativ.prices import SPLIT_SKIPS
    assert repair_splits(store2, {"BANSALWIRE.NS": [["2026-10-15", 5.0]], "X.NS": [["2026-10-15", 2.0]]}, marked) == []
    assert SPLIT_SKIPS == {"already adjusted": 1, "no prices": 1}


def test_due_periods_next_month_and_joined_fiscal_years():  # issue log e43ada663b
    from datetime import date
    from narrativ.verify import due_periods, due_support
    assert ("next september.", date(2027, 9, 30)) in due_periods("Shivshankar Lature: Next September. The target", date(2026, 11, 5))
    q = "cumulative operating cash flow of approximately Rs. 800 crores over FY '27 and '28 combined."
    assert due_support("2028-03-31", q, "2026-10-28") and due_support("2027-03-31", q, "2026-10-28")
    assert due_periods("commissioning in Q1 of FY 2029", date(2026, 11, 5))[0][1] == date(2028, 6, 30)  # Indian fiscal quarter
    assert due_periods("this will pick up in the next quarter", date(2026, 10, 16))[0][1] == date(2027, 3, 31)


def test_no_dated_driver_held_is_not_served_again():  # issue log 33dc480e61
    from datetime import datetime
    from narrativ import next as NX
    from narrativ import requeue
    assert requeue.driver_gap_only(["No dated driver with a verified due date"])   # the plain() text in the decision
    assert requeue.driver_gap_only(["R8 no dated driver with a verified due date"])
    assert not requeue.driver_gap_only(["No dated driver with a verified due date", "No story check"])
    assert not requeue.driver_gap_only([])
    intim = {"date": "2026-11-27", "text": "Vadilal Industries Limited has informed the Exchange about Schedule of meet",
             "url": "https://nsearchives.nseindia.in/corporate/VADILALIND_27112026203642_Announcement_Intimation_Call_Signed.pdf"}
    item = {"symbol": "VADILALIND.NS", "task": "review", "pos": "complete", "checks": [],
            "complete": ["No dated driver with a verified due date"], "filings": [intim]}
    th = {"VADILALIND.NS": {"updated": "2026-11-28", "no_dated_driver": {"date": "2026-11-28", "read": [intim["url"]]}}}
    now = datetime(2026, 11, 29, 9, 5, tzinfo=NX.IST)

    def serve(it):
        return NX.ladder({"date": "2026-11-27", "items": [it]}, {}, th, {}, {}.get, "review", "2026-11-29", now)
    got, sk = serve(item)
    assert got == [] and sk["no dated driver filed; waits for a new document"] == 1
    # a genuinely new document (filed after the search) brings it back
    call = {"date": "2026-12-03", "text": "Vadilal Industries Limited has informed the Exchange about Transcript",
            "category": "Analysts/Institutional Investor Meet/Con. Call Updates", "url": "https://x.invalid/VADILALIND_transcript.pdf"}
    assert [x["symbol"] for x in serve({**item, "filings": [intim, call]})[0]] == ["VADILALIND.NS"]
    # a search older than config.RECENT_RESEARCH_DAYS no longer holds it
    th["VADILALIND.NS"]["no_dated_driver"]["date"] = "2026-10-20"
    assert [x["symbol"] for x in serve(item)[0]] == ["VADILALIND.NS"]


# WHEELS-like integrated filing: leases sit inside "other financial liabilities" (no lease tag, generic description) and
# the half-year cash flow files the lease payments
WHEELS_XML = """<xbrli:context id="OneD"><xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="FourD"><xbrli:period><xbrli:startDate>2026-04-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="OneI"><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:context id="I_OtherNoncurrentFinancialLiabilities1"><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context>
<in-capmkt:RevenueFromOperations contextRef="OneD" decimals="-5" unitRef="INR">17109500000</in-capmkt:RevenueFromOperations>
<in-capmkt:CashFlowsFromUsedInOperatingActivities contextRef="FourD" decimals="-5" unitRef="INR">-1793300000</in-capmkt:CashFlowsFromUsedInOperatingActivities>
<in-capmkt:PaymentsOfLeaseLiabilitiesClassifiedAsFinancingActivities contextRef="FourD" decimals="-5" unitRef="INR">107600000</in-capmkt:PaymentsOfLeaseLiabilitiesClassifiedAsFinancingActivities>
<in-capmkt:Equity contextRef="OneI" decimals="-5" unitRef="INR">15252300000</in-capmkt:Equity>
<in-capmkt:DescriptionOfOtherNoncurrentFinancialLiabilities contextRef="I_OtherNoncurrentFinancialLiabilities1">Other non-current financial liabilities</in-capmkt:DescriptionOfOtherNoncurrentFinancialLiabilities>
<in-capmkt:OtherNoncurrentFinancialLiabilities contextRef="I_OtherNoncurrentFinancialLiabilities1" decimals="-5" unitRef="INR">508100000</in-capmkt:OtherNoncurrentFinancialLiabilities>"""


def test_reread_keeps_lease_payments_so_missing_leases_are_flagged(tmp_path, monkeypatch):  # 253f2716b5 14c2e02d1e cecdd38ebf
    from narrativ import filings
    rec = {"basis": "Consolidated", "quarters": {"2026-09-30": {"Consolidated": {
        "url": "https://x/WHEELS.xml", "q": {"rev": 17109500000.0}, "ytd": {"cfo": -1793300000.0},
        "bs": {"equity": 15252300000.0, "lease_chk": 2.0}}}}}
    (tmp_path / "WHEELS.NS.json").write_text(json.dumps(rec))
    monkeypatch.setattr(filings, "DIR", tmp_path)

    class NS:
        def get(self, url, as_json=True):
            return WHEELS_XML
    monkeypatch.setattr(filings, "NSESession", NS)
    assert filings.reread_leases(["WHEELS.NS"]) == 1
    p = json.loads((tmp_path / "WHEELS.NS.json").read_text())["quarters"]["2026-09-30"]["Consolidated"]
    assert p["ytd"]["lease_pay"] == 107600000.0 and p["bs"]["lease_chk"] == filings.LEASE_CHK
    assert "lease_ncur" not in p["bs"]  # a generic "other financial liabilities" line is never guessed to be a lease
    # a fresh parse carries both, so metrics' leases_known turns False ("check leases") instead of a silent 0
    full = filings.parse_xbrl(WHEELS_XML)
    assert full["ytd"]["lease_pay"] == 107600000.0 and full["bs"]["lease_chk"] == filings.LEASE_CHK
    assert filings.reread_leases(["WHEELS.NS"]) == 0  # once per balance sheet


def test_lease_total_may_be_the_sum_of_quoted_parts():  # 14c2e02d1e cecdd38ebf
    from narrativ.corrections import to_cr
    from narrativ.verify import sum_parts
    q = "(Rs. in Crores) Non-current liabilities Lease liabilities 50.81 Current liabilities Lease liabilities 24.68"
    assert sum_parts("de.lease_liabilities_cr", 75.49, q) == ("24.68", "50.81")
    assert all(value_check(x, "₹ cr", q) is None for x in sum_parts("de.lease_liabilities_cr", 75.49, q))
    q2 = "(Rs in lakh) Lease liabilities 5,101.30 ... Lease liabilities 717.81"
    assert sum_parts("lease_liabilities_cr", 5819.11, q2) == ("717.81", "5101.3") and round(to_cr(5819.11, "₹ lakh"), 2) == 58.19
    assert sum_parts("de.lease_liabilities_cr", 5819.5, q2) is None  # not a sum of two quoted numbers
    assert sum_parts("roce_pct", 75.49, q) is None  # only fields filed as non-current + current lines


def test_half_year_only_filing_gives_the_quarter():  # 951a327d20 (SHAREINDIA Sep 2026: only the Apr-Sep column filed)
    from narrativ import metrics
    q1 = {"rev": 4480932000.0, "exp": 2877668000.0, "pat": 1244108000.0, "pat_owners": 1241467000.0, "share_cap": 437651000.0,
          "fv": 2.0, "eps": 5.66}
    h1 = {"rev": 8415830000.0, "exp": 5411904000.0, "pat": 2349513000.0, "pat_owners": 2337305000.0, "share_cap": 437651000.0,
          "fv": 2.0, "eps": 10.72, "cfo": -5101914000.0}
    fin = {"basis": "Consolidated", "quarters": {
        "2026-06-30": {"Consolidated": {"q": q1, "ytd": {}, "q_start": "2026-04-01", "end": "2026-06-30", "shares": 218825500.0}},
        "2026-09-30": {"Consolidated": {"q": {}, "ytd": h1, "ytd_start": "2026-04-01", "end": "2026-09-30", "shares": None}}}}
    s = metrics.series(fin)
    assert max(s["q"]) == "2026-09-30"
    p = s["q"]["2026-09-30"]
    assert p["q"]["rev"] == 8415830000.0 - 4480932000.0 and p["q"]["pat_owners"] == 2337305000.0 - 1241467000.0
    assert "eps" not in p["q"] and "cfo" not in p["q"] and p["q"]["fv"] == 2.0 and p["shares"] == 218825500.0
    assert p["q_start"] == "2026-07-01" and p["q_derived"] and "quarter not filed as a column" in p["flags"][0]
    assert fin["quarters"]["2026-09-30"]["Consolidated"]["q"] == {}  # stored record untouched
    # the quarter's own figures filed under year-to-date dates (INGERRAND Sep 2025): not differenced, left out as before
    fin["quarters"]["2026-09-30"]["Consolidated"]["ytd"] = {**h1, "rev": 4500000000.0, "exp": 2900000000.0}
    assert max(metrics.series(fin)["q"]) == "2026-06-30"


def test_nse_session_falls_back_to_the_other_domain_only_when_blocked(monkeypatch):  # NSE serves .com and .in
    from narrativ import filings as F
    assert F._other_host("https://www.nseindia.com/api/x?a=1") == "https://www.nseindia.in/api/x?a=1"
    assert F._other_host("https://www.nseindia.in/api/x") == "https://www.nseindia.com/api/x"
    assert F._other_host("https://nsearchives.nseindia.com/a.pdf") is None

    class R:
        def __init__(self, code, body=b"[]"):
            self.status_code, self.content, self.ok = code, body, code < 400

        def json(self):
            return []
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(url)
        if "/api/" not in url:
            return R(200, b"<html>")
        return R(403) if "nseindia.com" in url else R(200)
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    ns = F.NSESession.__new__(F.NSESession)
    ns.s, ns.calls = type("S", (), {"get": staticmethod(fake_get)})(), 0
    assert ns.get("https://www.nseindia.com/api/x") == []
    assert any("nseindia.in/api/x" in c for c in calls)
    calls.clear()

    def not_found(url, params=None, timeout=None):
        calls.append(url)
        return R(404, b"")
    ns.s = type("S", (), {"get": staticmethod(not_found)})()
    assert ns.get("https://www.nseindia.com/api/y") is None
    assert not any("nseindia.in" in c for c in calls)  # a 404 is an answer: no second host
