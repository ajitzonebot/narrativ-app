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
