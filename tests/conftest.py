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
