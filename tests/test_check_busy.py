"""Lane D (Gemma check) when Google's servers are busy (30 Nov 2026: 248 of 286 checks failed with HTTP 503, retried once at
once): busy replies go back to the queue up to BUSY_TRIES times with a growing wait, and a good reply resets the wait."""
import threading
from collections import Counter

from narrativ import reader as R


class Q:
    def take(self, m, n, stop_at):
        return True

    def refused(self, m):
        return False

    def gone(self, m):
        pass


class Res:
    def __init__(self, code, js=None):
        self.status_code, self._js = code, js or {}

    def json(self):
        return self._js


def ok_reply():
    return Res(200, {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})


def test_busy_wait_grows_then_pauses_and_resets():
    assert R.busy_wait(0) == 0
    assert [R.busy_wait(n) for n in (1, 2, 3, 4)] == [5, 10, 20, 40]
    assert R.busy_wait(7) == R.BUSY_MAX
    assert R.busy_wait(R.BUSY_PAUSE_AFTER) == R.BUSY_PAUSE


def run(monkeypatch, replies):
    sleeps = []
    monkeypatch.setattr(R.time, "sleep", lambda s: sleeps.append(s))
    seq = iter(replies)
    monkeypatch.setattr(R.requests, "post", lambda *a, **k: next(seq))
    row = {"value": 5, "unit": "cr", "due": "2027-03-31", "quote": "q"}
    store = {"u": {"lite": {"rows": [row]}}}
    log: Counter = Counter()
    done = threading.Event()
    done.set()
    R.check_rows(["gemma"], [("u", "lite", 0, "ctx", row)], done, "k", store, threading.Lock(), R.time.time() + 3600, log, Q())
    return row, log, sleeps


def test_503_waits_and_retries_until_checked(monkeypatch):
    row, log, sleeps = run(monkeypatch, [Res(503), Res(503), Res(503), ok_reply()])
    assert row["check"] == "ok" and log["check_ok"] == 1
    assert log["check_err"]["http_503"] == 3 and sleeps == [5, 10, 20]


def test_busy_row_gives_up_after_busy_tries(monkeypatch):
    row, log, sleeps = run(monkeypatch, [Res(503)] * R.BUSY_TRIES)
    assert "check" not in row and log["check_errors"] == R.BUSY_TRIES


def test_other_errors_keep_two_tries_and_no_wait(monkeypatch):
    row, log, sleeps = run(monkeypatch, [Res(418), Res(418)])
    assert "check" not in row and log["check_errors"] == R.CHECK_TRIES and not sleeps
