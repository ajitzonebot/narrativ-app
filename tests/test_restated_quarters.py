"""narrativ/metrics.py restated_break / _restated: a filing whose year to date restates its earlier quarters (a demerger, sale or
merger) marks a break; figures mixing quarters from both sides are not meaningful (issue log adee16158e, INDIAGLYCO, 1 Dec 2026)."""
from narrativ import metrics as MX

CR = 1e7
STARTS = {"06-30": "04-01", "09-30": "07-01", "12-31": "10-01", "03-31": "01-01"}


def quarter(qe: str, rev_cr: float, ytd_cr: float | None = None, fy_start: str | None = None) -> dict:
    """One consolidated filing: revenue, costs at 85% of revenue, profit at 8%, 10 crore shares of ₹10."""
    y, md = qe[:4], qe[5:]
    rev = rev_cr * CR
    q = {"rev": rev, "exp": rev * 0.85, "fin": rev * 0.01, "dep": rev * 0.02, "oi": rev * 0.005, "pbt": rev * 0.11,
         "pat": rev * 0.08, "pat_owners": rev * 0.08, "eps": rev * 0.08 / 1e8, "share_cap": 1e9, "fv": 10}
    p = {"end": qe, "q_start": f"{y}-{STARTS[md]}", "q": q, "shares": 1e8, "filed": qe, "url": "u", "kind": "general",
         "bs": {"equity": 5000 * CR, "borr_ncur": 500 * CR, "cash": 100 * CR}}
    if ytd_cr is not None:
        p["ytd_start"] = fy_start
        p["ytd"] = {**{k: v * ytd_cr / rev_cr for k, v in q.items() if k not in ("share_cap", "fv", "eps")},
                    "share_cap": 1e9, "fv": 10}
    else:
        p["ytd_start"] = p["q_start"]
    return {"Consolidated": p}


def fin(quarters: dict) -> dict:
    return {"symbol": "X.NS", "basis": "Consolidated", "quarters": quarters}


def demerged():
    # 2,500 cr a quarter until June 2026; the Sep 2026 filing shows 362 cr and states the half year at 719.5 cr
    qs = {qe: quarter(qe, 2500) for qe in ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30")}
    qs["2026-09-30"] = quarter("2026-09-30", 362.4, ytd_cr=719.5, fy_start="2026-04-01")
    return fin(qs)


def test_a_demerger_marks_figures_that_mix_both_companies_not_meaningful():
    M = MX.compute(demerged(), 100.0)
    r = M["restated"]
    assert r["quarter"] == r["new_basis_from"] == "2026-09-30" and r["quarters_since"] == 0
    assert r["restated_cr"] == 357.1 and r["first_filed_cr"] == 2500.0
    for k in ("revenue_ttm_cr", "pat_ttm_cr", "pe", "ev_ebitda", "rev_yoy_pct", "roce_pct"):
        assert M[k]["nm"] is True and "restates the earlier quarters" in M[k]["nm_why"], k
        assert MX.val(M, k) is None  # kept out of scores and rules
    assert MX.val(M, "ebitda_margin_q_pct") is not None  # the latest quarter alone is the new company
    assert MX.val(M, "de") is not None  # the latest balance sheet is after the demerger
    assert any("restated in the 2026-09-30 filing" in f for f in M["flags"])


def test_figures_whose_quarters_are_all_on_the_new_basis_stay():
    f = demerged()
    for qe in ("2026-12-31", "2027-03-31", "2027-06-30"):
        f["quarters"][qe] = quarter(qe, 370)
    M = MX.compute(f, 100.0)
    assert M["restated"]["quarters_since"] == 3
    assert MX.val(M, "revenue_ttm_cr") is not None  # Sep 2026 to Jun 2027: all after the demerger
    assert M["rev_yoy_pct"]["nm"] is True           # Jun 2027 against Jun 2026 (before)


def test_a_wrongly_parsed_year_to_date_is_not_a_break():
    # TECHM-like: the 9-month column read as one quarter leaves a negative remainder
    qs = {qe: quarter(qe, 13000) for qe in ("2025-03-31", "2025-06-30", "2025-09-30")}
    qs["2025-12-31"] = quarter("2025-12-31", 14000, ytd_cr=14393, fy_start="2025-04-01")
    assert MX.restated_break(MX.series(fin(qs))) is None


def test_a_normal_year_to_date_is_not_a_break():
    qs = {qe: quarter(qe, 1000) for qe in ("2025-03-31", "2025-06-30")}
    qs["2025-09-30"] = quarter("2025-09-30", 1100, ytd_cr=2100, fy_start="2025-04-01")
    assert MX.restated_break(MX.series(fin(qs))) is None
    assert "restated" not in MX.compute(fin(qs), 100.0)
