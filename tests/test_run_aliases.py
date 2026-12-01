"""Modules are imported under short aliases (often inside run.py's main()); one alias bound to two modules in the same file
breaks whatever ran after the second import (1 Dec 2026: run.py's `pblane as PF` hid `portfolio as PF` and the daily run
failed on PF.top10)."""
import ast
from collections import defaultdict
from pathlib import Path

import pytest

FILES = [Path("run.py"), *sorted(Path("narrativ").glob("*.py"))]


@pytest.mark.parametrize("path", FILES, ids=str)
def test_each_import_alias_names_one_module(path):
    seen = defaultdict(set)
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            base = (node.module or "narrativ").removeprefix("narrativ.") if isinstance(node, ast.ImportFrom) else None
            for a in node.names:
                if a.asname:
                    name = f"{base}.{a.name}" if base and base != "narrativ" else a.name
                    seen[a.asname].add(name)
    clash = {k: sorted(v) for k, v in seen.items() if len(v) > 1}
    assert not clash, clash
