"""Quality report in plain words after every change (owner, 29 Nov 2026: "I am not a coder ... check the quality of the
project as a whole every time changes are made").

Runs every check, scores each area green / amber / red, compares with the previous report, and writes Markdown:
  - to stdout and $GITHUB_STEP_SUMMARY (the Actions run page)
  - with --issue: to one GitHub issue labelled "quality" in ISSUE_REPO (body replaced every run; a comment only when
    the overall colour changes or an area gets worse, so the owner is notified of changes, not of every run)

    python scripts/quality_report.py            # local
    python scripts/quality_report.py --issue    # the tests workflow, after every mirror (every merge) and nightly

Exit code 1 when the overall colour is red. The previous run's numbers ride in the issue body as an HTML comment.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GH = "https://api.github.com"
LABEL, TITLE = "quality", "Quality report (updated after every change)"
MARK = {"green": "🟢", "amber": "🟡", "red": "🔴", "grey": "⚪"}
RANK = {"green": 0, "grey": 0, "amber": 1, "red": 2}


def sh(cmd: list[str], timeout: int = 900) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


def first_json(out: str):
    """The first JSON object in a tool's output (some tools print a status line after it)."""
    return json.JSONDecoder().raw_decode(out[out.index("{"):])[0]


def area(name: str, colour: str, line: str, num=None, details: list[str] | None = None) -> dict:
    return {"name": name, "colour": colour, "line": line, "num": num, "details": (details or [])[:8]}


