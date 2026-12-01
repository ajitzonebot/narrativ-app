"""Ask speed test (owner, 1 Dec 2026: "are the responses quicker with gemma"; "run the groq test"): would a free cloud model
answer Ask Narrativ.ai questions fast and correctly enough? Nothing here is used by the app or the pipeline.

    python -m narrativ.askspeed MODEL [LIMIT]     # MODEL: groq/<id> (e.g. groq/openai/gpt-oss-120b) or a Gemini model id

The same questions an owner asks in the app (AskEngine.kt AskCases, the owner's feedback of 1 Dec 2026): stock questions get
that stock's data sheet (docs/data/picks.json row, level names, Claude's story and outlook scan from docs/data/theses.json)
and must answer from it alone; list questions get only the filter fields and must return a filter as JSON. Per question:
seconds, error, the answer, and checks (numbers in a stock answer that are not in its sheet; a list answer that is not
valid JSON or names a field that does not exist). Output: data/reader_test/ask_<model>.json (committed by reader-test.yml).
"""
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import requests

OUT = Path("data/reader_test")
GROQ = "https://api.groq.com/openai/v1/chat/completions"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
LEVELS = ("surv", "qual", "val", "mgmt", "mom", "disc", "out")
STOCK_QS = {
    "CAPLIPOINT.NS": ["what does this company do", "is it cheap", "why is it rated buy", "what could go wrong",
                      "what is its 52 week high and low"],
    "SYRMA.NS": ["whats the story here", "is the managment honest", "should i sell", "any red flags"],
    "TALBROAUTO.NS": ["what does talbros auto make", "why is price falling", "is it expensive vs peers", "will it double"],
    "IOC.NS": ["is ioc a buy", "how is the business doing", "debt?", "what are the next dates to watch"],
}
LIST_QS = ["show me stocks with good outlook but bad momentum", "cheap buys in pharma", "small cap stocks with promoter buying",
           "top 5 verified buys", "stocks under 5000 cr that are undervalued"]
FILTER_FIELDS = {"decision": ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"], "verified": [True, False],
                 "industry": "an industry name from the data", "market_cap_min_cr": "number", "market_cap_max_cr": "number",
                 "levels": {k: "1 (best) to 5 (worst), as [min, max]" for k in LEVELS}, "reason_contains": "text",
                 "sort": ["score", "market_cap_asc", "market_cap_desc", "analyst_upside"], "limit": "number"}
STOCK_PROMPT = """You answer questions about one listed Indian company for the Narrativ app. Use ONLY the data below. If the
data does not answer the question, reply exactly: NO_ANSWER. Never forecast prices. Plain words, at most 4 sentences, every
number copied from the data.

DATA:
{sheet}

QUESTION: {q}"""
LIST_PROMPT = """Turn the question into a filter over the Narrativ stock list. Reply with JSON only, using only these fields
(omit what the question does not ask): {fields}
Levels: surv = Company stability, qual = Business quality, val = Business valuation (1 = Deep value), mgmt = Management,
mom = Momentum (1 = Surging, 5 = Weak), disc = Discovery stage, out = Future outlook. "Good" = 1 to 2, "bad" or "weak" = 4 to 5.
If the question cannot be a filter, reply {{"unsupported": "why"}}.

QUESTION: {q}"""


def sheet(sym: str, picks: dict, theses: dict) -> str:
    """One stock's data as plain lines (only what the app shows)."""
    p = next((x for x in picks.get("picks") or [] if x.get("s") == sym), None)
    if not p:
        return ""
    names, tiers = picks.get("level_names") or {}, picks.get("tiers") or {}
    lines = [f"Company: {p.get('n')} ({p.get('c')}), industry {p.get('i')}, sector {p.get('sec')}",
             f"Price: {p.get('p')} (1-day change {p.get('d1')}%); market cap {p.get('mc')} crore",
             f"Narrativ decision: {p.get('dc')}; verdict: {p.get('vd')}; verified: {p.get('vf') == 'pass'}",
             f"Why: {p.get('why')}", f"Average analyst target: {p.get('up')}% above today's price ({p.get('na')} analysts)",
             f"Entry zone: {p.get('ez')}; last 30 closes: {p.get('sp')}"]
    for k, t in zip(LEVELS, p.get("t") or []):
        nm = (tiers.get(k) or [None] * 5)
        lines.append(f"{names.get(k, k)}: {nm[t - 1] if isinstance(t, int) and 1 <= t <= 5 else 'not graded'} (grade {t} of 5)")
    for c in p.get("cp") or []:
        lines.append(f"Date to watch: {c.get('due')} {c.get('what')} ({c.get('status')})")
    th = theses.get(sym) or {}
    st = th.get("story") or {}
    if st.get("text"):
        lines.append(f"Story ({st.get('status')}, {st.get('date')}): {st.get('text')}")
    sc = th.get("scan") or {}
    for k, lab in (("must_go_right", "Must go right"), ("kill_switches", "Kill switch")):
        for x in sc.get(k) or []:
            lines.append(f"{lab}: {x.get('text')} (check {x.get('check')}, due {x.get('due')})")
    if th.get("synthesis"):
        lines.append(f"Summary: {th['synthesis'] if isinstance(th['synthesis'], str) else json.dumps(th['synthesis'])[:600]}")
    return "\n".join(str(x) for x in lines)


