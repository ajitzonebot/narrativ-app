"""Catalyst 8b skipped on 29 Nov 2026: the industry pack's policy list held 40 PIB items (undated feed, stamped with the
collection time) and no RBI release."""
import json
from datetime import date
from pathlib import Path

from narrativ import news as N


def test_policy_list_keeps_rbi_when_pib_floods(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("docs/data").mkdir(parents=True)
    pib = [{"title": f"PIB {i}", "url": f"https://pib.gov.in/PressReleaseIframePage.aspx?PRID={i}", "time": f"2026-11-28T{10 + i // 4:02d}:50+05:30",
            "summary": "", "source": "PIB", "kind": "policy"} for i in range(40)]
    rbi = [{"title": f"RBI {i}", "url": f"https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid={i}", "time": f"2026-11-27T1{i}:00+05:30",
            "summary": "", "source": "RBI", "kind": "policy"} for i in range(5)]
    items = sorted(pib + rbi, key=lambda x: x["time"], reverse=True)
    pk = N.industry_packs([], {"industries": {}}, None, {}, items, date(2026, 11, 28), {})
    src = [p["source"] for p in pk["policy"]]
    assert src.count("RBI") == 5 and src.count("PIB") == N.POLICY_PER_SOURCE and len(src) <= 40
    assert json.loads(Path("docs/data/industry_packs.json").read_text())["policy"] == pk["policy"]
