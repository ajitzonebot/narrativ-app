"""Talking to investors (owner, 30 Nov 2026; RULES.md "Talking to investors"; narrativ/comms.py, funnel.comm_apply)."""
import copy
from datetime import date, timedelta

from narrativ import comms as CM
from narrativ import config
from narrativ import funnel as FN

TODAY = date(2026, 11, 30)
# the last 8 results quarters on 30 Nov 2026 (Sep 2026 results filed 5 Nov), newest first
QS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30", "2025-03-31", "2024-12-31"]


def call(qe: str, kind: str = "transcript", days: int = 40) -> list:
    """A call filing in quarter qe's results season (qe + days)."""
    d = (date.fromisoformat(qe) + timedelta(days=days)).isoformat()
    return [d, kind, f"{kind} of the earnings call", f"https://nsearchives.nseindia.com/corporate/X_{d}_{kind}.pdf"]


def sig(rows, cover="2023-08-01", listed=None, pat=None, last_q="2026-09-30", filed="2026-11-05"):
    return CM.signals(sorted(rows, key=lambda r: r[0], reverse=True), TODAY, last_q, filed, listed, cover, pat)


# ------------------------------------------------------------------ detection
def test_kind_of_reads_exchange_subjects():
    meet = "Analysts/Institutional Investor Meet/Con. Call Updates"
    assert CM.kind_of(meet, "X Limited has informed the Exchange about Transcript") == "transcript"
    assert CM.kind_of(meet, "X Limited has informed the Exchange about Link of Recording") == "recording"
    assert CM.kind_of("Recording of Analysts/Institutional Investor Meet/Con. Call", "X has informed about recording") == "recording"
    assert CM.kind_of("Investor Presentation", "X Limited has informed the Exchange about Investor Presentation") == "presentation"
    assert CM.kind_of(meet, "X has informed the Exchange about Outcome of the Earnings Conference Call held on November 12, 2025.") == "outcome"
    assert CM.kind_of(meet, "We hereby inform you that the Company has concluded its Earnings Conference Call today") == "outcome"
    assert CM.kind_of("Updates", "X Limited has informed the Exchange regarding Earning Presentation.") == "presentation"
    assert CM.kind_of(meet, "X Limited has informed the Exchange about Schedule of meet") is None  # planned, not held
    assert CM.kind_of(meet, "X has informed the Exchange about Cancellation of 2Q FY26 Post Results Conference Call") is None
    assert CM.kind_of(meet, "Outcome of analyst meet") is None  # one-on-one meetings: not an earnings call
    assert CM.kind_of("Shareholders meeting", "Transcript of the Annual General Meeting") is None  # AGM
    assert CM.kind_of("Copy of Newspaper Publication", "Financial results") is None


def test_quarter_ends():
    assert CM._qe(date(2026, 11, 30)) == date(2026, 9, 30) and CM._qe(date(2026, 9, 30)) == date(2026, 9, 30)
    assert CM._next_qe(date(2025, 12, 31)) == date(2026, 3, 31) and CM._prev_qe(date(2026, 3, 31)) == date(2025, 12, 31)
    assert CM.qlabel(date(2026, 9, 30)) == "Q2 FY27" and CM.qlabel(date(2026, 3, 31)) == "Q4 FY26"


# ------------------------------------------------------------------ 1 regular communicator
def test_regular_counts_quarters_with_a_call():
    s = sig([call(q) for q in QS[:7]])  # 7 of 8 (none for Dec 2024)
    assert s["regular"]["on"] is True
    assert s["regular"]["v"].startswith("Calls held in 7 of the last 8 quarters (latest 9 Nov 2026)")
    assert "transcript filed for 7" in s["regular"]["v"] and s["regular"]["u"].endswith(".pdf")
    two = [call(q) for q in QS[:5]] + [call(QS[0], "recording", 3)]  # two filings for one quarter count once
    assert sig(two)["regular"]["on"] is False and "5 of the last 8" in sig(two)["regular"]["v"]
    assert sig([])["regular"] == {"on": False, "v": "No earnings call filed in the last 8 quarters", "u": None,
                                  "why": "needs calls in 6 of the last 8 quarters"}


def test_presentations_alone_are_not_calls():
    s = sig([[r[0], "presentation", "Investor Presentation", r[3]] for r in (call(q) for q in QS)])
    assert s["regular"]["on"] is False and s["started"]["on"] is False  # talking (presentations), but no call held


