"""JSON contract between the pipeline and the Android app (schemas/*.schema.json, scripts/check_contract.py).

The app decodes with ignoreUnknownKeys / coerceInputValues, so a renamed or dropped key shows up there as a silent 0 or
empty value, never as an error. These tests validate today's docs/data files against the schemas and check that the
schemas do catch that class of break (a renamed key, a lakh/crore slip)."""
import copy
import json
import warnings

import pytest

from scripts import check_contract as CC

FIN_SAMPLE = 200  # per per-symbol folder (fin/, charts/, stocks/): all of them take about 18 s; scripts/check_contract.py checks them all


@pytest.fixture(scope="module")
def vs():
    return CC.validators()


def _load(rel):
    return json.loads((CC.DATA / rel).read_text())


def test_schemas_are_valid_draft_2020_12(vs):
    assert set(vs) == set(CC.CONTRACT.values())
    for f in CC.SCHEMAS.glob("*.schema.json"):
        assert f.name in vs, f"{f.name} is not in check_contract.CONTRACT"


@pytest.mark.skipif(__import__("os").environ.get("CONTRACT_REPORT_ONLY") == "1",
                    reason="daily run: contract problems go to health.json, they do not stop the publish")
def test_today_data_meets_contract():
    found = CC.violations(fin_sample=FIN_SAMPLE)
    known = [v for v in found if v["known"]]
    for v in known:
        print(CC.line(v), "--", v["known"])
    seen = {(v["file"], v["path"], v["keyword"]) for v in known}
    for k in set(CC.KNOWN) - seen:
        warnings.warn(f"check_contract.KNOWN entry no longer occurs, remove it: {k}", stacklevel=2)
    new = [CC.line(v) for v in found if not v["known"]]
    assert not new, "\n".join(new[:50])


def _errors(vs, schema, doc):
    return [(e.json_path, e.validator) for e in vs[schema].iter_errors(doc)]


def test_renamed_pick_key_is_caught(vs):
    p = _load("picks.json")
    small = {**p, "picks": copy.deepcopy(p["picks"][:3])}
    assert _errors(vs, "picks.schema.json", small) == []
    small["picks"][0]["prio"] = small["picks"][0].pop("pr")  # the app would show priority 0.0
    assert ("$.picks[0]", "required") in _errors(vs, "picks.schema.json", small)


def test_old_version_is_caught(vs):
    p = _load("picks.json")
    assert ("$.v", "minimum") in _errors(vs, "picks.schema.json", {**p, "picks": p["picks"][:1], "v": 1})


def test_lakh_crore_slip_is_caught(vs):
    p = _load("picks.json")
    big = max(p["picks"], key=lambda x: x["mc"])
    assert ("$.picks[0].mc", "maximum") in _errors(vs, "picks.schema.json", {**p, "picks": [{**big, "mc": big["mc"] * 100}]})
    fins = sorted(CC.DATA.glob("fin/*.json"))
    d = json.loads(fins[0].read_text())
    d["metrics"]["mcap_cr"]["v"] = 1e8  # 1,00,00,000 cr: a lakh figure published as crore
    assert ("$.metrics.mcap_cr.v", "maximum") in _errors(vs, "fin.schema.json", d)


def test_dropped_analyst_mean_is_caught(vs):
    for f in sorted(CC.DATA.glob("fin/*.json")):
        d = json.loads(f.read_text())
        if d.get("analyst"):
            break
    else:
        pytest.skip("no fin file has analyst data")
    del d["analyst"]["mean"]  # Analyst.mean is a non-null Double: the app would show a 0.0 target
    assert ("$.analyst", "required") in _errors(vs, "fin.schema.json", d)


def test_non_primitive_health_source_is_caught(vs):
    h = _load("health.json")
    h["sources"] = {"x": {"stocks": 1, "list": [1]}}
    assert ("$.sources.x.list", "type") in _errors(vs, "health.schema.json", h)


def test_feed_requires_waiting_and_queue_items(vs):
    f = _load("feed.json")
    assert ("$", "required") in _errors(vs, "feed.schema.json", {k: v for k, v in f.items() if k != "waiting"})
    assert ("$.items[0]", "required") in _errors(vs, "feed.schema.json", {**f, "items": [{"symbol": "X"}]})


def _first(d: dict):
    return next(iter(d))


def test_breaks_in_the_other_app_files_are_caught(vs):
    """One break per file of the kind the app would hide (a whole-file decode failure or a silent default)."""
    r = _load("research.json")
    k = _first(r)
    one = {k: {**r[k], "outlook_score": 52.5}}  # Int? in Research: the whole map fails, no research anywhere
    assert [kw for p, kw in _errors(vs, "research.schema.json", one) if p.endswith(".outlook_score")] == ["type"]
    m = _load("memory.json")
    st = {kk: v for kk, v in m["stocks"][0].items() if kk != "symbol"}  # MemStock.symbol has no default
    assert ("$.stocks[0]", "required") in _errors(vs, "memory.schema.json", {**m, "stocks": [st]})
    rot = _load("rotation.json")
    sec = _first(rot["sectors"])
    del rot["sectors"][sec]["ratio"]  # Rot.ratio defaults to 100.0: the point would sit at the centre of the map
    assert [kw for p, kw in _errors(vs, "rotation.schema.json", rot) if p.startswith("$.sectors")] == ["required"]
    ex = _load("extra_prices.json")
    del ex["prices"]["NIFTY 50"]  # the portfolio snapshot records the Nifty close from here
    assert ("$.prices", "required") in _errors(vs, "extra_prices.schema.json", ex)
    ch = json.loads(sorted(CC.DATA.glob("charts/*.json"))[0].read_text())
    ch["c"][0] = None  # List<Double>: the chart fails to decode
    assert ("$.c[0]", "type") in _errors(vs, "charts.schema.json", ch)
    rp = _load("replay.json")
    del rp["variants"]["current rules"]  # HowWeKnowSheet returns early without it
    assert ("$.variants", "required") in _errors(vs, "replay.schema.json", rp)


def test_script_reports_and_exits_zero(capsys):
    assert CC.main(["--fin", "5"]) == 0
    out = capsys.readouterr()
    assert "violation(s)" in out.err


def test_ask_sheet_built_from_pages_meets_its_schema(vs):
    """docs/data/ask_sheet.json (narrativ/asksheet.py) as the daily run writes it, from a few of today's stock pages."""
    from narrativ import asksheet as A
    picks = _load("picks.json")
    fins = sorted((CC.DATA / "fin").glob("*.json"))[:40]
    sheet = A.build({f.stem: json.loads(f.read_text()) for f in fins}, picks["picks"], str(picks.get("date") or ""))
    assert sheet["rows"] and _errors(vs, "ask_sheet.schema.json", sheet) == []
    bad = {**sheet, "rows": {"caplipoint": [1.0]}}  # a key that is no stock code
    assert _errors(vs, "ask_sheet.schema.json", bad)