def tests() -> dict:
    code, out = sh([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"])
    tail = [ln for ln in out.splitlines() if re.search(r"\d+ (passed|failed|error)", ln)]
    passed = int(m.group(1)) if tail and (m := re.search(r"(\d+) passed", tail[-1])) else 0
    failed = sum(int(x) for x in re.findall(r"(\d+) (?:failed|error)", tail[-1])) if tail else 0
    fails = [ln.replace("FAILED ", "")[:140] for ln in out.splitlines() if ln.startswith(("FAILED ", "ERROR "))]
    if not tail:
        return area("Features and calculations", "red", "the tests could not run at all", {"failed": None, "passed": 0},
                    out.strip().splitlines()[-8:])
    if failed == 0 and code == 0:
        return area("Features and calculations", "green", f"all {passed} automated tests pass", {"failed": 0, "passed": passed})
    return area("Features and calculations", "red", f"{failed} of {passed + failed} tests fail: something that worked before is broken",
                {"failed": failed, "passed": passed}, fails)


def slips() -> dict:
    rc, out = sh(["ruff", "check", ".", "--output-format", "concise"])
    r = [ln for ln in out.splitlines() if re.match(r"^\S+:\d+:\d+: ", ln)]
    if rc == 127 or (rc != 0 and not r):
        return area("Coding slips", "grey", "not checked (ruff did not run)", None, out.strip().splitlines()[-4:])
    code, vout = sh([sys.executable, "-m", "vulture", "narrativ", "run.py", "--min-confidence", "80"])
    v = [ln for ln in vout.splitlines() if ln.strip()] if code not in (127,) and "No module named" not in vout else []
    n = len(r) + len(v)
    if n == 0:
        return area("Coding slips", "green", "none (lint and dead-code checks clean)", {"n": 0})
    return area("Coding slips", "red", f"{n} found: small mistakes of the kind that crashed a daily run before", {"n": n}, r + v)


def types() -> dict:
    code, out = sh(["basedpyright", "--outputjson"], timeout=600)
    if code == 127:
        return area("New type mistakes", "grey", "not checked (basedpyright not installed)")
    try:
        j = first_json(out)
        n = j["summary"]["errorCount"]
    except (ValueError, KeyError):
        return area("New type mistakes", "grey", "not checked (could not read the result)")
    if n == 0:
        return area("New type mistakes", "green", "none new (older ones are parked in a baseline)", {"n": 0})
    errs = [d for d in j.get("generalDiagnostics") or [] if d.get("severity") == "error"]
    det = [f"{str(d.get('file', '')).split(str(ROOT) + '/')[-1]}:{(d.get('range') or {}).get('start', {}).get('line', -1) + 1} "
           f"[{d.get('rule')}] {(str(d.get('message') or '').splitlines() or [''])[0][:110]}" for d in errs]
    return area("New type mistakes", "amber", f"{n} new: a value that can be missing is used as if it is always there "
                "(if many appear at once with no code change, re-write the baseline with scripts/typecheck.sh)", {"n": n}, det)


APP_REPORTS = ROOT / "android/app/build/reports"


def app_code(reports: Path = APP_REPORTS) -> dict:
    """detekt and Android Lint findings that are not in their baselines (android/app/detekt-baseline-debug.xml,
    lint-baseline.xml), read from the reports `gradle detektDebug lintDebug` writes. Both reports list new findings only.
    Grey when neither report is in this checkout: the tests workflow does not build the app."""
    import xml.etree.ElementTree as ET
    det, lint = reports / "detekt/debug.xml", reports / "lint-results-debug.xml"
    found, read = [], []
    for path, kind in ((det, "detekt"), (lint, "lint")):
        if not path.exists():
            continue
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError):
            continue
        read.append(kind)
        if kind == "detekt":
            found += [f"{Path(f.get('name', '')).name}:{e.get('line')} {e.get('source', '').removeprefix('detekt.')}"
                      for f in root.iter("file") for e in f.iter("error")]
        else:
            for i in root.iter("issue"):
                if i.get("severity") == "Information":  # LintBaseline's own "n filtered out" note
                    continue
                loc = i.find("location")
                at = f"{Path(loc.get('file', '')).name}:{loc.get('line')}" if loc is not None else "?"
                found.append(f"{at} {i.get('id')} ({i.get('severity')})")
    if not read:
        return area("App code (Kotlin)", "grey", "not checked (no detekt or lint report here; the android-build check job makes them)")
    what = " and ".join(read)
    if not found:
        return area("App code (Kotlin)", "green", f"no new likely bugs ({what}; older findings are parked in a baseline)", {"n": 0})
    return area("App code (Kotlin)", "amber", f"{len(found)} new likely bugs found by {what}", {"n": len(found)}, found)


def contract() -> dict:
    sys.path.insert(0, str(ROOT))
    try:
        from scripts import check_contract as CC
        vs = CC.violations(fin_sample=None)
    except Exception as e:  # noqa: BLE001
        return area("Data the app reads", "grey", f"not checked ({str(e)[:80]})")
    new = [v for v in vs if not v["known"]]
    known = len(vs) - len(new)
    k = f"; {known} known and explained" if known else ""
    if not new:
        return area("Data the app reads", "green", f"every app file has the shape the app expects{k}", {"n": 0})
    return area("Data the app reads", "red", f"{len(new)} problems: the app may show blanks or zeros there{k}", {"n": len(new)},
                [CC.line(v) for v in new])


def accuracy() -> dict:
    code, out = sh([sys.executable, "scripts/eval_extraction.py", "--source", "reader:best", "--json"], timeout=300)
    try:
        r = first_json(out)["reader:best"]
        base = json.loads((ROOT / "tests/golden/baseline.json").read_text())["sources"]["reader:best"]["recall_pct"]
    except (ValueError, KeyError, OSError):
        return area("AI reading accuracy", "grey", "not checked (stored reader rows not in this checkout)")
    rec, drop = r["recall_pct"], base - r["recall_pct"]
    line = f"the free reader finds {rec}% of the checked forward statements (baseline {base}%), {r['quote_verified_pct']}% quotes verified"
    colour = "green" if drop <= 2 else "amber" if drop <= 5 else "red"
    return area("AI reading accuracy", colour, line, {"recall": rec})


def security() -> dict:
    code, out = sh(["pip-audit", "-r", "requirements.txt", "-r", "requirements-dev.txt", "-f", "json"], timeout=600)
    vul = None
    try:
        vul = sum(len(d.get("vulns") or []) for d in first_json(out).get("dependencies", []))
    except (ValueError, AttributeError):
        pass
    gl = None
    exe = os.environ.get("GITLEAKS", "/tmp/gitleaks")
    if Path(exe).exists():
        rep = Path("/tmp/gitleaks.json")
        rep.unlink(missing_ok=True)  # never read an older run's report
        sh([exe, "dir", ".", "--redact", "--no-banner", "--report-format", "json", "--report-path", str(rep), "--exit-code", "0"])
        try:
            gl = len(json.loads(rep.read_text()))
        except (OSError, ValueError):
            gl = None
    bits = [f"{vul} known library holes" if vul is not None else "libraries not checked",
            f"{gl} secrets in the code" if gl is not None else "secrets not checked"]
    colour = "red" if (vul or 0) or (gl or 0) else "green" if vul is not None and gl is not None else "grey"
    return area("Security", colour, ", ".join(bits), {"vul": vul, "secrets": gl})


def workflows() -> dict:
    code, out = sh([sys.executable, ".github/mirror/public_workflows.py", "--check", "public-workflows/.github/workflows"])
    if code == 0:
        return area("Changes reach the live jobs", "green", "every workflow change is in the public copy that runs", {"n": 0})
    return area("Changes reach the live jobs", "red", "a workflow change has not reached the public copy (it would never run)",
                {"n": 1}, out.splitlines())


def research_yield() -> dict:
    """Research run slots over the last 7 days (narrativ/runyield.py; owner, 2 Dec 2026): yellow when a scheduled slot keeps
    finding nothing to do, so a badly placed slot shows without waiting for a manual comparison. Never red."""
    try:
        from narrativ import runyield as RY
        rep = RY.report()
    except Exception as e:  # noqa: BLE001
        return area("Research runs", "grey", f"not checked ({type(e).__name__})")
    n, items, idle = RY._sum(rep["last7"])
    if not n:
        return area("Research runs", "grey", "no research run in the last 7 days in this checkout")
    line = f"last 7 days: {n} runs, {items} items done, {idle} runs did nothing"
    if rep["alarms"]:
        return area("Research runs", "amber", line + "; a scheduled slot keeps finding nothing: " + "; ".join(rep["alarms"]),
                    {"idle": idle}, RY.lines(rep))
    return area("Research runs", "green", line, {"idle": idle}, RY.lines(rep))


def changes(since: str | None) -> list[str]:
    rng = [f"{since}..HEAD"] if since else ["-5"]
    code, out = sh(["git", "log", "--format=%h %s", "--no-merges", *rng])
    return [ln[:110] for ln in out.splitlines()][:10] if code == 0 else []


def overall(areas: list[dict]) -> str:
    return max((a["colour"] for a in areas), key=lambda c: RANK[c]) if areas else "grey"


def worse(prev: dict, areas: list[dict]) -> list[str]:
    p = {a["name"]: a for a in (prev.get("areas") or [])}
    return [a["name"] for a in areas if a["name"] in p and RANK[a["colour"]] > RANK[p[a["name"]]["colour"]]]


def markdown(areas: list[dict], head: str, prev: dict, log: list[str]) -> str:
    ist = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    o = overall(areas)
    word = {"green": "All good", "amber": "Mostly good, one thing to watch", "red": "Something is broken", "grey": "Partly checked"}[o]
    lines = [f"## {MARK[o]} {word}", "", f"Checked {ist:%d %b %Y %H:%M} IST, code version `{head}`.", ""]
    w = worse(prev, areas)
    if w:
        lines += [f"**Worse than the last check:** {', '.join(w)}.", ""]
    lines += ["| Area | Status | In plain words |", "|---|---|---|"]
    lines += [f"| {a['name']} | {MARK[a['colour']]} | {a['line']} |" for a in areas]
    for a in areas:
        if a["details"] and a["colour"] in ("red", "amber"):
            lines += ["", f"<details><summary>{a['name']}: details for the developer</summary>", "", "```"] + a["details"] + ["```", "</details>"]
    if log:
        lines += ["", "**What changed since the last check:**"] + [f"- {ln}" for ln in log]
    lines += ["", "_Written by `scripts/quality_report.py` after every merge and every night. Green: fine. Yellow: worth a look. "
              "Red: fix before the next release._"]
    return "\n".join(lines)


def prev_of(body: str) -> dict:
    m = re.search(r"<!-- quality: (\{.*?\}) -->", body or "", re.S)
    try:
        return json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}


