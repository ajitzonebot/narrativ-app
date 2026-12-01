"""Issue log 0e2a35f14c: a call-outcome letter that names the financial results is not the results filing."""
from datetime import date

from narrativ import packs as P

TODAY = date(2026, 11, 30)


def _ann(rows):
    return {"rows": {"GULFOILLUB.NS": [r + ["event", P.RESULTS_RULE] for r in rows]}}


def test_call_outcome_letter_is_not_the_results_doc():
    outcome = ["2026-10-30", "Analysts/Institutional Investor Meet/Con. Call Updates",
               "The Company has conducted its Earnings Conference Call today viz. Friday, October 30, 2026 on the financial results",
               "https://n/GULFOILLUB_30102026181118_Earningscalloutcome30102026.pdf"]
    results = ["2026-10-29", "Financial Results", "Unaudited financial results for the quarter ended September 30, 2026",
               "https://n/GULFOILLUB_29102026_UFR.pdf"]
    d = P._results_doc("GULFOILLUB.NS", _ann([results, outcome]), TODAY)
    assert d["url"].endswith("_UFR.pdf")
    assert P._results_doc("GULFOILLUB.NS", _ann([outcome]), TODAY) is None


def test_results_filing_that_mentions_a_call_is_kept():
    r = ["2026-11-10", "Outcome of Board Meeting", "Board approved the unaudited financial results; an earnings call will be held on 12 Nov",
         "https://n/res.pdf"]
    assert P._results_doc("GULFOILLUB.NS", _ann([r]), TODAY)["url"] == "https://n/res.pdf"


# issue log 472c9f8342 (MANAKSTEEL): the 3-page highlights filed 40 minutes after the full outcome on the same day won the tie
def test_full_filing_beats_highlights_the_same_day():
    rows = {"rows": {"MANAKSTEEL.NS": [
        ["2026-11-14", "General Updates", "Manaksia Steels Limited has informed the Exchange about Key Financial Highlights on the "
         "Un-audited Financial Results for the Q2 FY 2027", "https://n/MANAKSTEEL_14112026153916_Key_Financial_Highlights_Q2_FY_27.pdf",
         "event", P.RESULTS_RULE],
        ["2026-11-14", "Outcome of Board Meeting", "Manaksia Steels Limited has submitted to the Exchange, the financial results for "
         "the period ended September 30, 2026.", "https://n/MANAKSTEEL_14112026145921_MSLOUTCOMEFINALsigned.pdf", "event", P.RESULTS_RULE]]}}
    assert P._results_doc("MANAKSTEEL.NS", rows, TODAY)["url"].endswith("MSLOUTCOMEFINALsigned.pdf")
    rows["rows"]["MANAKSTEEL.NS"].reverse()  # whatever the stored order
    assert P._results_doc("MANAKSTEEL.NS", rows, TODAY)["url"].endswith("MSLOUTCOMEFINALsigned.pdf")
    # highlights filed a day later still give way to the full filing of the same results
    rows["rows"]["MANAKSTEEL.NS"][1][0] = "2026-11-15"
    assert P._results_doc("MANAKSTEEL.NS", rows, TODAY)["url"].endswith("MSLOUTCOMEFINALsigned.pdf")
    # only the highlights stored: they are what there is
    only = {"rows": {"MANAKSTEEL.NS": [r for r in rows["rows"]["MANAKSTEEL.NS"] if "Highlights" in r[3]]}}
    assert "Highlights" in P._results_doc("MANAKSTEEL.NS", only, TODAY)["url"]


# 0e2a35f14c (WAAREEENER): the outcome's subject names only the board meeting; the press release filed with it names the results
def test_board_outcome_with_results_named_the_same_day():
    rows = {"rows": {"WAAREEENER.NS": [
        ["2026-10-31", "Outcome of Board Meeting", "Waaree Energies Limited has informed the Exchange regarding Outcome of Board "
         "Meeting held on October 31, 2026.", "https://n/WAAREE_31102026200336_OutcomeofBoardMeeting_signed.pdf", "event", "Board meeting date"],
        ["2026-10-27", "Press Release", "Waaree Energies Limited has informed the Exchange regarding a press release for the Unaudited "
         "Financial Results for the quarter and half year ended September 30, 2026", "https://n/WAAREE_27102026212648_PressRelease_Signed.pdf",
         "download", "Guidance / business update"],
        ["2026-10-27", "Outcome of Board Meeting", "Waaree Energies Limited has submitted to the Exchange the Outcome of Board Meeting "
         "held on Tuesday, October 27, 2026.", "https://n/WAAREE_27102026200536_OutcomeofBoardMeeting.pdf", "event", "Board meeting date"]]}}
    assert P._results_doc("WAAREEENER.NS", rows, TODAY)["url"].endswith("WAAREE_27102026200536_OutcomeofBoardMeeting.pdf")


def test_call_and_board_notices_are_not_results():
    sched = ["2026-11-02", "Analysts/Institutional Investor Meet/Con. Call Updates", "We hereby inform you that an Earnings Conference "
             "Call is scheduled to be held on Friday, November 6, 2026 in connection with the Unaudited Financial Results",
             "https://n/sched.pdf"]
    notice = ["2026-11-20", "Board Meeting Intimation", "Board meeting on 30 Jan 2027 to consider and approve the unaudited "
              "financial results for the quarter ended December 31, 2026", "https://n/bmi.pdf"]
    news = ["2026-10-29", "Copy of Newspaper Publication", "Newspaper extract of the Unaudited Financial Results", "https://n/news.pdf"]
    results = ["2026-10-28", "Outcome of Board Meeting", "The Board approved the Unaudited Financial Results for the quarter ended "
               "September 30, 2026", "https://n/ufr.pdf"]
    assert P._results_doc("GULFOILLUB.NS", _ann([sched, notice, news, results]), TODAY)["url"] == "https://n/ufr.pdf"
    # an outcome that approves the results and also announces the call is still the results filing
    both = ["2026-10-28", "Outcome of Board Meeting", "The Board approved the Unaudited Financial Results; an earnings call is "
            "scheduled to be held on 30 Oct", "https://n/both.pdf"]
    assert P._results_doc("GULFOILLUB.NS", _ann([both]), TODAY)["url"] == "https://n/both.pdf"
    # an outcome whose subject also names the press release still beats the press release filed after it
    outcome = ["2026-10-28", "Outcome of Board Meeting", "Financial results and press release for the quarter", "https://n/out.pdf"]
    pr = ["2026-10-28", "Press Release", "Press release on the unaudited financial results", "https://n/pr.pdf"]
    assert P._results_doc("GULFOILLUB.NS", _ann([pr, outcome]), TODAY)["url"] == "https://n/out.pdf"
