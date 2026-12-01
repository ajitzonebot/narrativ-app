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


def test_checkout_with_a_key_before_with_gets_one_with_block():  # packs.yml, 1 Dec 2026
    import importlib.util
    spec = importlib.util.spec_from_file_location("pw", ".github/mirror/public_workflows.py")
    pw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pw)
    src = ["    steps:\n", "      - uses: actions/checkout@v5\n", "        if: x\n", "        with:\n", "          ref: main\n",
           "      - run: echo\n"]
    out = "".join(pw.checkout(src))
    assert out.count("with:") == 1 and "ref: main" in out and "repository: ajitzonebot/Narrativ" in out and "if: x" in out


def test_generated_workflows_have_no_duplicate_keys():  # GitHub refuses a workflow with a key twice in a mapping
    import glob

    import yaml

    class Strict(yaml.SafeLoader):
        pass

    def mapping(loader, node, deep=False):
        keys = [loader.construct_object(k, deep=deep) for k, _ in node.value]
        dup = sorted({str(k) for k in keys if keys.count(k) > 1})
        assert not dup, f"duplicate keys {dup} at line {node.start_mark.line + 1}"
        return loader.construct_mapping(node, deep)
    Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    files = sorted(glob.glob("public-workflows/.github/workflows/*.yml"))
    assert files
    for f in files:
        with open(f) as fh:
            yaml.load(fh, Loader=Strict)  # noqa: S506 - SafeLoader subclass