def test_listed_under_two_years_uses_quarters_since_listing():
    listed = "2025-09-01"  # eligible: the seasons from Oct 2025 on = Sep 2025 .. Sep 2026 quarters (5)
    s = sig([call(q) for q in QS[:4]], listed=listed)
    assert s["regular"]["on"] is True and "4 of 5 quarters since listing on 1 Sep 2025" in s["regular"]["v"]
    s = sig([call(q) for q in QS[:3]], listed=listed)
    assert s["regular"]["on"] is False  # 60% < 75%
    assert sig([call(QS[0])], listed="2026-08-01")["regular"]["on"] is None  # one quarter since listing: too early to tell


def test_not_enough_history():
    s = sig([call(q) for q in QS[:5]], cover="2025-06-01")  # filings read only from June 2025: 5 of 8 quarters
    assert s["regular"]["on"] is None and s["stopped"]["on"] is None and "not enough history" in s["regular"]["why"]
    assert s["started"]["on"] is False  # first call Nov 2025: over 12 months ago, so not new whatever came before
    s = sig([call(q) for q in QS[:4]], cover="2025-06-01")
    assert s["started"]["on"] is None and "not enough history" in s["started"]["why"]  # first call Feb 2026, 2 years not read
    none = CM.signals([], TODAY, "2026-09-30", "2026-11-05", None, None)
    assert none["regular"]["on"] is None and none["started"]["on"] is None


def test_results_just_filed_are_not_counted_yet():
    rows = [call(q) for q in QS[1:7]]  # calls for Jun 2026 .. Mar 2025 results, none yet for Sep 2026
    s = sig(rows, filed="2026-11-25")  # Sep 2026 results filed 5 days ago: the call may still come
    assert s["quarters"][0]["label"] == "Q1 FY27" and s["stopped"]["on"] is False
    assert sig(rows, filed="2026-11-05")["quarters"][0]["label"] == "Q2 FY27"


# ------------------------------------------------------------------ 2 started talking
def test_started_needs_two_quiet_years_of_history():
    first = [["2026-03-10", "presentation", "Investor Presentation", "https://nsearchives.nseindia.com/corporate/X_p.pdf"]]
    s = sig(first + [call("2026-06-30")])
    assert s["started"]["on"] is True and s["started"]["v"].startswith("First investor presentation filed 10 Mar 2026")
    assert s["started"]["u"].endswith("X_p.pdf")
    assert sig(first, cover="2024-06-01")["started"]["on"] is None  # 2 years before 10 Mar 2026 not read
    assert sig(first, listed="2025-01-15")["started"]["on"] is None  # listed 14 months before: no quiet 2 years possible
    old = sig(first + [["2024-02-01", "transcript", "Transcript", None]])
    assert old["started"]["on"] is False and "since at least 1 Feb 2024" in old["started"]["v"]


# ------------------------------------------------------------------ 3 stopped talking
def test_stopped_after_weak_quarter():
    rows = [call(q) for q in QS[2:7]]  # 5 of the 6 quarters before, none for the last 2 results
    s = sig(rows, pat=-23.4)
    st = s["stopped"]
    assert st["on"] is True and st["down"] is True
    assert st["v"].startswith("No call filed after the last 2 results (Q1 FY27, Q2 FY27), after calls in 5 of the 6 quarters before")
    assert "profit down 23% year on year" in st["v"]
    assert sig(rows, pat=12.0)["stopped"]["down"] is False
    assert s["regular"]["on"] is False  # 5 of 8
    few = sig([call(q) for q in QS[2:5]])  # 3 before: no habit to stop
    assert few["stopped"]["on"] is False and few["stopped"].get("na")
    cont = sig([call(q) for q in QS])
    assert cont["stopped"]["on"] is False and cont["stopped"]["v"].startswith("Calls continue: latest for Q2 FY27")


def test_six_before_and_none_since_is_stopped_not_regular_credit():
    s = sig([call(q) for q in QS[2:]])  # all 6 before, none for the last 2: 6 of 8 but stopped
    assert s["stopped"]["on"] is True and s["regular"]["on"] is True
    mi, _ = FN.comm_items(s, True)
    assert mi[0]["m"] == 2 and mi[1]["m"] == 0  # both shown; scoring adds C10 +5 and C11 -10: net a cut


# ------------------------------------------------------------------ scoring and the flag
def _levels(pts, tier):
    items = [FN.it("G1", "No order", 2, "none filed (24 months)")] + [FN.it(f"C{i + 1}", f"c{i + 1}", 2 if g == w else 1 if g else 0, "x", pts=[g, w])
                                                                       for i, (g, w) in enumerate(pts)]
    got, av = sum(g for g, _ in pts), sum(w for _, w in pts)
    mg = FN._level("mgmt", items, tier, got / av * 100, "why", cov_pct=100)
    dc = FN._level("disc", [FN.it("D1", "Institutional holding", 2, "4.0%"), FN.it("D3", "Volume", 1, "0.9x")], 1, 75.0, "inst")
    return {"mgmt": mg, "disc": dc}