def sync_issue(md: str, state: dict, prev: dict, areas: list[dict]) -> str:
    import requests
    tok, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("ISSUE_REPO", "")
    if not (tok and repo):
        return "issue: not configured"
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    s = requests.Session()
    body = md + f"\n\n<!-- quality: {json.dumps(state, ensure_ascii=False)} -->"
    r = s.get(f"{GH}/repos/{repo}/issues", params={"labels": LABEL, "state": "open", "per_page": 5}, headers=h, timeout=30)
    if r.status_code != 200:  # unknown, not "none": creating one now could open a duplicate every run
        return f"issue: lookup failed (http {r.status_code}), not updated"
    open_ = [x for x in r.json() if not x.get("pull_request")]
    if not open_:
        r = s.post(f"{GH}/repos/{repo}/issues", json={"title": TITLE, "body": body, "labels": [LABEL]}, headers=h, timeout=30)
        return f"issue opened (http {r.status_code})"
    n = open_[0]["number"]
    r = s.patch(f"{GH}/repos/{repo}/issues/{n}", json={"body": body}, headers=h, timeout=30)
    if not r.ok:
        return f"issue #{n} not updated (http {r.status_code})"
    if prev and (overall(areas) != prev.get("overall") or worse(prev, areas)):
        r = s.post(f"{GH}/repos/{repo}/issues/{n}/comments", json={"body": md}, headers=h, timeout=30)
        return f"issue #{n} updated, owner notified (status changed)" if r.ok else f"issue #{n} updated, comment failed (http {r.status_code})"
    return f"issue #{n} updated"


def current_issue_body() -> str:
    tok, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("ISSUE_REPO", "")
    if not (tok and repo):
        return ""
    import requests
    r = requests.get(f"{GH}/repos/{repo}/issues", params={"labels": LABEL, "state": "open", "per_page": 1},
                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}, timeout=30)
    x = r.json() if r.status_code == 200 else []
    return (x[0].get("body") or "") if x else ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--issue", action="store_true", help="update the GitHub issue (needs GITHUB_TOKEN and ISSUE_REPO)")
    a = ap.parse_args(argv)
    prev = prev_of(current_issue_body()) if a.issue else {}
    areas = [tests(), slips(), types(), app_code(), contract(), accuracy(), security(), workflows(), research_yield()]
    head = sh(["git", "rev-parse", "--short", "HEAD"])[1].strip()[:12]
    md = markdown(areas, head, prev, changes(prev.get("head")))
    state = {"head": head, "overall": overall(areas), "areas": [{k: x[k] for k in ("name", "colour", "num")} for x in areas]}
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md + "\n")
    if a.issue:
        print(f"[quality] {sync_issue(md, state, prev, areas)}")
    return 1 if state["overall"] == "red" else 0


if __name__ == "__main__":
    sys.exit(main())
