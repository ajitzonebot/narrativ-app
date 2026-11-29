"""Weekly split check (scripts/split_crosscheck.py, split-check.yml): chart jumps against eod2_data's split- and bonus-adjusted
closes, with fake eod2 files and exchange actions (no network)."""
import json
import os
import random
from datetime import date, timedelta

import pytest

from scripts import split_crosscheck as SC

N = 280          # trading days in the fake history (eod2 holds all but the last LAG; the chart the last 260)
LAG = 10
JUMP = 230       # index of the first bar after the jump


def _days(n):
    d, out = date(2025, 10, 1), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


DATES = _days(N)


def _prices(seed=0):
    rnd, p, out = random.Random(seed), 100.0, []
    for _ in range(N):
        p *= 1 + rnd.uniform(-0.02, 0.02)
        out.append(round(p, 2))
    return out


def stock(ratio=5.0, adjusted_in_eod2=True, seed=0):
    """(chart closes, eod2 rows): history before JUMP is in pre-split prices (x ratio) in our chart; eod2 has it adjusted, or not."""
    adj = _prices(seed)
    raw = [round(x * ratio, 2) if i < JUMP else x for i, x in enumerate(adj)]
    e = adj if adjusted_in_eod2 else raw
    return raw[-260:], list(zip(DATES[:N - LAG], e[:N - LAG]))


class FakeEod2:
    def __init__(self, files):
        self.files, self.asked = files, []

    def get(self, sym):
        self.asked.append(sym)
        x = self.files.get(sym)
        return x if isinstance(x, tuple) else (("ok", x) if x else ("missing", None))


def write_charts(tmp_path, charts):
    d = tmp_path / "charts"
    d.mkdir()
    for sym, c in charts.items():
        (d / f"{sym}.json").write_text(json.dumps({"c": c, "d0": DATES[N - 260]}))
    return d


def test_check_tells_unadjusted_from_a_move_eod2_shows_too():
    c, e = stock()
    [r] = SC.check("A.NS", c, e)
    assert r["status"] == "unadjusted" and r["date"] == DATES[JUMP] and abs(r["ratio"] - 5) < 0.1
    c, e = stock(adjusted_in_eod2=False)
    assert [r["status"] for r in SC.check("A.NS", c, e)] == ["in_eod2"]
    assert SC.check("A.NS", c, e[:100])[0]["status"] == "not_found"   # eod2 does not reach the move


def test_run_reports_unadjusted_and_drops_demergers_known_moves_and_missing_files(tmp_path):
    jd = DATES[JUMP]
    files = {s: stock(seed=i)[1] for i, s in enumerate(["A.NS", "D.NS", "K.NS"])}
    files["E.NS"] = ("error", "http 503")
    charts = {s: stock(seed=i)[0] for i, s in enumerate(["A.NS", "D.NS", "K.NS"])}
    charts.update({"E.NS": stock(seed=3)[0], "M.NS": stock(seed=4)[0], "Z.BO": stock(seed=5)[0], "F.NS": _prices()[-260:]})
    acts = {"A.NS": [[(date.fromisoformat(jd) + timedelta(days=7)).isoformat(), "Face Value Split (Sub-Division) - From Rs 10/- Per "
                      "Share To Rs 2/- Per Share", "NSE"], [jd, "Interim Dividend - Rs 2 Per Share", "NSE"],
                     ["2026-08-01", "Annual General Meeting", "NSE"]],
            "D.NS": [[(date.fromisoformat(jd) + timedelta(days=2)).isoformat(), "Demerger", "NSE"]]}
    asked = []

    def actions(sym, since):
        asked.append(sym)
        return acts.get(sym, [])
    eod2 = FakeEod2(files)
    rep = SC.run(charts=write_charts(tmp_path, charts), eod2=eod2, actions=actions,
                 known={"K.NS": {jd: "results crash, eod2 same"}}, today=date(2026, 11, 29))
    assert [r["symbol"] for r in rep["unadjusted"]] == ["A.NS"]
    a = rep["unadjusted"][0]
    assert a["date"] == jd and [x["subject"][:16] for x in a["actions"]] == ["Face Value Split"]   # not the dividend or the AGM
    assert "_seam takes it" in a["note"]
    why = {r["symbol"]: r["why"] for r in rep["explained"]}
    assert why["D.NS"].startswith("demerger, ex ") and why["K.NS"] == "known real move: results crash, eod2 same"
    assert rep["no_eod2"] == ["M.NS"] and [x["symbol"] for x in rep["errors"]] == ["E.NS"] and rep["charts"] == 6
    assert "Z.BO" not in eod2.asked and "F.NS" not in eod2.asked          # .BO: eod2 holds NSE symbols only; no jump: no fetch
    assert sorted(asked) == ["A.NS", "D.NS", "K.NS"] and rep["complete"] is False and rep["with_jumps"] == 5
    assert SC.run(["Z.BO"], charts=tmp_path / "charts", eod2=eod2)["skipped_bse"] == ["Z.BO"] and eod2.asked.count("Z.BO") == 0
    md = SC.markdown(rep)
    assert "**1 move(s) UNADJUSTED**" in md and f"| A.NS | {jd} |" in md and "VERIFIED_SEAMS" in md and "Not checked (1): E.NS" in md