def test_flag_off_changes_no_score_tier_or_text(monkeypatch):
    monkeypatch.setattr(config, "COMM_SIGNALS_SCORE", False)
    s = sig([call(q) for q in QS[2:7]], pat=-30)  # stopped after a weak quarter
    L = _levels([(15, 15), (25, 25), (10, 10), (15, 15), (5, 10)], 1)  # 70 of 75 = 93
    before = copy.deepcopy(L)
    FN.comm_apply(L, s)
    for k in ("mgmt", "disc"):
        assert {x: y for x, y in L[k].items() if x != "items"} == {x: y for x, y in before[k].items() if x != "items"}
        assert L[k]["items"][:len(before[k]["items"])] == before[k]["items"]
    c10, c11 = L["mgmt"]["items"][-2:]
    assert (c10["id"], c11["id"], L["disc"]["items"][-1]["id"]) == ("C10", "C11", "D10")
    assert c11["m"] == 0 and "pts" not in c11 and "information only" in c11["note"]
    assert FN._first(L["mgmt"]["items"], 0) is None  # an info-only caution is not the level's worst item
    full = {k: L[k] for k in ("mgmt", "disc")} | {k: FN._level(k, [], 0) for k in ("surv", "qual", "val", "mom", "out")}
    assert "earnings calls" not in FN.statement("Watchlist", full)


def test_flag_on_regular_adds_points(monkeypatch):
    monkeypatch.setattr(config, "COMM_SIGNALS_SCORE", True)
    L = _levels([(15, 15), (12, 25), (5, 10), (15, 15), (0, 10)], 2)  # 47 of 75 = 62.7 -> tier 3 by score; built as 3
    L["mgmt"]["t"], L["mgmt"]["name"] = 3, "Adequate"
    FN.comm_apply(L, sig([call(q) for q in QS]))
    assert L["mgmt"]["s"] == 65 and L["mgmt"]["t"] == 2 and L["mgmt"]["items"][-2]["pts"] == [5, 5]  # 52 of 80
    assert L["mgmt"]["why"].startswith("Holds earnings calls regularly")


def test_flag_on_caution_moves_one_step_and_never_removes(monkeypatch):
    monkeypatch.setattr(config, "COMM_SIGNALS_SCORE", True)
    stopped = sig([call(q) for q in QS[2:7]], pat=-30)
    L = _levels([(15, 15), (25, 25), (10, 10), (15, 15), (5, 10)], 1)  # 70 of 75 = 93, Exemplary
    FN.comm_apply(L, stopped)
    assert L["mgmt"]["t"] == 2 and L["mgmt"]["s"] == 78 and L["mgmt"]["items"][-1]["pts"] == [0, 15]  # 70 of 90
    assert L["mgmt"]["why"].startswith("Earnings calls not stopped: No call filed after the last 2 results")
    L = _levels([(10, 15), (12, 25), (5, 10), (8, 15), (5, 10)], 3)  # 40 of 75 = 53, Adequate
    FN.comm_apply(L, stopped)
    assert L["mgmt"]["t"] == 3 and not L["mgmt"].get("out")  # 40 of 90 = 44 would be a removal: capped at Adequate
    L = _levels([(10, 15), (12, 25), (5, 10), (8, 15), (5, 10)], 0)  # not scored: unchanged
    FN.comm_apply(L, stopped)
    assert L["mgmt"]["t"] == 0


def test_flag_on_started_joins_discovery_rubric_only_when_met(monkeypatch):
    monkeypatch.setattr(config, "COMM_SIGNALS_SCORE", True)
    first = [["2026-03-10", "presentation", "Investor Presentation", None]]
    L = _levels([(15, 15)], 1)
    FN.comm_apply(L, sig(first))
    assert L["disc"]["s"] == 83 and L["disc"]["t"] == 1  # (2 + 1 + 2) of 6; tier is rule-based and unchanged
    L = _levels([(15, 15)], 1)
    FN.comm_apply(L, sig([call(q) for q in QS]))  # talking for years: D10 mark 1, not scored
    assert L["disc"]["s"] == 75 and L["disc"]["items"][-1]["m"] == 1


def test_summary_counts():
    a = sig([call(q) for q in QS])
    b = sig([call(q) for q in QS[2:7]])
    c = sig([], cover="2025-06-01")
    assert CM.summary({"A": a, "B": b, "C": c}) == {"stocks": 3, "regular": 1, "regular_unknown": 1, "started": 0, "started_unknown": 0,
                                                    "stopped": 1, "stopped_unknown": 1}
