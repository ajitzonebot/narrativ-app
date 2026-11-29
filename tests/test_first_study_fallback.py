"""First studies without a call (owner, 29 Nov 2026): the quick check reads the latest results filing and annual report when
the company files no readable transcript or presentation (narrativ/packs.py fallback_docs / docs_basis, narrativ/next.py)."""
import json
from datetime import date, datetime

from narrativ import next as NX
from narrativ import packs as P
from narrativ import verify as V

TODAY = date(2026, 11, 29)
NOW = datetime(2026, 11, 29, 10, 0, tzinfo=NX.IST)
FALLBACK = {"docs_checked": True, "readable_docs": 0, "fallback_docs": 2, "docs_basis": "results+annual_report"}
NONE = {"docs_checked": True, "readable_docs": 0, "fallback_docs": 0, "docs_basis": None}
READY = {"docs_checked": True, "readable_docs": 1, "fallback_docs": 0, "docs_basis": "call"}
PROSE = "We expect revenue growth of 20% next year as the new plant is commissioned. " * 40


def _ladder(queue, backlog, theses, packs):
    q = {"date": "2026-11-28", "items": queue}
    b = {"date": "2026-11-28", "items": backlog}
    items, sk = NX.ladder(q, b, theses, {}, packs.get, "catalyst", str(TODAY), NOW)
    return [x["symbol"] for x in items], sk


def test_docs_ready_takes_fallback_for_first_studies_only():
    assert NX.docs_ready(FALLBACK) is False
    assert NX.docs_ready(FALLBACK, first_study=True) is True
    assert NX.docs_ready(NONE, first_study=True) is False
    assert NX.docs_ready(READY) is True
    assert NX.docs_ready({**FALLBACK, "docs_checked": False}, first_study=True) is None


def test_ladder_serves_first_study_on_fallback_and_still_skips_driver_hunt():
    q = [{"symbol": "H", "task": "enrich", "pos": "no_driver"}]
    b = [{"symbol": "F", "task": "enrich", "pos": "first_study"}, {"symbol": "G", "task": "enrich", "pos": "first_study"}]
    got, sk = _ladder(q, b, {"H": {"updated": "2026-10-01"}}, {"H": FALLBACK, "F": FALLBACK, "G": NONE})
    assert got == ["F"]
    assert sk[NX.WAIT_CALL] == 1 and sk[NX.WAIT_FIRST] == 1
    assert NX.WAIT_FIRST == "waiting for a readable call, presentation, results filing or annual report"


def test_doc_basis_counts_readable_fallbacks():
    good, poor = {"grade": "good"}, {"grade": "poor"}
    call = {"kind": "transcript", "has_text": True, "quality": good}
    res = {"kind": "results", "has_text": True, "quality": good, "fallback": True}
    ar = {"kind": "annual_report", "has_text": True, "quality": good, "fallback": True}
    assert P.doc_basis([call, res]) == (1, 1, "call")
    assert P.doc_basis([res, ar]) == (0, 2, "results+annual_report")
    assert P.doc_basis([ar]) == (0, 1, "annual_report")
    assert P.doc_basis([{**ar, "quality": poor}, {**res, "has_text": False}]) == (0, 0, None)
    assert P.doc_basis([{**res, "fallback": False}]) == (0, 0, None)  # a review pack's results filing is not a fallback


def test_ar_section_starts_at_the_mda_heading():
    toc = "TABLE OF CONTENTS\nManagement Discussion and Analysis Report 82\n"
    notice = "Notice of AGM. " * 300
    board = "9. MANAGEMENT DISCUSSIONS AND ANAL YSIS REPORT:\n The report is presented in a separate section. " + "Board text. " * 50
    mda = "MANAGEMENT DISCUSSION AND ANAL YSIS REPORT\n1. ECONOMIC REVIEW\n Global Economy\n" + PROSE
    text = toc + notice + board + mda
    assert P.ar_section(text).startswith("MANAGEMENT DISCUSSION AND ANAL YSIS REPORT\n1. ECONOMIC")
    assert P.ar_section("no heading here " * 100) == "no heading here " * 100


class FakeNS:
    def __init__(self, data):
        self.data, self.calls = data, 0

    def get(self, url, params=None, as_json=True, tries=3):
        self.calls += 1
        assert url == P.AR_API and params == {"index": "equities", "symbol": "ABC"}
        return self.data


def test_annual_report_from_nse_list_cached_then_announcement(monkeypatch, tmp_path):
    monkeypatch.setattr(P, "AR_CACHE", tmp_path / "ar.json")
    monkeypatch.setattr(P, "_AR", {})
    monkeypatch.setattr(P, "_AR_STATE", {"loaded": False, "dirty": False})
    ns = FakeNS({"data": [
        {"fromYr": "2024", "toYr": "2025", "broadcast_dttm": "30-AUG-2025 12:22:16", "fileName": "https://nsearchives.nseindia.com/annual_reports/AR_1_ABC_2024_2025.pdf"},
        {"fromYr": "2025", "toYr": "2026", "broadcast_dttm": "27-AUG-2026 13:21:14", "fileName": "https://nsearchives.nseindia.com/annual_reports/AR_2_ABC_2025_2026.pdf"},
        {"fromYr": "2022", "toYr": "2023", "broadcast_dttm": "-", "fileName": "https://nsearchives.nseindia.com/annual_reports/AR_0_ABC.zip"}]})
    d = P.annual_report_doc("ABC.NS", {}, TODAY, ns)
    assert d == {"kind": "annual_report", "date": "2026-08-27", "title": "Annual report 2025-2026 (NSE annual reports)",
                 "url": "https://nsearchives.nseindia.com/annual_reports/AR_2_ABC_2025_2026.pdf"}
    P._ar_save()
    assert json.loads((tmp_path / "ar.json").read_text())["ABC.NS"]["at"] == "2026-11-29"
    assert P.annual_report_doc("ABC.NS", {}, date(2026, 12, 3), ns)["date"] == "2026-08-27" and ns.calls == 1  # cached a week
    assert P.annual_report_doc("ABC.BO", {}, TODAY, ns) is None  # BSE-only: no NSE list, no announcement rows
    # NSE's list empty: an announcement whose subject names the annual report (not a BRSR filing)
    ann = {"rows": {"ABC.NS": [["2026-09-01", "Annual Report", "Annual Report for FY 2025-26", "https://n/ar.pdf", "download", "Annual report"],
                               ["2026-09-02", "BRSR", "Business Responsibility and Sustainability Report", "https://n/brsr.pdf", "download", "Annual report"]]}}
    P._AR.clear()
    ns2 = FakeNS({"data": []})
    assert P.annual_report_doc("ABC.NS", ann, TODAY, ns2)["url"] == "https://n/ar.pdf"
    old = FakeNS({"data": [{"fromYr": "2023", "toYr": "2024", "broadcast_dttm": "20-AUG-2024 10:00:00", "fileName": "https://n/AR_old.pdf"}]})
    P._AR.clear()
    assert P.annual_report_doc("ABC.NS", {}, TODAY, old) is None  # older than AR_DAYS: not the latest one