def test_a_move_with_no_matching_action_and_no_lookup():
    c, e = stock(ratio=3.0)
    [r] = SC.check("A.NS", c, e)
    assert SC.explain(r, [["2020-01-01", "Bonus 1:1", "NSE"]], {}) == (None, [], [])
    assert SC.repair_note(r, [], listed=False) == "exchange actions not available"
    assert SC.repair_note({**r, "symbol": "TRENT.NS", "date": "2026-01-01"}, []).startswith("listed in VERIFIED_SEAMS")


def test_split_and_bonus_on_one_ex_date_multiply_and_exchanges_are_not_double_counted():
    acts = [["2026-03-06", "Bonus 1:1", "NSE"], ["2026-03-06", "Bonus issue 1:1", "BSE"],
            ["2026-03-06", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share", "NSE"],
            ["2026-03-06", "Stock  Split From Rs.10/- to Rs.2/-", "BSE"], ["2026-04-01", "Demerger", "NSE"]]
    assert SC.ex_ratios(acts) == {"2026-03-06": 10.0}
    why, shown, fit = SC.explain({"symbol": "S.NS", "date": "2026-01-01", "ratio": 9.925}, acts, {})
    assert why is None and fit == ["2026-03-06"] and len(shown) == 4   # the demerger is three months away


class Resp:
    def __init__(self, code, text="", headers=None):
        self.status_code, self.text, self.headers = code, text, headers or {}


class Session:
    def __init__(self, answers):
        self.answers, self.urls = list(answers), []

    def get(self, url, timeout=None):
        self.urls.append(url)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


CSV = "Date,Open,High,Low,Close,Volume\n2026-11-02,1,1,1,10.5,100\n2026-11-03,1,1,1,10.7,100\n"


def test_eod2_fetch_is_rate_limited_retries_and_tells_a_missing_file():
    import requests
    t = [0.0]
    slept = []

    def sleep(s):
        slept.append(round(s, 2))
        t[0] += s
    s = Session([Resp(200, CSV), Resp(404), Resp(429, headers={"Retry-After": "7"}), requests.ConnectionError("x"), Resp(200, CSV),
                 Resp(500), Resp(500), Resp(500), Resp(500), Resp(403)])
    e = SC.Eod2(session=s, pause=1.0, tries=4, sleep=sleep, clock=lambda: t[0])
    assert e.get("TRENT.NS") == ("ok", [("2026-11-02", 10.5), ("2026-11-03", 10.7)]) and s.urls[0].endswith("/daily/trent.csv")
    assert e.get("NOPE.NS") == ("missing", None)
    assert slept == [1.0]                                     # one pause between two requests, none before the first
    assert e.get("X.NS")[0] == "ok" and 7 in slept            # 429 waits Retry-After, a network error backs off, then the file
    assert e.get("Y.NS") == ("error", "http 500")             # TRIES attempts on 5xx
    assert e.get("Z.NS") == ("error", "http 403")             # other 4xx: no retry
    assert e.calls == 10 and all(x <= 60 for x in slept)


class FakeGH:
    def __init__(self, open_issues, status=200):
        self.open, self.status, self.calls = open_issues, status, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, params))
        r = Resp(self.status)
        r.json = lambda: self.open
        return r

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("POST", url, json))
        return Resp(201)

    def patch(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("PATCH", url, json))
        return Resp(200)


