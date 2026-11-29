"""Offline tests for the silent-zero audit (audits/silent_zero_2026-11-29.md): a value that is not filed or not marked must
stay unknown, not count as 0 in a ratio, a margin or a published label."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run  # noqa: E402
from narrativ import funnel as FN  # noqa: E402
from narrativ import metrics as MX  # noqa: E402

CR = 1e7
ENDS = ["2023-12-31", "2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30",
        "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]


def _p(end: str) -> dict:
    """One quarter: revenue 100, expenses 85 (they include finance cost 2 and depreciation 5) -> EBITDA 22 (22% margin).
    Half-year ends carry a balance sheet with borrowings 60 and cash 10."""
    q = {"rev": 100 * CR, "exp": 85 * CR, "fin": 2 * CR, "dep": 5 * CR, "oi": 1 * CR, "pbt": 16 * CR, "pat": 12 * CR,
         "pat_owners": 12 * CR, "share_cap": 10 * CR, "fv": 10.0, "eps": 12.0}
    bs = {"equity": 300 * CR, "equity_owners": 300 * CR, "borr_ncur": 60 * CR, "borr_cur": 0.0, "cash": 10 * CR,
          "lease_chk": 1} if end[5:7] in ("03", "09") else {}
    return {"q": q, "ytd": {}, "bs": bs, "shares": 1e7, "flags": [], "url": "u", "filed": end, "kind": "general"}


def _fin(no_dep: tuple = ()) -> dict:
    qs = {e: _p(e) for e in ENDS}
    for e in no_dep:
        qs[e] = copy.deepcopy(qs[e])
        del qs[e]["q"]["dep"]  # the filing has no depreciation line (GICL Jun-Dec 2025, RUCHIRA Mar-Jun 2025 in the data)
    return {"basis": "Consolidated", "quarters": {qe: {"Consolidated": p} for qe, p in qs.items()}}


# ---------------------------------------------------------------- 1. EBITDA with a depreciation line not filed
def test_quarter_ebitda_is_unknown_when_depreciation_is_not_filed():
    p = _p("2026-09-30")
    assert MX._ebitda_q(p) == pytest.approx(22 * CR)
    del p["q"]["dep"]
    # was 17 cr: expenses include depreciation, so adding 0 for the missing line understated EBITDA by the depreciation
    assert MX._ebitda_q(p) is None
    p = _p("2026-09-30")
    p["q"]["dep"] = 0.0  # filed as 0 (137 quarters in the data do this): a real zero is kept
    assert MX._ebitda_q(p) == pytest.approx(17 * CR)


def test_net_debt_ebitda_and_margin_agree_when_a_ttm_quarter_lacks_depreciation():
    M = MX.compute(_fin(), 100.0)
    assert MX.val(M, "ebitda_margin_pct") == pytest.approx(22.0)
    assert MX.val(M, "net_debt_ebitda") == pytest.approx(round(50 / 88, 2))
    M = MX.compute(_fin(no_dep=("2026-03-31",)), 100.0)
    # the TTM EBITDA margin was already a dash (compute() needs depreciation for all 4 quarters); net debt / EBITDA used
    # the same 4 quarters with depreciation as 0 (was 50 / 83 = 0.60x on an understated EBITDA): now a dash as well
    assert MX.val(M, "ebitda_margin_pct") is None
    assert MX.val(M, "net_debt_ebitda") is None


def test_quarter_margin_is_a_dash_when_the_latest_quarter_lacks_depreciation():
    M = MX.compute(_fin(no_dep=("2026-09-30",)), 100.0)
    assert MX.val(M, "ebitda_margin_q_pct") is None  # was 17.0% (app "opm_pct")
    assert M["quarterly"][-1][3] is None  # the quarterly chart already showed no margin when EBITDA was None


def test_margin_range_skips_a_quarter_without_depreciation():
    assert MX.val(MX.compute(_fin(), 100.0), "margin_range_12q_pts") == pytest.approx(0.0)
    M = MX.compute(_fin(no_dep=("2025-06-30",)), 100.0)
    # was 5.0 pts: the artefact quarter (17% against 22%) widened the range (funnel.business_type: > 8 pts -> Cyclical)
    assert MX.val(M, "margin_range_12q_pts") == pytest.approx(0.0)
    assert M["margin_range_12q_pts"]["in"]["quarters"] == 11


# ---------------------------------------------------------------- 2. scan view: fundamentals leg with an unmarked lens
def _scan(fund_marks, mgmt_marks):
    cl = {"fundamentals": [{"id": f"F{i}", "mark": m} for i, m in enumerate(fund_marks)],
          "management": [{"id": f"M{i}", "mark": m} for i, m in enumerate(mgmt_marks)]}
    return run.scan_view({"scan_raw": {"date": "2026-11-29", "checklist": cl}}, {}, 100.0, None, None)["legs"]["fundamentals"]


def test_fundamentals_leg_does_not_count_an_unmarked_lens_as_zero():
    assert _scan(["y", "y"], ["u"]) == "on"   # management unmarked: fundamentals alone (unchanged)
    assert _scan(["u"], ["y", "y"]) == "on"   # fundamentals unmarked: management alone (was "half": (0 + 1.0) / 2)
    assert _scan(["y"], ["n"]) == "half"      # both marked: the mean (unchanged)
    assert _scan(["u"], ["u"]) == "off"       # neither marked (unchanged)


# ---------------------------------------------------------------- 3. primary multiple: unknown profit is not a loss
def _mx(**vals):
    return {k: {"v": x} for k, x in vals.items() if x is not None}


def test_unknown_ttm_profit_does_not_relabel_a_stock_loss_making():
    # HERITGFOOD in the data: profit filed every quarter, but two quarters lack the owners' line, so pat_ttm_cr (and P/E)
    # are None; (None or 0) <= 0 relabelled it "Loss-making / early" and valued it on EV / sales against loss-makers
    assert FN.primary(_mx(ev_sales=0.25), "Standard") == ("Standard", "pe", None)
    assert FN.primary(_mx(ev_sales=0.25, pat_ttm_cr=-4.0), "Standard") == ("Loss-making / early", "ev_sales", 0.25)
    assert FN.primary(_mx(ev_sales=0.25, pat_ttm_cr=0.0), "Standard") == ("Loss-making / early", "ev_sales", 0.25)
    assert FN.primary(_mx(ev_sales=0.25, pat_ttm_cr=110.0, pe=18.0), "Standard") == ("Standard", "pe", 18.0)
