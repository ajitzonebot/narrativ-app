"""The Story sheet's Next block (owner, 29 Nov 2026): every line built by code from checked data, left out when missing."""
from datetime import date

from narrativ.story import next_of, price_of, sheet, trust_of

TODAY = date(2026, 11, 29)
SRC = "https://nsearchives.nseindia.com/corporate/CAPLINPOINT_12112026130916_Q2-SD.pdf"
VAL = {"t": 1, "name": "Deep value", "metric": "P/E", "mkey": "pe", "mval": 22.8,
       "items": [{"id": "V1", "m": 2, "v": "P/E 22.8 vs own 21.2–29.9 (15th percentile, 13 quarters)", "k": "pe"}]}
METRICS = {"rev_yoy_pct": {"v": 17.9}, "pat_yoy_pct": {"v": 15.3}}


def drv(text, due, **kw):
    return {"kind": "capacity", "text": text, "due": due, "quote": f"quote of {text}", "source": SRC, **kw}


def prom(i, due, status="pending", **kw):
    return {"id": f"p{i}", "promise": f"Promise {i}", "due": due, "status": status, "quote": f"Quote {i}", "source": SRC, "updates": [], **kw}


CAPLIN = {"CAPLIPOINT.NS": {
    "drivers": [drv("Vizag API unit has its commercial licence; first DMFs expected within FY27", "2027-03-31"),
                drv("Thervoy oncology API unit to be completed by CY27", "2027-12-31"),
                drv("Pondy OSD and dermatology project aims to more than double existing capacities", None),
                drv("Plans to launch 10 more US products in FY28", "2028-03-31",
                    target={"measure": "other", "of": "part: US product launches", "low": 10, "high": 10, "unit": "products"}),
                drv("12 more pre-filled syringe products to be filed in FY28", "2028-03-31"),
                drv("COL-II sterile facility construction to complete by Aug '27", "2027-08-31"),
                drv("Old plant commissioned", "2026-06-30"),
                drv("Management still targets 20% to 25% growth this year", "2027-03-31",
                    target={"measure": "growth", "of": "company", "growth_of": "revenue", "low": 20, "high": 25, "unit": "%"})],
    "promises": [prom(1, "2027-03-31"), prom(2, "2028-03-31"), prom(3, "2027-12-31"), prom(4, "2027-03-31"), prom(5, "2027-03-31"),
                 prom(6, "2027-08-31")],
    "scan": {"must_go_right": [{"text": "First DMFs filed from Vizag API unit", "check": "Q4 FY27 press release", "due": "2027-05-31"}],
             "kill_switches": [{"text": "Thervoy oncology API unit not completed in CY27", "check": "Q3 FY28 press release", "due": "2028-02-15"}]}}}


def test_full_caplin_like_case():
    nx = next_of("CAPLIPOINT.NS", CAPLIN, {}, METRICS, [], {"val": VAL}, {}, {"next": "2027-01-21"}, TODAY)
    # dated drivers still ahead, soonest first, at most 4 (the undated and the past one are left out)
    assert [x["due"] for x in nx["changing"]] == ["2027-03-31", "2027-03-31", "2027-08-31", "2027-12-31"]
    assert nx["changing"][0]["text"].startswith("Vizag API unit")
    assert all("Old plant" not in x["text"] and "Pondy" not in x["text"] for x in nx["changing"])
    # the sized company-wide target, verbatim, with revenue growth now
    assert nx["why"]["text"] == "Management still targets 20% to 25% growth this year. Revenue today: up 18% on the same quarter last year."
    assert nx["why"]["source"] == SRC
    assert nx["trust"] == {"text": "Too early: 6 promises on record, the first due Mar 2027.", "quote": "Quote 1", "source": SRC}
    assert nx["price"] == "Deep value · P/E 22.8×"
    assert nx["price_tier"] == 1
    assert nx["watch"] == {"next": "First DMFs filed from Vizag API unit (Q4 FY27 press release)", "due": "2027-05-31",
                           "breaks": "Thervoy oncology API unit not completed in CY27", "breaks_due": "2028-02-15"}