@pytest.fixture
def gh_env(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("ISSUE_REPO", "o/r")


def _rep(unadjusted=(), complete=True):
    return {"date": "2026-11-29", "charts": 3, "with_jumps": 1, "unadjusted": list(unadjusted), "explained": [], "in_eod2": [],
            "not_found": [], "flat": [], "no_eod2": [], "skipped_bse": [], "errors": [] if complete else [{"symbol": "E.NS", "why": "x"}],
            "actions_unavailable": [], "complete": complete}


ROW = {"symbol": "A.NS", "date": "2026-10-06", "ours": [323.05, 65.14], "ratio": 4.959, "eod2": [64.6, 65.15], "actions": [], "note": ""}


def test_one_issue_opened_updated_and_closed(gh_env):
    gh = FakeGH([])
    SC.sync_issue(_rep([ROW]), gh)
    assert gh.calls[-1][0] == "POST" and gh.calls[-1][2]["labels"] == ["split-check"] and "A.NS" in gh.calls[-1][2]["body"]
    assert gh.calls[0][2]["labels"] == "split-check"
    gh = FakeGH([{"number": 7}, {"number": 8, "pull_request": {}}])
    assert SC.sync_issue(_rep([ROW]), gh) == "issue #7 updated"
    assert [c[0] for c in gh.calls] == ["GET", "PATCH", "POST"] and gh.calls[1][1].endswith("/issues/7")
    gh = FakeGH([{"number": 7}])
    assert SC.sync_issue(_rep([], complete=False), gh).startswith("check incomplete") and [c[0] for c in gh.calls] == ["GET"]
    gh = FakeGH([{"number": 7}])
    assert SC.sync_issue(_rep([]), gh) == "1 issue(s) closed"
    assert ("PATCH", "https://api.github.com/repos/o/r/issues/7", {"state": "closed", "state_reason": "completed"}) in gh.calls
    assert SC.sync_issue(_rep([]), FakeGH([])) == "no open issue"
    assert SC.sync_issue(_rep([ROW]), FakeGH([], status=401)).startswith("issue: list failed")
    for k in ("GITHUB_TOKEN", "ISSUE_REPO"):
        os.environ.pop(k, None)
    assert SC.sync_issue(_rep([ROW]), FakeGH([])) == "issue: not configured"


def test_backup_run_skips_when_today_is_done(tmp_path):
    out = tmp_path / "split_check.json"
    assert not SC.done_today(out, date(2026, 11, 28))
    out.write_text(json.dumps(_rep()))
    assert SC.done_today(out, date(2026, 11, 29)) and not SC.done_today(out, date(2026, 12, 5))
    out.write_text(json.dumps(_rep(complete=False)))
    assert not SC.done_today(out, date(2026, 11, 29))


def test_main_writes_json_and_markdown_without_network(tmp_path, monkeypatch):
    c, e = stock()
    d = write_charts(tmp_path, {"A.NS": c})
    monkeypatch.setattr(SC, "CHARTS", d)
    monkeypatch.setattr(SC, "Eod2", lambda: FakeEod2({"A.NS": e}))
    monkeypatch.setattr(SC, "ExchangeActions", lambda: type("X", (), {"get": staticmethod(lambda s, since: [])})())
    summ = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summ))
    out, md = tmp_path / "data" / "split_check.json", tmp_path / "split_check.md"
    assert SC.main(["--out", str(out), "--md", str(md)]) == 0
    rep = json.loads(out.read_text())
    assert [r["symbol"] for r in rep["unadjusted"]] == ["A.NS"] and rep["complete"] and "| A.NS |" in md.read_text()
    assert "A.NS" not in summ.read_text() and "1 unadjusted" in summ.read_text()   # the public run page gets counts only
