"""No dead code in the pipeline: vulture at 80% confidence (unreachable branches, unused variables and parameters) finds nothing."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_vulture_finds_no_dead_code():
    pytest.importorskip("vulture")
    r = subprocess.run([sys.executable, "-m", "vulture", "narrativ", "run.py", "--min-confidence", "80"],
                       cwd=ROOT, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and not r.stdout.strip(), r.stdout + r.stderr
