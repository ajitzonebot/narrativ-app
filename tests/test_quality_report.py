"""scripts/quality_report.py: colours, comparison with the previous report, and the issue body round trip."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import quality_report as Q  # noqa: E402


def test_overall_is_the_worst_area_and_worse_is_detected():
    a = [Q.area("Tests", "green", "ok"), Q.area("Data", "amber", "watch")]
    assert Q.overall(a) == "amber" and Q.overall([]) == "grey"
    prev = {"areas": [{"name": "Tests", "colour": "green"}, {"name": "Data", "colour": "green"}]}
    assert Q.worse(prev, a) == ["Data"]
    assert Q.worse({}, a) == []


def test_previous_state_rides_in_the_issue_body():
    a = [Q.area("Tests", "red", "2 fail", details=["FAILED tests/x.py::t"])]
    md = Q.markdown(a, "abc123", {}, ["abc123 a change"])
    assert "🔴" in md and "Something is broken" in md and "FAILED tests/x.py::t" in md and "a change" in md
    body = md + '\n\n<!-- quality: {"head": "abc123", "overall": "red", "areas": []} -->'
    assert Q.prev_of(body) == {"head": "abc123", "overall": "red", "areas": []}
    assert Q.prev_of("no marker") == {}


def test_first_json_ignores_a_trailing_status_line():
    assert Q.first_json('noise {"a": 1}\nNo known vulnerabilities found') == {"a": 1}


def test_a_failed_issue_lookup_never_opens_a_duplicate(monkeypatch):
    calls = []

    class R:
        status_code, ok = 502, False

        def json(self):
            return []

    class S:
        def get(self, *a, **k):
            return R()

        def post(self, *a, **k):
            calls.append("post")
            return R()
    import requests
    monkeypatch.setattr(requests, "Session", S)
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("ISSUE_REPO", "o/r")
    assert "lookup failed" in Q.sync_issue("md", {}, {}, [])
    assert calls == []


def test_tests_that_could_not_run_are_red_not_one_failure(monkeypatch):
    monkeypatch.setattr(Q, "sh", lambda *a, **k: (2, "ImportError while loading conftest"))
    a = Q.tests()
    assert a["colour"] == "red" and "could not run" in a["line"]
    monkeypatch.setattr(Q, "sh", lambda *a, **k: (127, "ruff: not found"))
    assert Q.slips()["colour"] == "grey"


def test_new_type_errors_are_listed_for_the_developer(monkeypatch):
    out = ('{"generalDiagnostics": [{"file": "' + str(Q.ROOT) + '/narrativ/x.py", "severity": "error", "rule": "reportArgumentType",'
           ' "message": "bad arg", "range": {"start": {"line": 9}}}], "summary": {"errorCount": 1}}')
    monkeypatch.setattr(Q, "sh", lambda *a, **k: (1, out))
    a = Q.types()
    assert a["colour"] == "amber" and a["details"] == ["narrativ/x.py:10 [reportArgumentType] bad arg"]


def test_app_code_is_grey_without_reports_and_counts_new_findings(tmp_path):
    assert Q.app_code(tmp_path)["colour"] == "grey"
    (tmp_path / "detekt").mkdir()
    (tmp_path / "detekt/debug.xml").write_text('<checkstyle version="4.3"></checkstyle>')
    (tmp_path / "lint-results-debug.xml").write_text(
        '<issues format="6"><issue id="LintBaseline" severity="Information" message="3 filtered"/></issues>')
    a = Q.app_code(tmp_path)
    assert a["colour"] == "green" and "detekt and lint" in a["line"]
    (tmp_path / "detekt/debug.xml").write_text(
        '<checkstyle version="4.3"><file name="/x/app/Repo.kt">'
        '<error line="3" column="1" severity="warning" message="m" source="detekt.UnsafeCallOnNullableType"/></file></checkstyle>')
    (tmp_path / "lint-results-debug.xml").write_text(
        '<issues format="6"><issue id="StaticFieldLeak" severity="Warning" message="m">'
        '<location file="/x/app/MainActivity.kt" line="532"/></issue></issues>')
    a = Q.app_code(tmp_path)
    assert a["colour"] == "amber" and a["num"] == {"n": 2}
    assert a["details"] == ["Repo.kt:3 UnsafeCallOnNullableType", "MainActivity.kt:532 StaticFieldLeak (Warning)"]
