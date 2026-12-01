"""Ask speed test (owner, 1 Dec 2026: "are the responses quicker with gemma"; "run the groq test"): would a free cloud model
answer Ask Narrativ.ai questions fast and correctly enough? Nothing here is used by the app or the pipeline.

    python -m narrativ.askspeed MODEL [LIMIT] --worker [--start N]  # through the Worker's POST /ask with tools (NARRATIV_APP_KEY)
    python -m narrativ.askspeed MODEL [LIMIT] [--full]   # --full: the stock page's file too (docs/data/fin/<code>.json); MODEL: groq/<id> (e.g. groq/openai/gpt-oss-120b) or a Gemini model id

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
LIST_QS = ["low debt stocks with roce above 20", "stocks near their 52 week low that are still buys", "show me stocks with good outlook but bad momentum", "cheap buys in pharma", "small cap stocks with promoter buying",
           "top 5 verified buys", "stocks under 5000 cr that are undervalued"]
FILTER_FIELDS = {"pe_max": "number", "debt_to_equity_max": "number", "roce_min_pct": "number", "return_3m_min_pct": "number",
                 "return_3m_max_pct": "number", "promoter_holding_min_pct": "number", "near_52w_low": [True, False], "decision": ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"], "verified": [True, False],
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


METRICS = {"mcap_cr": "Market cap (₹ cr)", "revenue_ttm_cr": "Revenue, last 4 quarters (₹ cr)", "pat_ttm_cr": "Profit, last 4 quarters (₹ cr)",
           "pe": "P/E", "pb": "P/B", "ev_ebitda": "EV/EBITDA", "peg": "PEG", "de": "Debt to equity", "net_debt_ebitda": "Net debt / EBITDA",
           "interest_cover": "Interest cover", "net_cash_pct_mcap": "Net cash (% of market cap)", "lease_cr": "Lease liabilities (₹ cr)",
           "current_ratio": "Current ratio", "roe_pct": "ROE %", "roce_pct": "ROCE %", "roce_3y_avg_pct": "ROCE 3-year average %",
           "ebitda_margin_pct": "EBITDA margin %, last 4 quarters", "ebitda_margin_q_pct": "EBITDA margin %, latest quarter",
           "rev_yoy_pct": "Revenue growth vs same quarter last year %", "pat_yoy_pct": "Profit growth vs same quarter last year %",
           "rev_ttm_growth_pct": "Revenue growth, last 4 quarters vs year before %", "pat_ttm_growth_pct": "Profit growth, last 4 quarters vs year before %",
           "rev_cagr_3y_pct": "Revenue growth a year over 3 years %", "pat_cagr_3y_pct": "Profit growth a year over 3 years %",
           "cfo_to_ebitda_pct": "Cash from operations as % of EBITDA", "fcf_yield_pct": "Free cash flow yield %", "capex_pct_rev": "Capex % of revenue",
           "receivable_days": "Receivable days", "inventory_days": "Inventory days", "other_income_pct_pbt": "Other income % of profit before tax",
           "cwip_pct_ppe": "Capital work in progress % of fixed assets", "dilution_3y_pct": "Share dilution over 3 years %",
           "loss_quarters_4": "Loss-making quarters in the last 4"}


def full_sheet(sym: str, picks: dict, theses: dict) -> str:
    """The short sheet plus the stock page's own file (docs/data/fin/<code>.json): figures, last 4 quarters, 52-week range,
    returns, holdings, industry P/E, the level reasons, what it does and how it is going, analysts, entry setup, events."""
    base = sheet(sym, picks, theses)
    try:
        d = json.loads((Path("docs/data/fin") / f"{sym}.json").read_text())
    except (OSError, ValueError):
        return base
    out = [base, "", "FIGURES (latest filings):"]
    m = d.get("metrics") or {}
    for k, lab in METRICS.items():
        x = m.get(k)
        v = x.get("v") if isinstance(x, dict) and not x.get("nm") else (x if isinstance(x, (int, float)) else None)
        if v is not None:
            out.append(f"{lab}: {v}")
    q = m.get("quarterly") or []
    if q:
        out.append("Last 4 quarters (quarter end: revenue ₹ cr, profit ₹ cr, EBITDA margin %): " +
                   "; ".join(f"{r[0]}: {r[1]}, {r[2]}, {r[3]}" for r in q[-4:] if isinstance(r, list) and len(r) >= 4))
    st = d.get("stock") or {}
    for k, lab in (("hi52", "52-week high"), ("lo52", "52-week low"), ("ret_3m", "Return over 3 months %"), ("ret_6m", "Return over 6 months %"),
                   ("dist200", "Distance from 200-day average %"), ("rs_pct", "Relative strength percentile"), ("ind_pe", "Industry P/E"),
                   ("inst_pct", "Institutional holding %"), ("rotation", "Industry rotation"), ("stage", "Price stage")):
        if st.get(k) not in (None, ""):
            out.append(f"{lab}: {st[k]}")
    pro = [x for x in st.get("promoter") or [] if isinstance(x, dict)]
    if pro:
        out.append("Promoter holding % by quarter: " + "; ".join(f"{x.get('date')}: {x.get('promoter_pct')}" for x in pro[-4:]))
    if st.get("summary"):
        out.append(f"Company summary: {str(st['summary'])[:500]}")
    for e in (st.get("events") or [])[:6]:
        if isinstance(e, dict):
            out.append(f"Filing {e.get('date')}: {e.get('type')}: {str(e.get('text'))[:160]}")
    for b in (st.get("bulk_deals") or [])[:3]:
        out.append(f"Bulk deal: {json.dumps(b, ensure_ascii=False)[:200]}")
    nv = d.get("narrativ") or {}
    if nv.get("what"):
        out.append(f"What it does: {nv['what']}")
    g = nv.get("going") or {}
    if isinstance(g, dict) and g.get("text"):
        out.append(f"How it is going ({g.get('tone')}): {g['text']}")
    for x in nv.get("plans") or []:
        out.append(f"Plan: {x.get('text') if isinstance(x, dict) else x} (due {x.get('due') if isinstance(x, dict) else '-'})")
    for x in nv.get("risks") or []:
        out.append(f"Risk: {x}")
    for k, lv in (d.get("levels") or {}).items():
        if not isinstance(lv, dict):
            continue
        items = "; ".join(f"{i.get('n')}: {i.get('v')}" for i in (lv.get("items") or [])[:6] if isinstance(i, dict))
        out.append(f"Level {k} = {lv.get('name')} (grade {lv.get('t')}, score {lv.get('s')}): {lv.get('why')}. {items}")
    a = d.get("analyst") or {}
    if a:
        out.append(f"Analysts ({a.get('src')}, {a.get('asof')}): {a.get('n')} analysts, mix {a.get('mix')}, target mean {a.get('mean')}, "
                   f"low {a.get('low')}, high {a.get('high')}, upside {a.get('upside')}%")
    su = d.get("setup") or {}
    if su:
        out.append(f"Entry setup: buy between {su.get('lo')} and {su.get('hi')}, stop {su.get('stop')}, 50-day average {su.get('sma50')}; {su.get('note')}")
    dec = d.get("decision") or {}
    if dec.get("why"):
        out.append("Decision reasons: " + " | ".join(str(x) for x in dec["why"][:8]))
    return "\n".join(str(x) for x in out)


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


def main(model: str, limit: int = 30, full: bool = False) -> dict:
    picks = json.loads(Path("docs/data/picks.json").read_text())
    theses = json.loads(Path("docs/data/theses.json").read_text()) if Path("docs/data/theses.json").exists() else {}
    jobs = [(s, q) for s, qs in STOCK_QS.items() for q in qs] + [(None, q) for q in LIST_QS]
    rows = []
    for sym, q in jobs[:limit]:
        data = (full_sheet if full else sheet)(sym, picks, theses) if sym else ""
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
            # free plan: 8,000 tokens a minute per model; ~4 characters a token, plus up to 600 for the answer
            time.sleep(max(0.0, (len(prompt) / 4 + 600) / 7000 * 60 - secs))
        else:
            time.sleep(max(0.0, 4.5 - secs))  # Flash-Lite: 15 requests a minute
    ok = [r for r in rows if not r["error"]]
    secs = sorted(r["secs"] for r in ok)
    summary = {"model": model, "sheet": "full" if full else "short", "date": time.strftime("%Y-%m-%d"), "questions": len(rows), "answered": len(ok),
               "errors": len(rows) - len(ok), "median_secs": round(statistics.median(secs), 2) if secs else None,
               "p90_secs": secs[int(0.9 * (len(secs) - 1))] if secs else None, "max_secs": secs[-1] if secs else None,
               "stock_answers_with_numbers_not_in_data": sum(1 for r in ok if r.get("numbers_not_in_data")),
               "no_answer": sum(1 for r in ok if r.get("no_answer")),
               "list_filters_invalid": sum(1 for r in ok if r.get("filter_problem"))}
    OUT.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", model) + ("_full" if full else "")
    (OUT / f"ask_{name}.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
    print(json.dumps(summary))
    return summary


WORKER = os.environ.get("NARRATIV_API_URL", "https://narrativ.ajithnnaik.workers.dev")  # tasks/watch.md


def main_worker(model: str, limit: int = 30, start: int = 0) -> dict:
    """The same questions through the Worker's POST /ask (worker/ask.js): the model fetches what it needs with tools over our R2
    and D1 data, cites a field id for every number, and the Worker checks them. Output data/reader_test/ask_worker_<model>.json.
    start: the first question's index in the list (0-16 stock questions, 17-23 list questions); a run with start > 0 writes
    ask_worker_<model>_q<start>.json, so a one-question check (owner, 1 Dec 2026: "run only 1 question first") keeps the full
    run's file."""
    key = os.environ["NARRATIV_APP_KEY"]
    jobs = [(s, q) for s, qs in STOCK_QS.items() for q in qs] + [(None, q) for q in LIST_QS]
    rows = []
    for sym, q in jobs[start:start + limit]:
        t0 = time.time()
        try:
            r = requests.post(f"{WORKER}/ask", headers={"X-App-Key": key}, json={"q": q, "stock": sym, "model": model}, timeout=180)
            j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"error": f"HTTP {r.status_code}"}
        except (requests.RequestException, ValueError) as e:
            j = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        secs = round(time.time() - t0, 2)
        c = j.get("checks") or {}
        rows.append({"stock": sym, "q": q, "secs": secs, "worker_secs": j.get("secs"), "model": j.get("model"), "fell_back": j.get("fell_back"),
                     "error": j.get("error"), "answer": j.get("answer"), "cited": j.get("fields"), "tool_calls": j.get("tool_calls"),
                     "rounds": j.get("rounds"), "numbers_ok": c.get("numbers_ok"), "unmatched": c.get("unmatched"),
                     "uncited": c.get("uncited"), "cause_rule_ok": c.get("cause_rule_ok")})
        print(f"[ask-worker] {secs:5.1f}s {'ERR ' + str(j.get('error')) if j.get('error') else 'ok'} | rounds {j.get('rounds')} | "
              f"numbers_ok {c.get('numbers_ok')} | {sym or 'list'} | {q}", flush=True)
        # Groq free plan: 8,000 tokens a minute per model; a question with its tool results is a few thousand
        time.sleep(max(0.0, (30 if model.startswith("groq/") else 12) - secs))  # Gemini free: 15 requests a minute, 2-5 a question
    ok = [r for r in rows if not r["error"]]
    secs = sorted(r["secs"] for r in ok)
    cause = [r["cause_rule_ok"] for r in ok if r["cause_rule_ok"] is not None]
    summary = {"model": model, "engine": "worker", "date": time.strftime("%Y-%m-%d"), "questions": len(rows), "answered": len(ok),
               "errors": len(rows) - len(ok), "fell_back": sum(1 for r in rows if r["fell_back"]),
               "median_secs": round(statistics.median(secs), 2) if secs else None, "p90_secs": secs[int(0.9 * (len(secs) - 1))] if secs else None,
               "max_secs": secs[-1] if secs else None,
               "median_rounds": statistics.median([r["rounds"] for r in ok if r["rounds"]]) if ok else None,
               "numbers_ok": sum(1 for r in ok if r["numbers_ok"]), "numbers_checked": len(ok),
               "cause_rule_ok": f"{sum(cause)} of {len(cause)}" if cause else None,
               "tool_calls": sum(len(r["tool_calls"] or []) for r in ok)}
    OUT.mkdir(parents=True, exist_ok=True)
    name = "ask_worker_" + re.sub(r"[^A-Za-z0-9._-]+", "_", model) + (f"_q{start}" if start else "")
    (OUT / f"{name}.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    if "--worker" in sys.argv:
        start = int(sys.argv[sys.argv.index("--start") + 1]) if "--start" in sys.argv else 0
        a = [x for i, x in enumerate(sys.argv[1:], 1) if x not in ("--worker", "--start") and sys.argv[i - 1] != "--start"]
        main_worker(a[0], int(a[1]) if len(a) > 1 else 30, start)
        sys.exit(0)
    a = [x for x in sys.argv[1:] if x != "--full"]
    main(a[0], int(a[1]) if len(a) > 1 else 30, full="--full" in sys.argv)