def test_reworded_change_kept_with_its_plan():
    plain = [{"src": "Thervoy oncology API unit to be completed by CY27", "text": "Finish the cancer-medicine ingredient plant in 2027"}]
    nx = next_of("CAPLIPOINT.NS", CAPLIN, {}, METRICS, plain, None, None, None, TODAY)
    assert {"text": "Finish the cancer-medicine ingredient plant in 2027", "due": "2027-12-31"} in nx["changing"]


def test_no_theses_shows_only_what_exists():
    nx = next_of("XYZ.NS", {}, {}, METRICS, [], {"val": {**VAL, "t": 3, "name": "Fairly valued", "mval": 58.07}}, {}, {"state": "never"}, TODAY)
    assert nx == {"price": "Fairly valued · P/E 58.1×", "price_tier": 3}
    assert next_of("XYZ.NS", {}, {}, METRICS, [], {"val": {"t": 0, "name": "Not enough data", "metric": "P/E", "mval": None}}, {}, {}, TODAY) is None
    assert price_of({"name": "Rich", "metric": None, "mval": 40}) is None
    assert price_of({"t": 0, "name": "Not enough data", "metric": "P/E", "mval": 31.0}) is None  # grey tier: row hidden
    assert price_of({"t": 1, "name": "Deep value", "metric": "P/E", "mval": 22.8}) == "Deep value · P/E 22.8×"


def test_reader_plans_and_money_guidance_only_without_claude():
    fwd = {"XYZ.NS": {"url": "https://example.invalid/pres.pdf", "items": [
        {"kind": "guidance", "text": "Revenue of ₹500 crore in FY27", "value": 500, "unit": "cr", "due": "2027-03-31", "quote": "₹500 crore"},
        {"kind": "capacity", "text": "New line by June 2027", "due": "2027-06-30", "quote": "June 2027"},
        {"kind": "guidance", "text": "Margins of 12%", "value": 12, "unit": "%", "due": "2027-03-31", "quote": "12%"}]}}
    nx = next_of("XYZ.NS", {}, fwd, {}, [], None, {"next_results": {"date": "2026-11-20"}}, None, TODAY)
    assert [x["text"] for x in nx["changing"]] == ["Revenue of ₹500 crore in FY27", "Margins of 12%", "New line by June 2027"]
    assert nx["why"] == {"text": "Revenue of ₹500 crore in FY27.", "quote": "₹500 crore", "source": "https://example.invalid/pres.pdf"}
    assert "trust" not in nx and "price" not in nx
    assert "watch" not in nx  # results date passed, no must-go-right: no next check (the soonest change is already listed above)
    # Claude's drivers without a sized target: no why from the reader either
    assert "why" not in next_of("XYZ.NS", {"XYZ.NS": {"drivers": [drv("A new plant", "2027-06-30")]}}, fwd, {}, [], None, None, None, TODAY)


def test_next_results_when_no_must_go_right():
    th = {"XYZ.NS": {"drivers": [drv("A new plant", "2027-06-30")]}}
    nx = next_of("XYZ.NS", th, {}, {}, [], None, {"next_results": {"date": "2026-12-05", "purpose": "Financial Results"}}, None, TODAY)
    assert nx["watch"] == {"next": "Next results", "due": "2026-12-05"}


def test_promise_record_due_vs_too_early():
    th = {"X.NS": {"promises": [prom(1, "2026-03-31", "delivered", updates=[{"type": "actual", "quote": "We did it", "source": "https://a.invalid/x"}]),
                                prom(2, "2026-06-30", "missed"), prom(3, "2026-09-30", "delayed"), prom(4, "2027-03-31")]}}
    assert trust_of("X.NS", th, TODAY) == {"text": "Delivered 1 of 3 promises that came due (1 late, 1 missed); 1 more is still open.",
                                           "quote": "Quote 3", "source": SRC}
    th["X.NS"]["promises"] = [prom(1, "2026-03-31", "beat"), prom(2, "2026-06-30", "delivered", updates=[{"type": "actual", "quote": "Done", "source": "https://a.invalid/y"}])]
    assert trust_of("X.NS", th, TODAY) == {"text": "Delivered 2 of 2 promises that came due.", "quote": "Done", "source": "https://a.invalid/y"}
    assert trust_of("X.NS", {"X.NS": {"promises": [prom(1, "2027-06-30")]}}, TODAY)["text"] == "Too early: 1 promise on record, due Jun 2027."
    assert trust_of("X.NS", {"X.NS": {"promises": [prom(1, "2026-10-31"), prom(2, "2027-06-30")]}}, TODAY)["text"] == \
        "Not checked yet: 2 promises on record; the first was due Oct 2026."
    assert trust_of("X.NS", {"X.NS": {"promises": []}}, TODAY) is None


