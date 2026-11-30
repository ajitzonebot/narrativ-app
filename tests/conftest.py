import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _no_stage_env(monkeypatch):
    """Tests never read the live data-branch settings: every job gets DATA_STAGE and APP_REF from the Actions variables
    (public_workflows.py), and APP_REF=data (stage 2, 30 Nov 2026) made 9 appsync tests fail and stopped the daily run.
    A test that needs one sets it itself."""
    monkeypatch.delenv("APP_REF", raising=False)
    monkeypatch.delenv("DATA_STAGE", raising=False)


@pytest.fixture(autouse=True)
def _sameday_isolated(monkeypatch, tmp_path):
    """Same-day reuse (narrativ/sameday.py) keeps stamps under data/source_cache/fresh and warm-up cookies in memory: each
    test starts with none, so no test reuses a copy from a real run or another test."""
    from narrativ import filings, sameday
    monkeypatch.setattr(sameday, "DIR", tmp_path / "sameday_fresh")
    monkeypatch.delenv("NARRATIV_FRESH", raising=False)
    filings._warm_jar.clear()
    yield
    filings._warm_jar.clear()
