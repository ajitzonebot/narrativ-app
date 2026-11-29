from datetime import date, timedelta

from narrativ import shp as SHP

# issue log 79f1edf29c: 'daily run: shp failed' every day for 9 of 2,135 stocks. NSE lists some filings with the placeholder
# link '.../corporate/xbrl/-' (CANBK 31-DEC-2025, as its list read on 29 Nov 2026) and DDEVPLSTIK's 30-SEP-2025 file is a 404.
A = "https://nsearchives.nseindia.in/corporate/xbrl/"
XML = ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:s="x">'
       '<xbrli:context id="c1"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="d">'
       's:ShareholdingOfPromoterAndPromoterGroupMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity></xbrli:context>'
       '<s:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="c1">0.75</s:ShareholdingAsAPercentageOfTotalNumberOfShares>'
       '</xbrli:xbrl>')
QS = ("30-SEP-2026", "30-JUN-2026", "31-MAR-2026", "31-DEC-2025", "30-SEP-2025")


def _rows(sym, links):
    return [{"date": d, "xbrl": u, "pr_and_prgrp": "75", "public_val": "25", "revisedData": "N", "symbol": sym} for d, u in zip(QS, links)]


LISTS = {"CANBK": _rows("CANBK", [A + "C1.xml", A + "C2.xml", A + "C3.xml", A + "-", A + "C5.xml"]),
         "DDEVPLSTIK": _rows("DDEVPLSTIK", [A + "D1.xml", A + "D2.xml", A + "D3.xml", A + "D4.xml", A + "D5_404.xml"])}


class FakeNS:
    def __init__(self, dead=("404",)):
        self.calls, self.dead = [], dead

    def get(self, url, params=None, as_json=True):
        self.calls.append(url)
        if url == SHP.MASTER:
            return LISTS.get((params or {}).get("symbol")) if "symbol" in (params or {}) else []
        return None if any(x in url for x in self.dead) else XML


def test_placeholder_links_skipped_and_dead_files_retried_weekly(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(SHP, "STORE", tmp_path / "shp.json")
    ns = FakeNS()
    monkeypatch.setattr(SHP, "NSESession", lambda: ns)
    today = date(2026, 11, 29)
    st = SHP.refresh(["CANBK.NS", "DDEVPLSTIK.NS"], today)
    out = capsys.readouterr().out
    assert A + "-" not in ns.calls  # no request for the placeholder
    assert "failed" not in out and "xbrl not fetched: DDEVPLSTIK.NS" in out
    assert "'complete': 1" in out and "'some quarters unread': 1" in out
    assert sorted(st["CANBK.NS"]["q"]) == ["2025-09-30", "2026-03-31", "2026-06-30", "2026-09-30"]
    assert SHP.stats(st, "CANBK.NS")["promoter"] == 75.0
    assert st["DDEVPLSTIK.NS"]["q"]["2025-09-30"] == {"error": "not fetched", "tried": "2026-11-29"}
    ns.calls.clear()
    SHP.refresh(["CANBK.NS", "DDEVPLSTIK.NS"], today + timedelta(days=1))
    assert not [u for u in ns.calls if u != SHP.MASTER]  # the dead file waits a week
    SHP.refresh(["CANBK.NS", "DDEVPLSTIK.NS"], today + timedelta(days=SHP.RETRY_EVERY))
    assert A + "D5_404.xml" in ns.calls


def test_market_wide_placeholder_does_not_drop_a_parsed_quarter():
    st = {"CANBK.NS": {"q": {"2025-12-31": {"promoter": 62.9}},
                       "master": [{"date": "2025-12-31", "xbrl": A + "C4.xml"}]}}
    rows = [{"symbol": "CANBK", "date": "31-DEC-2025", "xbrl": A + "-", "revisedData": "Revised"}]
    ns = type("NS", (), {"get": lambda self, *a, **k: rows})()
    fresh = SHP._market_wide(ns, st, {"CANBK.NS"}, date(2026, 11, 29), {})
    assert fresh == set() and st["CANBK.NS"]["q"] == {"2025-12-31": {"promoter": 62.9}}
    assert SHP._xbrl(A + "-") is None and SHP._xbrl(A + "C4.xml") == A + "C4.xml" and SHP._xbrl(None) is None


def test_most_requests_failing_is_a_stage_failure(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(SHP, "STORE", tmp_path / "shp.json")
    monkeypatch.setattr(SHP, "NSESession", lambda: FakeNS(dead=(".xml",)))
    syms = [f"S{i}.NS" for i in range(4)]
    for s in syms:
        LISTS[s[:-3]] = _rows(s[:-3], [A + f"{s}{q}.xml" for q in range(5)])
    try:
        SHP.refresh(syms, date(2026, 11, 29))
    finally:
        for s in syms:
            LISTS.pop(s[:-3])
    assert "[shp] failed: 20 of 24" in capsys.readouterr().out
