"""Issue log 45864bfc2f (30 Nov 2026): verify --only failed on older reviews' synthesis points whose dossier figures moved
after they were written (REPCOHOME pb 0.5 -> 0.6, EVEREADY rev_cagr_3y_pct 23.6 -> 3.1). Drift is reported as stale, not a
failure; a wrong figure in a point being written is still rejected."""
import json

import pytest

from narrativ import verify as V

DOS_NOW = {"metrics": {"pat_yoy_pct": {"v": 8.6}, "roe_pct": {"v": 12.6}, "rev_cagr_3y_pct": {"v": 3.1}}}
POINT = {"kind": "growth", "text": "Profit grew 8.6% with ROE 12.6% and a 23.6% three-year revenue CAGR",
         "facts": [{"path": "metrics.pat_yoy_pct.v", "value": 8.6}, {"path": "metrics.roe_pct.v", "value": 12.6},
                   {"path": "metrics.rev_cagr_3y_pct.v", "value": 23.6}]}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(V, "RESEARCH_FILE", tmp_path / "research.json")
    monkeypatch.setattr(V, "PICKS_FILE", tmp_path / "picks.json")
    monkeypatch.setattr(V, "_dossier", lambda s: DOS_NOW)
    (tmp_path / "picks.json").write_text(json.dumps({"date": "2026-11-30"}))

    def publish(points):
        (tmp_path / "research.json").write_text(json.dumps({"R.NS": {"synthesis": {"date": "2026-11-17", "points": points}}}))
    publish([])
    return publish


def _run(date_, points):
    out, rep = V.verify_all({"R.NS": {"synthesis": {"date": date_, "one_line": "x", "points": points}}})
    return out["R.NS"].get("synthesis"), rep["R.NS"]


def test_wrong_figure_rejected_when_written(env):
    # written today against the latest dossier (data date 30 Nov): the exact check, as before
    for d in ("2026-12-01", "2026-11-30"):
        sy, rep = _run(d, [POINT])
        assert sy is None and "stale" not in rep
        assert rep["rejected"] == [{"id": "synthesis 0", "field": "facts/text",
                                    "reason": "metrics.rev_cagr_3y_pct.v is 3.1 in the dossier, not 23.6"}]


def test_right_figure_passes_when_written(env):
    ok = {**POINT, "text": "Profit grew 8.6% with ROE 12.6% and a 3.1% three-year revenue CAGR",
          "facts": POINT["facts"][:2] + [{"path": "metrics.rev_cagr_3y_pct.v", "value": 3.1}]}
    sy, rep = _run("2026-12-01", [ok])
    assert rep["rejected"] == [] and "stale" not in rep and sy["points"][0].get("stale_since") is None


def test_published_point_that_drifted_is_stale_not_failed(env):
    env([{k: POINT[k] for k in ("kind", "text", "facts")} | {"quote": None, "source": None}])  # verified when written
    sy, rep = _run("2026-11-17", [POINT])
    assert rep["rejected"] == []
    assert rep["stale"][0]["id"] == "synthesis 0" and rep["stale"][0]["published"] is True
    assert rep["stale"][0]["reason"].startswith("stale since 2026-11-17: metrics.rev_cagr_3y_pct.v is 3.1 in the dossier")
    assert sy["points"][0]["stale_since"] == "2026-11-17"
    # published as verified before: drift stays drift whatever the synthesis date (it was checked when written)
    sy, rep = _run("2026-12-01", [POINT])
    assert rep["rejected"] == [] and sy["points"][0]["stale_since"] == "2026-12-01"


def test_old_unpublished_point_is_stale_but_withheld(env):
    # older than the dossier, never published as verified (already dropped by an earlier run): reported, not published
    sy, rep = _run("2026-11-17", [POINT])
    assert rep["rejected"] == [] and rep["stale"][0]["published"] is False
    assert sy is None


def test_changed_point_gets_the_exact_check(env):
    env([{k: POINT[k] for k in ("kind", "text", "facts")}])
    new = {**POINT, "text": POINT["text"] + " (rewritten)"}  # not the published point: written now
    sy, rep = _run("2026-12-01", [new])
    assert sy is None and "not 23.6" in rep["rejected"][0]["reason"] and "stale" not in rep


def test_other_checks_still_fail_an_old_point(env):
    env([{k: POINT[k] for k in ("kind", "text", "facts")}])
    bad_path = {**POINT, "facts": POINT["facts"][:2] + [{"path": "metrics.nope.v", "value": 1}]}
    sy, rep = _run("2026-11-17", [bad_path])
    assert sy is None and rep["rejected"][0]["reason"] == "path not in dossier: metrics.nope.v"
    uncited = {**POINT, "text": POINT["text"] + " and 99% more"}
    sy, rep = _run("2026-11-17", [uncited])
    assert sy is None and "['99']" in rep["rejected"][0]["reason"]


def test_check_point_keeps_exact_default():
    assert "not 23.6" in V._check_point(POINT, DOS_NOW)
    moved: list = []
    assert V._check_point(POINT, DOS_NOW, moved) is None and moved == ["metrics.rev_cagr_3y_pct.v is 3.1 in the dossier, not 23.6"]