def call(model: str, prompt: str, as_json: bool) -> tuple[str | None, float, str | None]:
    """(text, seconds, error) for one question."""
    t0 = time.time()
    try:
        if model.startswith("groq/"):
            body = {"model": model.removeprefix("groq/"), "messages": [{"role": "user", "content": prompt}], "temperature": 0,
                    "max_completion_tokens": 600}
            if as_json:
                body["response_format"] = {"type": "json_object"}
            r = requests.post(GROQ, headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"}, json=body, timeout=90)
            if r.status_code != 200:
                return None, time.time() - t0, f"HTTP {r.status_code}: {r.text[:200]}"
            return r.json()["choices"][0]["message"]["content"], time.time() - t0, None
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0}}
        if as_json:
            body["generationConfig"]["responseMimeType"] = "application/json"
        r = requests.post(GEMINI.format(m=model), params={"key": os.environ["GEMINI_API_KEY"]}, json=body, timeout=90)
        if r.status_code != 200:
            return None, time.time() - t0, f"HTTP {r.status_code}: {r.text[:200]}"
        parts = (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts), time.time() - t0, None
    except (requests.RequestException, KeyError, ValueError) as e:
        return None, time.time() - t0, f"{type(e).__name__}: {str(e)[:200]}"


NUM = re.compile(r"\d[\d,]*\.?\d*")


def unsupported_numbers(answer: str, data: str) -> list[str]:
    """Numbers in the answer that the data sheet does not contain (commas ignored)."""
    have = {n.replace(",", "").rstrip(".") for n in NUM.findall(data)}
    return [n for n in NUM.findall(answer) if n.replace(",", "").rstrip(".") not in have]


def bad_filter(text: str) -> str | None:
    try:
        f = json.loads(text)
    except ValueError:
        return "not JSON"
    if not isinstance(f, dict):
        return "not an object"
    extra = [k for k in f if k not in FILTER_FIELDS and k != "unsupported"]
    return f"unknown fields {extra}" if extra else None


def main(model: str, limit: int = 30) -> dict:
    picks = json.loads(Path("docs/data/picks.json").read_text())
    theses = json.loads(Path("docs/data/theses.json").read_text()) if Path("docs/data/theses.json").exists() else {}
    jobs = [(s, q) for s, qs in STOCK_QS.items() for q in qs] + [(None, q) for q in LIST_QS]
    rows = []
    for sym, q in jobs[:limit]:
        data = sheet(sym, picks, theses) if sym else ""
        prompt = STOCK_PROMPT.format(sheet=data, q=q) if sym else LIST_PROMPT.format(fields=json.dumps(FILTER_FIELDS), q=q)
        text, secs, err = call(model, prompt, as_json=sym is None)
        row = {"stock": sym, "q": q, "secs": round(secs, 2), "error": err, "answer": text}
        if text and sym:
            row["no_answer"] = "NO_ANSWER" in text
            row["numbers_not_in_data"] = unsupported_numbers(text, data)
        elif text:
            row["filter_problem"] = bad_filter(text)
        rows.append(row)
        print(f"[ask] {secs:5.1f}s {'ERR ' + err if err else 'ok'} | {sym or 'list'} | {q}", flush=True)
        if model.startswith("groq/"):
            time.sleep(max(0.0, 9 - secs))  # free plan: 8,000 tokens a minute; a question with its sheet is ~1,000-1,500
        else:
            time.sleep(max(0.0, 4.5 - secs))  # Flash-Lite: 15 requests a minute
    ok = [r for r in rows if not r["error"]]
    secs = sorted(r["secs"] for r in ok)
    summary = {"model": model, "date": time.strftime("%Y-%m-%d"), "questions": len(rows), "answered": len(ok),
               "errors": len(rows) - len(ok), "median_secs": round(statistics.median(secs), 2) if secs else None,
               "p90_secs": secs[int(0.9 * (len(secs) - 1))] if secs else None, "max_secs": secs[-1] if secs else None,
               "stock_answers_with_numbers_not_in_data": sum(1 for r in ok if r.get("numbers_not_in_data")),
               "no_answer": sum(1 for r in ok if r.get("no_answer")),
               "list_filters_invalid": sum(1 for r in ok if r.get("filter_problem"))}
    OUT.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", model)
    (OUT / f"ask_{name}.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 30)
