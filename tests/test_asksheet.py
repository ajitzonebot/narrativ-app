"""narrativ/asksheet.py: the phone's numbers sheet for Ask copies the stock pages' figures, column by column."""
import json

from narrativ import asksheet as A


def page(**over):
    det = {"metrics": {"pe": {"v": 22.6, "f": "Market cap ÷ profit (last 4 quarters)"}, "roce_pct": {"v": 19.1},
                       "pb": {"v": 4.0, "nm": True}, "de": 0.0, "roe_pct": {"v": None}},
           "stock": {"hi52": 2990.0, "lo52": 1495.0, "ret_3m": -19.2, "ind_pe": 33.4,
                     "promoter": [{"date": "2026-06-30", "promoter_pct": 70.0}, {"date": "2026-09-30", "promoter_pct": 70.57}],
                     "exchange": {"promoter_chg_qoq": 0.57, "delivery_pct_1m": 43.1}}}
    det.update(over)
    return det


def test_row_copies_page_values_and_leaves_gaps_null():
    sheet = A.build({"CAPLIPOINT.NS": page()}, [{"s": "CAPLIPOINT.NS", "p": 2049.5}], "2026-12-01")
    r = dict(zip(sheet["cols"], sheet["rows"]["CAPLIPOINT.NS"]))
    assert r["pe"] == 22.6 and r["roce"] == 19.1 and r["de"] == 0.0
    assert r["pb"] is None            # not meaningful on the page
    assert r["roe"] is None           # no value on the page
    assert r["hi52"] == 2990.0 and r["ret3m"] == -19.2 and r["ind_pe"] == 33.4
    assert r["prom"] == 70.57 and r["prom_chg"] == 0.57 and r["deliv"] == 43.1   # the latest filing
    assert r["from_hi"] == -31.5 and r["from_lo"] == 37.1                         # today's price against hi52 / lo52
    assert sheet["defs"] == {"pe": "Market cap ÷ profit (last 4 quarters)"}
    assert len(sheet["cols"]) == len(sheet["rows"]["CAPLIPOINT.NS"])


def test_stock_without_any_figure_is_left_out_and_bad_inputs_are_null():
    sheet = A.build({"A.NS": {"metrics": {}, "stock": {}}, "B.NS": page(stock={"hi52": 0, "lo52": None})},
                    [{"s": "B.NS", "p": 10.0}], "2026-12-01")
    assert "A.NS" not in sheet["rows"]
    r = dict(zip(sheet["cols"], sheet["rows"]["B.NS"]))
    assert r["from_hi"] is None and r["from_lo"] is None and r["prom"] is None


def test_write_and_from_files(tmp_path):
    (tmp_path / "fin").mkdir()
    (tmp_path / "fin" / "CAPLIPOINT.NS.json").write_text(json.dumps(page()))
    (tmp_path / "picks.json").write_text(json.dumps({"date": "2026-12-01", "picks": [{"s": "CAPLIPOINT.NS", "p": 2049.5}]}))
    assert A.from_files(tmp_path) == 1
    got = json.loads((tmp_path / "ask_sheet.json").read_text())
    assert got["v"] == 1 and got["date"] == "2026-12-01" and "CAPLIPOINT.NS" in got["rows"]
