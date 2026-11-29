"""The public repo runs public-workflows/.github/workflows/, generated from .github/workflow-src/ (the mirror copies the
generated set). A source change without regenerating never reaches the runs: on 29 Nov 2026 the republish duplicate guard
(28 Nov), daily.yml's CONTRACT_REPORT_ONLY and tests.yml's pip-audit step were all stale. Regenerate with
    python3 .github/mirror/public_workflows.py public-workflows/.github/workflows"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_public_workflows_are_generated_from_the_sources():
    r = subprocess.run([sys.executable, str(ROOT / ".github/mirror/public_workflows.py"), "--check",
                        str(ROOT / "public-workflows/.github/workflows")], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