def test_sheet_keeps_old_fields_and_adds_next():
    st = {"stocks": {}}
    out = sheet("CAPLIPOINT.NS", {"t": [1, 2, 1, 0, 5]}, METRICS, "Caplin makes medicines. More text.", CAPLIN, {}, st,
                levels={"val": VAL}, stock={}, scan={}, today=TODAY)
    for k in ("what", "money", "going", "plans", "risks", "one_line", "written", "plain"):
        assert k in out
    assert out["risks"] == ["Thervoy oncology API unit not completed in CY27"]
    assert out["next"]["price"] == "Deep value · P/E 22.8×"
    old = sheet("CAPLIPOINT.NS", {"t": [1, 2, 1, 0, 5]}, METRICS, "Caplin makes medicines.", {}, {}, st)
    assert "next" not in old  # no theses, no levels: nothing to put under Next


CAPLIN_EVENTS = [
    {"date": "2026-11-19", "sev": "info", "text": "Caplin Point Laboratories Limited has informed the Exchange about Transcript", "url": "https://x.invalid/t"},
    {"date": "2026-11-17", "sev": "red", "type": "Regulatory inspection: adverse", "url": "https://x.invalid/fda",
     "text": "Caplin Point Laboratories Limited has informed the Exchange about Classification of US FDA Inspection at the facility of "
             "Caplin Steriles Limited (Company's Subsidiary) as OAI"},
    {"date": "2026-10-02", "sev": "red", "text": "Caplin Point Laboratories Limited has informed the Exchange regarding Resignation of Statutory Auditor"},
    {"date": "2026-09-30", "sev": "red", "text": "Caplin Point Laboratories Limited has informed the Exchange about Something else"},
    {"date": "2026-06-01", "sev": "red", "text": "Too old, outside 90 days"}]


def test_watch_red_events():
    from narrativ.story import watch_red
    red = watch_red({"events": CAPLIN_EVENTS}, TODAY)
    assert red == [{"text": 'US FDA rated the inspection of Caplin Steriles Limited (a subsidiary) "Official Action Indicated", the worst of three ratings.',
                    "date": "2026-11-17", "url": "https://x.invalid/fda"},
                   {"text": "Resignation of Statutory Auditor.", "date": "2026-10-02"}]  # newest first, at most 2, no info events
    assert watch_red({"events": CAPLIN_EVENTS[-1:]}, TODAY) == []
    long = watch_red({"events": [{"date": "2026-11-01", "sev": "red", "text": "X Ltd has informed the Exchange about " + "word " * 60}]}, TODAY)
    assert long[0]["text"].endswith("word…") and len(long[0]["text"]) <= 161
    nx = next_of("CAPLIPOINT.NS", CAPLIN, {}, METRICS, [], None, {"events": CAPLIN_EVENTS}, None, TODAY)
    assert nx["watch_red"][0]["date"] == "2026-11-17" and nx["watch"]["next"].startswith("First DMFs")


def test_next_meets_fin_contract():
    import json

    from scripts import check_contract as CC
    vs = CC.validators()["fin.schema.json"]
    d = json.loads((CC.DATA / "fin" / "CAPLIPOINT.NS.json").read_text())
    d["narrativ"] = sheet("CAPLIPOINT.NS", {"t": [1, 2, 1, 0, 5]}, METRICS, "Caplin makes medicines.", CAPLIN, {}, {"stocks": {}},
                          levels={"val": VAL}, stock={"events": CAPLIN_EVENTS}, scan={}, today=TODAY)
    assert set(d["narrativ"]["next"]) == {"changing", "why", "trust", "price", "price_tier", "watch_red", "watch"}
    assert [e.json_path for e in vs.iter_errors(d)] == []
    d["narrativ"]["next"]["trust"] = {"quote": "no text"}
    assert any(e.validator == "required" for e in vs.iter_errors(d))