def _build(monkeypatch, tmp_path, queue, theses, max_minutes=12.0):
    monkeypatch.setattr(P, "OUT", tmp_path / "packs")
    monkeypatch.setattr(P, "TXT", tmp_path / "txt")
    monkeypatch.setattr(P, "AR_CACHE", tmp_path / "ar.json")
    monkeypatch.setattr(P, "_AR", {"ABC.NS": {"at": "2026-11-29", "rows": [{"date": "2026-08-27", "fy": "2025-2026", "url": "https://n/AR_ABC.pdf"}]},
                                   "HUNT.NS": {"at": "2026-11-29", "rows": [{"date": "2026-08-27", "fy": "2025-2026", "url": "https://n/AR_HUNT.pdf"}]}})
    monkeypatch.setattr(P, "_AR_STATE", {"loaded": True, "dirty": False})
    monkeypatch.setattr("narrativ.filings.NSESession", lambda: object())
    monkeypatch.setattr(P, "_docs_for", lambda *a, **k: [])
    texts = {"https://n/res_ABC.pdf": PROSE, "https://n/AR_ABC.pdf": "MANAGEMENT DISCUSSION AND ANALYSIS\nIndustry overview\n" + PROSE}
    monkeypatch.setattr(P, "_text", lambda u, ns: (texts.get(u), 4) if u in texts else (None, None))
    ann = {"rows": {s: [["2026-11-10", "Financial Results", "Unaudited financial results Q2", f"https://n/res_{s[:-3]}.pdf", "event", P.RESULTS_RULE]]
                    for s in ("ABC.NS", "HUNT.NS")}}
    P.build(queue, TODAY, ann, {}, {}, {}, {}, {}, theses, {}, lambda M, k: None, max_minutes=max_minutes)
    return {f.stem: json.loads(f.read_text()) for f in (tmp_path / "packs").glob("*.json")}


def test_pack_fields_for_first_study_without_call(monkeypatch, tmp_path):
    q = [{"symbol": "ABC.NS", "task": "enrich", "pos": "first_study"}, {"symbol": "HUNT.NS", "task": "enrich", "pos": "no_driver"}]
    pk = _build(monkeypatch, tmp_path, q, {"HUNT.NS": {"updated": "2026-10-01"}})
    a, h = pk["ABC.NS"], pk["HUNT.NS"]
    assert (a["readable_docs"], a["fallback_docs"], a["docs_basis"], a["fallback_checked"]) == (0, 2, "results+annual_report", True)
    kinds = {d["kind"]: d for d in a["documents"]}
    assert set(kinds) == {"results", "annual_report"} and all(d["fallback"] and d["excerpts"] for d in kinds.values())
    assert kinds["annual_report"]["excerpts"][0].startswith("MANAGEMENT DISCUSSION")
    assert "results filing and annual report" in a["no_call_note"]
    # a driver hunt on a studied stock gets no fallback: it still waits for a call or presentation
    assert (h["readable_docs"], h["fallback_docs"], h["docs_basis"]) == (0, 0, None) and h["documents"] == [] and "fallback_checked" not in h
    assert NX.docs_ready(a, first_study=True) and NX.docs_ready(h) is False


def test_fallback_stops_before_the_time_budget_ends(monkeypatch, tmp_path):
    q = [{"symbol": "ABC.NS", "task": "enrich", "pos": "first_study"}]
    monkeypatch.setattr(P, "FALLBACK_SHARE", 0.0)
    a = _build(monkeypatch, tmp_path, q, {})["ABC.NS"]
    assert a["docs_checked"] is True and a["fallback_checked"] is False and a["fallback_docs"] == 0 and a["documents"] == []


def test_verify_keeps_triage_basis_and_note():
    tr = {"date": "2026-11-29", "outcome": "story", "story": "A new plant is planned", "basis": "results+annual_report",
          "note": "no call held; no dated forward statement in the results or annual report",
          "read": ["https://nsearchives.nseindia.com/annual_reports/AR_1.pdf"]}
    v, rep = V.verify_all({"S": {"triage": tr}})
    assert v["S"]["triage"]["basis"] == "results+annual_report" and v["S"]["triage"]["note"].startswith("no call held")
    v, rep = V.verify_all({"S": {"triage": {**tr, "basis": "website"}}})
    assert "triage" not in v["S"] and [r for r in rep["S"]["rejected"] if r["id"] == "triage"]
