#!/usr/bin/env bash
# Code graph for development sessions (owner, 29 Nov 2026: graphify, code only).
# Builds graphify-out/ (gitignored) from the code in about 10 s, no LLM and no API key; data and docs are left out by
# .graphifyignore. Then: graphify query "<question>" | graphify explain "<symbol>" | graphify path "<A>" "<B>".
# Not installed as a CLAUDE.md block or a Glob/Grep hook, so the research runs are unchanged.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v graphify >/dev/null || pip install -q "graphifyy==0.9.123"
graphify update . --no-label 2>/dev/null || graphify update .
