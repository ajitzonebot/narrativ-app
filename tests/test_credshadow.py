"""Shadow Credibility score (narrativ/credshadow.py; owner, 30 Nov 2026): each part, the reweighting, unverified grades
ignored, dilution not penalised with good returns, the live margin-of-safety step replayed, and nothing live changes."""
import copy
import json
import re
from datetime import date
from pathlib import Path

from narrativ import credshadow as CS
from narrativ import funnel as FN
from narrativ.ledger import item_id

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 11, 30)
CR = 1e7


def P(pid, status, when="2026-10-01", text="Revenue growth of 20% in FY27"):
    return {"id": pid, "promise": text, "made_on": "2026-05-01", "status": status, "quote": "q", "source": "s",
            "updates": [{"date": when, "type": "actual", "text": "t"}]}


def D(text, status, when="2026-10-15", due="2026-09-30"):
    return {"kind": "capacity", "text": text, "due": due, "outcome": {"status": status, "date": when, "text": "t"}}


# ---------------------------------------------------------------- promise delivery
def test_promises_and_graded_targets_count_unverified_does_not():
    th = {"promises": [P("a", "delivered"), P("b", "missed"), P("c", "unverified"), P("d", "pending")],
          "drivers": [D("New plant commissioned", "beat"), D("Second line", "unverified"), {"text": "Not due yet", "due": "2027-06-30"}]}
    xs = CS.promise_items("X.NS", th, TODAY, {})
    assert sorted(x["status"] for x in xs) == ["beat", "delivered", "missed"]
    part = CS.promise_part("X.NS", th, TODAY, {})
    # revenue promises weigh 1.0 (class, size unknown), the capacity target 0.5: (1 + 0 + 0.5) / 2.5
    assert part["score"] == 60 and part["n"] == 3 and "1 target" in part["why"]


def test_unverified_grades_alone_leave_the_part_not_known():
    th = {"promises": [P("a", "delivered"), P("b", "unverified")], "drivers": [D("Plant", "unverified")]}
    part = CS.promise_part("X.NS", th, TODAY, {})
    assert part["score"] is None and part["why"].startswith("not known: 1 graded")


def test_size_from_the_ledger_and_recency_weight():
    th = {"promises": [P("a", "delivered"), P("b", "missed")]}
    small = {item_id("X.NS", "promise", ["a"]): 0, item_id("X.NS", "promise", ["b"]): 1}
    assert CS.promise_part("X.NS", th, TODAY, small)["score"] == 33  # 0.5 kept of 1.5
    th = {"promises": [P("a", "delivered", when="2025-06-01"), P("b", "missed")]}  # the kept one settled over a year ago
    part = CS.promise_part("X.NS", th, TODAY, {})
    assert part["score"] == 33 and "half weight" in part["why"]
    d = D("Plant commissioned", "delivered", due="2026-03-31")
    th = {"drivers": [d, D("Line two", "partly")]}
    mat = {item_id("X.NS", "claude", [d["text"], d["due"]]): 1}
    assert CS.promise_part("X.NS", th, TODAY, mat)["score"] == 83  # (1 x 1 + 0.5 x 0.5) / 1.5


def test_live_credibility_w_unchanged_and_same_when_nothing_is_sized():
    th = {"promises": [P("a", "delivered"), P("b", "partly"), P("c", "missed", text="Commission the new plant")]}
    live = FN.credibility_w(th, TODAY)
    assert CS.promise_part("X.NS", th, TODAY, {})["score"] == live["pct"]  # no ledger size: the live class weights


# ---------------------------------------------------------------- effective use of cash
def fin(years: dict) -> dict:
    """Full-year filings (31 March): {fy: (revenue, expenses, depreciation, profit, equity, debt, shares)} in crore / count."""
    q = {}
    for y, (rev, exp, dep, pat, eq, debt, sh) in years.items():
        blk = {"rev": rev * CR, "exp": exp * CR, "dep": dep * CR, "fin": 0.0, "pat": pat * CR, "pat_owners": pat * CR, "fv": 10.0}
        q[f"{y}-03-31"] = {"Standalone": {"q": dict(blk), "ytd": dict(blk), "bs": {"equity": eq * CR, "borr_ncur": debt * CR},
                                          "shares": sh, "filed": f"{y}-05-20"}}
    return {"quarters": q}


