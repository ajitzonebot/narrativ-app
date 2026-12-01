"""JSON contract between the pipeline and the Android app: the docs/data files the app reads, validated against
schemas/*.schema.json (JSON Schema draft 2020-12).

The app decodes with ignoreUnknownKeys / coerceInputValues / explicitNulls = false, so a key the pipeline renames or drops
is not an error there: the app silently shows the Kotlin default (0, "", empty). The schemas list, per file, the keys the
app's models declare that the data always has (`required`), their types, and value ranges where they are certain
(percentages 0..100, prices > 0, crore figures not absurd), so that class of break shows up here instead.

Report only: prints one line per violation and exits 0.

    python3 scripts/check_contract.py            # every file of the per-symbol folders (fin/, charts/, stocks/)
    python3 scripts/check_contract.py --fin 200  # a sample of 200 files from each per-symbol folder
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas"
DATA = ROOT / "docs" / "data"

# data file (glob under docs/data) -> schema file under schemas/: every docs/data file the app reads (Repo get / cacheFirst
# in android/app/src/main). The app also reads docs/app/version.json (VersionInfo), which is outside docs/data.
CONTRACT = {
    "picks.json": "picks.schema.json",
    "feed.json": "feed.schema.json",
    "queue.json": "queue.schema.json",
    "health.json": "health.schema.json",
    "calls.json": "calls.schema.json",
    "research_done.json": "research_done.schema.json",
    "fin/*.json": "fin.schema.json",
    "charts/*.json": "charts.schema.json",
    "stocks/*.json": "stocks.schema.json",
    "research.json": "research.schema.json",
    "memory.json": "memory.schema.json",
    "rotation.json": "rotation.schema.json",
    "replay.json": "replay.schema.json",
    "ipo_today.json": "ipo_today.schema.json",
    "data_issues.json": "data_issues.schema.json",
    "schedule.json": "schedule.schema.json",
    "runs.json": "runs.schema.json",
    "holidays.json": "holidays.schema.json",
    "extra_prices.json": "extra_prices.schema.json",
    "industry_reasons.json": "industry_reasons.schema.json",
    "industry_packs.json": "industry_packs.schema.json",
    "ask_sheet.json": "ask_sheet.schema.json",
}

# Files the app reads that may be absent: checked when present (the app handles a missing one) -> why.
OPTIONAL = {
    "ask_sheet.json": "new on 1 Dec 2026 (narrativ/asksheet.py): written by the daily run from then on; until its first run Ask "
                      "says the figures have not loaded",
}

# Violations in the published data that are known and reported (not hidden): (file, JSON path, failed keyword) -> why.
KNOWN: dict = {  # (file, json path, keyword) -> why it is tolerated for now
    ("data_issues.json", "$.issues.a2cfc8553f", "required"):
        "status fixed carries fixed_on, not corrected_on (narrativ/issues.py); the app reads only corrected_on, so it shows 'Fixed' with no day",
    ("data_issues.json", "$.issues['9bcb6af308']", "required"):
        "status fixed carries fixed_on, not corrected_on (narrativ/issues.py); the app reads only corrected_on, so it shows 'Fixed' with no day",
    ("ipo_today.json", "$.upcoming[5].price_high", "exclusiveMinimum"):
        "Encube Ethicals: issuePrice not set yet is written as 0.0, not null (narrativ/ipo.py); price_low is null, so no screen shows it",
}

MAX_MSG = 160


def registry() -> Registry:
    """Every schema under its $id, so feed.schema.json can refer to queue.schema.json."""
    reg = Registry()
    for f in sorted(SCHEMAS.glob("*.schema.json")):
        s = json.loads(f.read_text())
        reg = reg.with_resource(s["$id"], Resource.from_contents(s))
    return reg


def validators() -> dict[str, Draft202012Validator]:
    reg = registry()
    out = {}
    for name in sorted(set(CONTRACT.values())):
        s = json.loads((SCHEMAS / name).read_text())
        Draft202012Validator.check_schema(s)
        out[name] = Draft202012Validator(s, registry=reg)
    return out


def files(pattern: str, fin_sample: int | None = None, seed: int = 0) -> list[Path]:
    fs = sorted(DATA.glob(pattern))
    if fin_sample and len(fs) > fin_sample:
        fs = sorted(random.Random(seed).sample(fs, fin_sample))
    return fs


def violations(fin_sample: int | None = None, data: Path | None = None) -> list[dict]:
    """Every violation as {file, path, keyword, message, known}; a file that is missing or not JSON is one violation."""
    global DATA
    if data is not None:
        DATA = data
    vs = validators()
    out = []
    for pattern, schema in CONTRACT.items():
        fs = files(pattern, fin_sample if "*" in pattern else None)
        if not fs:
            if pattern not in OPTIONAL:
                out.append({"file": pattern, "path": "$", "keyword": "missing", "message": "file not found", "known": None})
            continue
        for f in fs:
            rel = f.relative_to(DATA).as_posix()
            try:
                doc = json.loads(f.read_text())
            except (OSError, ValueError) as e:
                out.append({"file": rel, "path": "$", "keyword": "json", "message": str(e)[:MAX_MSG], "known": None})
                continue
            for e in vs[schema].iter_errors(doc):
                key = (rel, e.json_path, e.validator)
                msg = e.message if len(e.message) <= MAX_MSG else e.message[:MAX_MSG] + "..."
                out.append({"file": rel, "path": e.json_path, "keyword": e.validator, "message": msg, "known": KNOWN.get(key)})
    return out


def line(v: dict) -> str:
    return f"contract: {v['file']} {v['path']} [{v['keyword']}] {v['message']}" + (" (known)" if v["known"] else "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fin", type=int, default=0, help="validate a random sample of N files per per-symbol folder (default: all)")
    a = ap.parse_args(argv)
    vs = violations(a.fin or None)
    for v in vs:
        print(line(v))
    print(f"contract: {len(vs)} violation(s), {sum(1 for v in vs if v['known'])} known", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
