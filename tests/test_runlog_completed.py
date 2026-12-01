import json
from datetime import datetime, timezone

from narrativ import runlog


def test_completed_lists_recent_runs_newest_first(tmp_path):
    f = tmp_path / "runs.jsonl"
    # every real line has start and end (ISO); a line without them is dated by its neighbours (runlog.read)
    f.write_text("\n".join(json.dumps(x) for x in [
        {"start": "2026-11-10T04:05+05:30", "end": "2026-11-10T04:30+05:30", "done": ["OLD:pass"]},
        {"task": "review", "start": "2026-11-24T18:05+05:30", "end": "2026-11-24T18:30+05:30", "done": ["EPL:pass", "CEATLTD.NS:fail"]},
        {"task": "catalyst", "start": "2026-11-25T07:05+05:30", "end": "2026-11-25T07:40+05:30", "done": ["ACE:enrich", "industries:Gas,Media (none found)"]},
        {"start": "2026-11-25T09:05+05:30", "end": "2026-11-25T09:10+05:30", "done": []}]))
    out = runlog.completed(7, now=datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc), path=f, out_path=tmp_path / "done.json")
    assert [r["task"] for r in out["runs"]] == ["catalyst", "review"]
    assert out["runs"][0]["items"] == [{"s": "ACE.NS", "r": "enrich"}, {"industries": "Gas,Media (none found)"}]
    assert out["runs"][1]["items"][1] == {"s": "CEATLTD.NS", "r": "fail"}


def test_one_note_for_two_stocks_becomes_two_rows(tmp_path):
    # feedback #136: "BONDADA.NS/CAPLIPOINT.NS" opened an empty stock page
    f = tmp_path / "runs.jsonl"
    f.write_text(json.dumps({"start": "2026-11-25T09:05+05:30", "end": "2026-11-25T09:30+05:30",
                             "done": ["BONDADA.NS/CAPLIPOINT.NS:already covered by earlier run, no change"]}))
    out = runlog.completed(7, now=datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc), path=f, out_path=tmp_path / "done.json")
    assert [i["s"] for i in out["runs"][0]["items"]] == ["BONDADA.NS", "CAPLIPOINT.NS"]


def test_ampersand_inside_a_symbol_is_kept(tmp_path):
    # review 26 Nov 2026: J&KBANK and M&M are symbols; only a spaced "&" or "and" joins two stocks
    f = tmp_path / "runs.jsonl"
    f.write_text(json.dumps({"start": "2026-11-25T09:05+05:30", "end": "2026-11-25T09:30+05:30",
                             "done": ["J&KBANK.NS:pass", "M&M:enrich", "TCS & INFY:pass"]}))
    out = runlog.completed(7, now=datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc), path=f, out_path=tmp_path / "done.json")
    assert [i["s"] for i in out["runs"][0]["items"]] == ["J&KBANK.NS", "M&M.NS", "TCS.NS", "INFY.NS"]


def test_detail_lists_each_warning_filing_once_newest_first():
    # feedback #326: "news false alarm" on the Completed row; the expanded row says which filing and why
    a = "https://nsearchives.nseindia.com/corporate/ANUP_06112026_ChangeinCFO.pdf"
    th = {"news_reviews": [
        {"date": "2026-11-20", "filed": "2026-11-01", "url": "https://x/OLD.pdf", "verdict": "real", "why": "older", "quote": "q0"},
        {"date": "2026-11-29", "filed": "2026-11-06", "url": a, "verdict": "false_alarm", "why": "Planned internal move", "quote": "a larger role", "source": a},
        {"date": "2026-11-29", "filed": "2026-11-06", "url": a.replace(".com", ".in"), "verdict": "false_alarm", "why": "Planned internal move"},
        {"date": "2026-11-29", "filed": "2026-11-06", "url": "https://x/ANUP_KMP_Doc.zip", "verdict": "false_alarm", "why": "Same filing", "source": a}]}
    d = runlog.detail(th)
    assert d["news"] == [
        {"v": "false_alarm", "filed": "2026-11-06", "why": "Planned internal move", "quote": "a larger role", "src": a},
        {"v": "real", "filed": "2026-11-01", "why": "older", "quote": "q0", "src": "https://x/OLD.pdf"}]
    assert "news" not in (runlog.detail({"story": {"status": "intact", "text": "x"}}) or {})


def test_news_one_per_filing_not_per_reason():
    """Two filings explained with the same short reason stay two rows; one file on both NSE hosts is one row."""
    from narrativ.runlog import detail
    th = {"news_reviews": [
        {"verdict": "false_alarm", "why": "Planned internal move", "source": "https://nsearchives.nseindia.com/c/a.pdf", "date": "2026-11-01"},
        {"verdict": "real", "why": "Planned internal move", "source": "https://nsearchives.nseindia.com/c/b.pdf", "date": "2026-11-02"},
        {"verdict": "real", "why": "same file, other host", "source": "https://nsearchives.nseindia.in/c/b.pdf", "date": "2026-11-02"}]}
    news = detail(th)["news"]
    assert [n["v"] for n in news] == ["real", "false_alarm"]


def test_detail_carries_the_quick_check_finding():
    from narrativ.runlog import detail
    d = detail({"triage": {"date": "2026-11-30", "outcome": "no_story", "fails_on": "priced",
                           "story": "Growth is real but the valuation is rich."}})
    assert d["triage"] == {"o": "no_story", "f": "priced", "t": "Growth is real but the valuation is rich.", "date": "2026-11-30", "basis": None}
    assert "triage" not in (detail({"triage": {"outcome": "maybe"}, "scan": {}}) or {})


def test_a_label_with_a_list_of_stocks_becomes_one_row_per_stock(tmp_path):
    # feedback #406 (1 Dec 2026, "details were merged"): "price_break (...):NAM-INDIA SHRIRAMFIN ..." showed as one stock
    # named after the label with every symbol run together
    f = tmp_path / "runs.jsonl"
    f.write_text(json.dumps({"task": "review", "start": "2026-11-25T09:05+05:30", "end": "2026-11-25T09:30+05:30", "done": [
        "price_break (still unknown unless noted):NAM-INDIA SHRIRAMFIN BAJAJ-AUTO SIMMOND.BO (full list in git log)",
        "promise_history:ACE,J&KBANK", "review_flag items: all flags already reviewed on 2026-11-20", "EPL:pass"]}))
    out = runlog.completed(7, now=datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc), path=f, out_path=tmp_path / "done.json")
    assert out["runs"][0]["items"] == [
        {"s": "NAM-INDIA.NS", "r": "price_break (still unknown unless noted)"},
        {"s": "SHRIRAMFIN.NS", "r": "price_break (still unknown unless noted)"},
        {"s": "BAJAJ-AUTO.NS", "r": "price_break (still unknown unless noted)"},
        {"s": "SIMMOND.BO", "r": "price_break (still unknown unless noted)"},
        {"s": "ACE.NS", "r": "promise_history"}, {"s": "J&KBANK.NS", "r": "promise_history"},
        # "review_flag items: ..." names no stock: left out
        {"s": "EPL.NS", "r": "pass"}]
