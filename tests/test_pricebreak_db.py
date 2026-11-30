"""Why the price is down reaches D1 (owner, 30 Nov 2026: "hope all these data gets stored in the DB"): the PB item with its
class, parts of the fall and evidence travels in stock_detail.detail (levels with items), Claude's verified price_break in
research.thesis, the same way every level item and research field does."""
import json

from test_dbsync_skip import cf, run, universe  # noqa: F401  (cf is the fake D1 / R2 fixture)

from narrativ import funnel as FN
from narrativ import pricebreak as PB
from narrativ import verify


def test_price_break_item_and_research_are_written_to_d1(cf, monkeypatch):  # noqa: F811
    s0i, picks, details = universe()
    res = {"cls": "company-specific: weak results", "cause": "results", "window": ["2026-03-12", "2026-11-27"], "broken": ["35% below its 52-week high"],
           "parts": {"stock": -35.0, "industry": -5.0, "nifty50": -6.0, "typical": -8.0, "market": -8.0, "specific": -30.0, "peers": 14},
           "evidence": [{"kind": "results", "date": "2026-11-12", "text": "Q2 FY27 profit down 40% year on year (results 12 Nov 2026)"}],
           "line": "Company-specific, weak results: down 35% since its 52-week high close (12 Mar 2026)."}
    L = {"mom": FN._level("mom", [FN.it("P1", "Price stage", 0, "Downtrend")], 4, 30)}
    PB.apply(L, res)
    details["S1.NS"] = FN.clean({"levels": L, "decision": "Hold"})
    raw = {"S1.NS": {"updated": "2026-11-28", "thesis": "t",
                     "price_break": {"date": "2026-11-28", "cause": "real problem", "why": "lost its largest customer", "quote": "q", "source": "https://s"}}}
    monkeypatch.setattr(verify, "check", lambda it, keys: None)  # no network: the quote check is tested in test_pricebreak.py
    theses, _ = verify.verify_all(raw)
    assert theses["S1.NS"]["price_break"]["cause"] == "real problem"
    run("2026-11-28", s0i, picks, details, theses=theses)
    sent = " ".join(s for s, _ in cf.sql if s.startswith("INSERT INTO stock_detail "))
    params = json.dumps([p for s, p in cf.sql if s.startswith(("INSERT INTO stock_detail ", "INSERT INTO research "))])
    blob = sent + params
    for x in ('"id":"PB"', '"cls":"company-specific: weak results"', '"specific":-30.0', "Q2 FY27 profit down 40%"):
        assert x in blob.replace(" ", "").replace("\\", "") or x in blob, x
    rs = " ".join(s for s, _ in cf.sql if s.startswith("INSERT INTO research ")) + json.dumps([p for s, p in cf.sql if s.startswith("INSERT INTO research ")])
    assert "price_break" in rs and "lost its largest customer" in rs