GOOD = fin({2023: (1000, 800, 50, 100, 1000, 0, 1e8), 2024: (1200, 950, 55, 140, 1100, 0, 1e8),
            2025: (1400, 1100, 60, 180, 1300, 0, 1e8), 2026: (1700, 1300, 70, 250, 1500, 0, 1.2e8)})
WEAK = fin({2023: (1000, 800, 50, 100, 1000, 0, 1e8), 2024: (1050, 850, 55, 100, 1300, 0, 1e8),
            2025: (1080, 870, 60, 100, 1700, 0, 1e8), 2026: (1100, 820, 70, 100, 2000, 0, 1.2e8)})


def test_incremental_return_on_new_capital():
    cr = CS.capital_returns(GOOD, lender=False)
    assert (cr["y0"], cr["y1"]) == (2023, 2026)
    assert round(cr["inc_roce"], 1) == 40.0  # EBIT 200 -> 400 on capital employed 1,000 -> 1,500
    assert round(cr["shares_chg"], 1) == 20.0
    assert round(CS.capital_returns(WEAK, lender=False)["inc_roce"], 1) == 8.0  # EBIT 200 -> 280 on 1,000 -> 2,000


def test_dilution_not_penalised_when_the_new_capital_earns_well():
    part = CS.cash_part({"dilution_3y_pct": {"v": 20.0}}, GOOD, lender=False)
    assert part["score"] == 100 and "not penalised" in part["why"]


def test_dilution_penalised_only_with_weak_returns():
    no_dil = CS.cash_part({"dilution_3y_pct": {"v": 0.0}}, WEAK, lender=False)
    dil = CS.cash_part({"dilution_3y_pct": {"v": 8.0}}, WEAK, lender=False)
    assert (no_dil["score"], dil["score"]) == (33, 23) and "weak return (below 12%): -10" in dil["why"]
    fy = CS.cash_part({}, WEAK, lender=False)  # no C2 figure: the full-year share counts (+20%)
    assert fy["score"] == 0 and "FY23-FY26 share count" in fy["why"]
    ok = CS.cash_part({"dilution_3y_pct": {"v": 0.0}, "roce_pct": {"v": 8.0}}, None, lender=False)  # no full years: TTM ROCE
    hit = CS.cash_part({"dilution_3y_pct": {"v": 20.0}, "roce_pct": {"v": 8.0}}, None, lender=False)
    assert ok["score"] == 33 and hit["score"] == 0 and "-34" in hit["why"] and "last 4 quarters" in ok["why"]


def test_cash_conversion_counts_a_quarter_and_no_data_is_not_known():
    part = CS.cash_part({"roce_pct": {"v": 20.0}, "cfo_to_ebitda_pct": {"v": 30.0}}, None, lender=False)
    assert part["score"] == 60  # 0.75 x 80 + 0.25 x 0
    assert CS.cash_part({}, None, lender=False)["score"] is None
    assert CS.cash_part({}, None, lender=False)["why"].startswith("not known")


def test_lenders_use_roe_and_book_value_per_share():
    part = CS.cash_part({"roe_pct": {"v": 20.0}, "roce_pct": {"v": 99.0}}, GOOD, lender=True)
    assert part["lender"] and "ROE 20.0%" in part["why"] and "book value per share" in part["why"] and "ROCE" not in part["why"]
    assert CS.cash_part({"roe_pct": {"v": 20.0}}, None, lender=True)["score"] == 80


# ---------------------------------------------------------------- skin in the game
def mgmt(prom=(55.0,) * 8, nse=None, Mx=None):
    hist = [{"promoter_pct": p} for p in prom]
    return FN.management(Mx or {"dilution_3y_pct": {"v": 0.0}}, hist, {}, False, None, nse)["items"]


NSE = {"cf": {"pit_ok": True, "prom_buy": 2.5, "prom_sell": 0.5, "prom_trades": 3}, "shp": {"pledge": 0.0}, "shp_ok": True}


def test_skin_reads_the_management_inputs():
    x = CS.skin_inputs(mgmt(nse=NSE))
    assert x["holding"] == 55.0 and x["change"] == 0.0 and (x["buy"], x["sell"], x["trades"]) == (2.5, 0.5, 3) and x["pledge"] == 0.0
    assert CS.skin_part(mgmt(nse=NSE))["score"] == 100
    sell = {"cf": {"pit_ok": True, "prom_buy": 0.0, "prom_sell": 4.0, "prom_trades": 2}, "shp": {"pledge": 12.5}, "shp_ok": True}
    part = CS.skin_part(mgmt(prom=(60, 60, 59, 58, 57, 56, 55, 52), nse=sell))
    # holding 52% 40 + stake -8 pts 0 + net selling 0 + pledge 12.5% 0 = 40 of 100
    assert part["score"] == 40 and "12.5% of promoter shares pledged" in part["why"]


def test_skin_parts_without_data_drop_out():
    part = CS.skin_part(mgmt(prom=(30.0, 30.0)))  # no insider or pledge data, 2 quarters (no C2 change); G5 gives the change
    # holding 30% 20 of 40 + G5 stake unchanged 20 of 20 = 40 of 60
    assert part["score"] == 67 and "in 12 months" in part["why"] and "(insider trades, pledge not filed)" in part["why"]


def test_no_promoter_group_leaves_the_part_out_and_reweights():
    items = mgmt(prom=(0.0, 0.0, 0.0, 0.0))
    part = CS.skin_part(items)
    assert part["score"] is None and part.get("no_promoter")
    parts = {"promise": {"score": 80}, "cash": {"score": 50}, "skin": part}
    assert CS.combine(parts) == (67, 2)  # (40 x 80 + 30 x 50) / 70
    assert CS.combine({"promise": {"score": None}, "cash": {"score": 50}, "skin": {"score": None}}) == (50, 1)
    assert CS.combine({k: {"score": None} for k in CS.PARTS}) == (None, 0)
    assert CS.combine({"promise": {"score": 100}, "cash": {"score": 0}, "skin": {"score": 50}}) == (55, 3)


# ---------------------------------------------------------------- the live margin-of-safety step
def _L(stage="Stage 2", val_t=2):
    L = {k: {"t": 2, "name": "x", "items": []} for k in FN.LEVELS}
    L["mom"] = {"t": 2, "name": "x", "items": [{"id": "P1", "v": stage}]}
    L["val"]["t"] = val_t
    L["out"]["triggers"] = [{"id": "T2", "n": "Results beat"}]
    return L


def test_mos_check_replays_the_decision():
    th = {"drivers": [{"kind": "order", "text": "Order win"}, {"kind": "order", "text": "Second order"}],
          "scan": {"scenarios": [{"name": "Base", "price": 100}]}}
    for price in (59, 70, 79, 81, 89, 95):
        for prom in ([], [P("a", "delivered"), P("b", "missed")], [P("a", "delivered"), P("b", "delivered")]):
            t = th | {"promises": prom}
            d = FN.decision(_L(), None, t, t["scan"], None, price, None, today=TODAY)
            fails = "Price does not leave the margin of safety this track record needs" in d["why"]
            cp = (FN.credibility_w(t, TODAY) or {}).get("pct")
            assert CS.reached_mos(d)
            assert CS.mos_check(cp, price, 100, 2) == (not fails), (price, cp, d["why"])
    assert CS.need_of(None) == FN.MOS_UNKNOWN and CS.need_of(34) is None and CS.need_of(35) == 0.60 and CS.need_of(90) == 0.90
    assert CS.mos_check(40, None, None, 3) is False and CS.mos_check(None, None, None, 3) and CS.mos_check(60, None, None, 3)


def test_label_change():
    hold = {"d": "Hold", "why": ["Price ₹81 = 0.81× base case ₹100 (needs ≤ 0.80× at this credibility)",
                                 "Price does not leave the margin of safety this track record needs"]}
    assert CS.label_change(hold, False, True, (1, 3)) == "Hold to Buy candidate"
    assert CS.label_change(hold, False, True, (4, 3)) is None
    assert CS.label_change(hold | {"why": hold["why"] + ["Price trend: Downtrend"]}, False, True, (1, 1)) is None
    cand = {"d": "Hold", "candidate": "Buy", "why": ["Price ₹70 = 0.70× base case ₹100"]}
    assert CS.label_change(cand, True, False, (1, 1)) == "Buy to Hold"
    assert CS.label_change({"d": "Hold", "why": ["Integrity open: no buy until research confirms or clears it"]}, True, False, (1, 1)) is None
    assert CS.label_change(hold, None, None, (1, 1)) is None


# ---------------------------------------------------------------- the step: files, fail-soft, nothing live changes
def _inputs():
    th = {"drivers": [{"kind": "order", "text": "Order win"}, {"kind": "order", "text": "Second order"}],
          "promises": [P("a", "delivered"), P("b", "missed")], "scan": {"scenarios": [{"name": "Base", "price": 100}]}}
    out = {}
    for i, (price, f, prom) in enumerate([(85, GOOD, (55.0,) * 8), (78, WEAK, (30.0, 30.0)), (70, None, (0.0,) * 4)]):
        L = _L()
        L["mgmt"]["items"] = mgmt(prom=prom, nse=NSE if i == 0 else None, Mx={"dilution_3y_pct": {"v": 15.0}})
        out[f"S{i}.NS"] = {"th": th, "Mx": {"dilution_3y_pct": {"v": 15.0}, "roce_pct": {"v": 9.0}}, "fin": f, "lender": False,
                           "L": L, "price": price}
    return out


def _decide(x):
    return FN.decision(x["L"], None, x["th"], x["th"]["scan"], None, x["price"], None, today=TODAY)


def test_step_changes_nothing_live(tmp_path):
    src = _inputs()
    before = {s: _decide(x) for s, x in src.items()}
    cs_in = {s: {"th": x["th"], "Mx": x["Mx"], "fin": x["fin"], "lender": x["lender"], "mgmt_items": x["L"]["mgmt"]["items"],
                 "dec": before[s], "price": x["price"], "val_t": x["L"]["val"]["t"], "tiers": (2, 2)} for s, x in src.items()}
    frozen, frozen_dec = copy.deepcopy(src), copy.deepcopy(before)
    msg = CS.step(cs_in, {}, TODAY, "a test", tmp_path / "c.jsonl", tmp_path / "c.md")
    assert msg.startswith("3 stocks, 3 with a score")
    assert src == frozen and before == frozen_dec  # inputs and live decisions untouched
    assert {s: _decide(x) for s, x in src.items()} == before  # the same decisions with the step on and off
    rec = json.loads((tmp_path / "c.jsonl").read_text().splitlines()[0])
    assert rec["date"] == "2026-11-30" and rec["cols"] == CS.COLS and len(rec["stocks"]) == 3
    assert all(len(v) == len(CS.COLS) for v in rec["stocks"].values())
    assert "# Credibility shadow test, 2026-11-30" in (tmp_path / "c.md").read_text()


def test_one_line_per_date_and_a_bad_stock_is_counted(tmp_path):
    f, out = tmp_path / "c.jsonl", tmp_path / "c.md"
    CS.step({"A.NS": {"Mx": {"roce_pct": {"v": 15.0}}}}, {}, TODAY, "t", f, out)
    msg = CS.step({"A.NS": {"Mx": {"roce_pct": {"v": 15.0}}}, "B.NS": {"Mx": "broken"}}, {}, TODAY, "t", f, out)
    assert "1 failed (first: B.NS" in msg
    CS.step({"A.NS": {"Mx": {"roce_pct": {"v": 15.0}}}}, {}, date(2026, 12, 1), "t", f, out)
    assert [json.loads(x)["date"] for x in f.read_text().splitlines()] == ["2026-11-30", "2026-12-01"]


def test_nothing_live_reads_the_shadow():
    users = [p for p in (ROOT / "narrativ").glob("*.py") if p.name != "credshadow.py"
             and re.search(r"credshadow|credibility_shadow", p.read_text())]
    assert users == []
    for d in ("worker", "android", "scripts"):
        hits = [p for p in (ROOT / d).rglob("*") if p.is_file() and p.suffix in (".py", ".js", ".ts", ".kt", ".sh")
                and "credibility_shadow" in p.read_text(errors="ignore")]
        assert hits == [], d
    run = (ROOT / "run.py").read_text()
    i = run.index("from narrativ import credshadow")
    assert run.rfind("try:", 0, i) > run.rfind("\n    H.mark(", 0, i)  # inside its own fail-soft block
    assert "except Exception as e:  # noqa: BLE001\n            print(f\"[credibility shadow] failed" in run
