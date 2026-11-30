"""The app's 'Narrativ' sheet: a company's story in plain words, on one screen (owner, 25 Nov 2026; first version).

Who writes what (split agreed with the owner):
- What they do + How they make money: a free model (Gemini Flash-Lite 3.1, Gemma 4 as fallback; the reader keeps
  3.5 Flash-Lite and 3.8 Flash), from the company description and the plans already extracted. Written once per stock,
  rewritten yearly or when the description changes. `python -m narrativ.story --write` (story.yml, mornings IST when
  the free tier is least busy), resumable: stocks that matter first (Buys, candidates, the review queue, then rank).
- How it's going: code, from the latest results (profit and revenue vs the same quarter a year ago) and cash conversion
  (cash from operations / EBITDA over the full years; owner 26 Nov 2026, feedback #113).
- Plans to grow: Claude's dated drivers, else the reader's quoted plans; the model's plain rewording when it has one.
- What could go wrong: Claude's kill switches (researched stocks only in this version).
- In one line: the model's short label of what the company is ("A maker of motorcycles and scooters"), then code's phrase
  from today's stability / quality / valuation / momentum tiers (owner, 26 Nov 2026). The label is stored; the phrase is
  rebuilt every day, so the verdict never goes stale. Without a label, the phrase alone.
Story = Today + Next (owner, 29 Nov 2026): the app's "Story" button shows the one line, then Today (what, going; `money` is kept for older versions but no longer shown),
then Next (`next`, additive; every key optional, built by code from checked data only, left out when the data is missing):
- changing: Claude's dated drivers still ahead, soonest first, at most 4 (reader plans only where Claude has none).
- why: a company-wide sized target on record (revenue, profit, growth, margin, order book), verbatim, plus revenue growth now.
- trust: the promise record: delivered X of Y that came due, else too early with the first due date; one quote + source.
- price: the valuation level's tier name and multiple ("Deep value · P/E 22.8×"); price_tier: its tier number (app colour).
- watch: the next check (must-go-right, next results, our next review) and the kill switch.
- watch_red: red exchange filings of the last 90 days (newest first, at most 2), in short plain words.
Older app versions keep reading plans / risks, which stay.
Checks on model text: length caps (one screen), no number that is not in the facts, no banned jargon; a failed text is
not stored. Store: data/story.json (committed, small). The daily run puts `narrativ` on each dossier.
"""
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

API = "https://generativelanguage.googleapis.com/v1beta"
STORE = Path("data/story.json")
# Order is the owner's pick after the side-by-side test (--compare); STORY_MODELS (comma list) overrides it for a run.
MODELS = [m for m in os.environ.get("STORY_MODELS", "gemini-3.1-flash-lite,gemma-4-31b-it,gemma-4-26b-a4b-it,gemini-flash-lite-latest").split(",") if m]
COMPARE = ["gemma-4-31b-it", "gemini-3.1-flash-lite"]  # the side-by-side test (owner, 26 Nov 2026)
CAPS = {"what": 240, "money": 170, "plan": 80, "line": 120, "label": 60, "red": 160}
BANNED = re.compile(r"\b(AUM|capex|consolidated|EBITDA|PAT|YoY|QoQ|bps|basis points|guidance|guided|synerg\w*|leverag\w*|robust|"
                    r"diversified portfolio|value chain|end-to-end|solutions provider)\b", re.I)
EXAMPLE = {"what": "A microfinance company. It lends small amounts to women in villages and small towns so they can run a shop, "
                   "buy livestock or grow a small business. A fifth of its loans are now small-business and home loans.",
           "money": "Interest. It borrows from banks at a lower rate and lends at a higher one; the gap, less loans that go bad, is its profit.",
           "plans": ["Grow its loans by 20-25% this year", "Reach ₹32,000 crore of loans by 2030"]}


# ---------------------------------------------------------------- code-written sections
def inr(x: float) -> str:
    """Whole rupees in Indian grouping, as the app shows money: 130750 -> 1,30,750."""
    s = f"{abs(round(x)):d}"
    head, tail = s[:-3], s[-3:]
    while len(head) > 2:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    return ("-" if x < 0 else "") + (head + "," + tail if head else tail)


def cash_position(sym: str | None, root: Path = Path("data/financials"), lender: bool = False) -> str | None:
    """One statement on the cash position (feedback #155, owner 26 Nov 2026): cash and bank balances on the latest balance
    sheet filed, against the same date a year earlier, and borrowings beside them. Rule-built from the results filings
    (data/financials/<SYM>.json, consolidated when filed, else standalone); None when the balance sheet has no cash line."""
    if not sym:
        return None
    try:
        fin = json.loads((root / f"{sym}.json").read_text())
    except (OSError, ValueError):
        return None
    # metrics.series: one basis for every quarter (consolidated when filed for the latest), and filings in the wrong unit
    # corrected or left out (METROBRAND Sep-2025 was filed 100x too small; audit 26 Nov 2026)
    from narrativ.metrics import series
    q = (series(fin) or {}).get("q") or {}
    dates = [k for k in sorted(q) if ((q[k].get("bs") or {}).get("cash") is not None)]
    if not dates:
        return None
    k = dates[-1]
    b = q[k]["bs"]
    prev = (q.get(f"{int(k[:4]) - 1}{k[4:]}") or {}).get("bs") or {}
    prev = prev if prev.get("cash") is not None else None  # the same accounts a year earlier (same basis by construction)
    cr = lambda x: (x or 0) / 1e7  # noqa: E731  rupees -> crore
    cb, br = cr(b.get("cash")) + cr(b.get("bank_bal")), cr(b.get("borr_total"))
    d = datetime.strptime(k, "%Y-%m-%d")
    out = f"On {d.day} {d:%b %Y}, cash and bank balances were ₹{inr(cb)} cr"

    def chg(now, then):
        if not then:
            return None
        x = (now / then - 1) * 100
        return "about the same as" if abs(x) < 1 else f"{abs(x):.0f}% {'higher' if x > 0 else 'lower'} than"

    if prev:
        cb0, br0 = cr(prev.get("cash")) + cr(prev.get("bank_bal")), cr(prev.get("borr_total"))
        c = chg(cb, cb0)
        out += f", {c} a year earlier" if c else ""
        if br >= 1 and br0 >= 1:
            x = (br / br0 - 1) * 100
            out += (f"; borrowings were about the same at ₹{inr(br)} cr" if abs(x) < 1 else
                    f"; borrowings {'rose' if x > 0 else 'fell'} {abs(x):.0f}% to ₹{inr(br)} cr")
            r, r0 = cb / br * 100, cb0 / br0 * 100
            if not lender:  # a lender's borrowings fund its loans: cash against them says little (review 26 Nov 2026)
                out += f", so cash covers {r:.0f}% of them" + ("" if round(r) == round(r0) else f", {'up' if r > r0 else 'down'} from {r0:.0f}%")
        elif br >= 1:
            out += f"; borrowings ₹{inr(br)} cr"
    elif br >= 1:
        out += f"; borrowings ₹{inr(br)} cr"
    if br < 1 and b.get("borr_total") is not None:
        out += "; no borrowings"
    return out + "."


def going(m: dict, sym: str | None = None) -> dict | None:
    def v(k):
        x = m.get(k)
        # not meaningful (growth outside the cap, a tiny base) is left out, as in every other reader (metrics.val)
        return x.get("v") if isinstance(x, dict) and not x.get("nm") else None
    r, pr = v("rev_yoy_pct"), v("pat_yoy_pct")
    w = lambda x, what: f"{what} {'up' if x >= 0 else 'down'} {abs(x):.0f}%"  # noqa: E731
    parts = [w(pr, "Profit") if pr is not None else None, w(r, "revenue" if pr is not None else "Revenue") if r is not None else None]
    text = (" and ".join(x for x in parts if x) + " on the same quarter last year.") if (r is not None or pr is not None) else ""
    # feedback #113 (owner, 26 Nov 2026): cash conversion too, the same figure as the Quality tab's check (cash from
    # operations / EBITDA over the full years filed); not shown for lenders and insurers, where it does not apply
    from narrativ.funnel import cash_conversion
    cc, yrs = cash_conversion(m)
    if cc is not None:
        # feedback #155 (owner, 26 Nov 2026): say plainly whether profit turns into cash, with the cash conversion %
        lead = ("Profits are turning into cash" if cc >= 80 else "Most of the profit turns into cash" if cc >= 50 else
                "Only part of the profit turns into cash" if cc >= 0 else "Profits are not turning into cash: operations used cash")
        # feedback #355 (owner, 30 Nov 2026): the statement and the figure only, no formula in the text (the Quality tab and
        # the ratio sheet carry the formula)
        text += f" {lead}: {cc:.0f}% cash conversion" + (f" over {yrs} years" if yrs else "") + "."
    text = text.strip()
    cash = cash_position(sym, lender=m.get("kind") in ("bank", "nbfc", "insurance"))
    if cash:
        text += ("\n" if text else "") + cash
    if not text:
        return None
    g = pr if pr is not None else r
    tone = ("good" if g >= 0 else "bad") if g is not None else ("bad" if cc is not None and cc < 50 else "good")
    return {"text": text, "tone": tone}


def one_line(t) -> str | None:
    """Phrase set from the tiers (1 best .. 5 worst; 0 = not enough data)."""
    t = (list(t or []) + [0] * 7)[:7]
    st, q, va, mo = t[0], t[1], t[2], t[4]
    if not q and not va:
        return None
    biz = {1: "A strong business", 2: "A strong business", 3: "A decent business", 4: "A weak business", 5: "A weak business"}.get(q, "A business we can't judge yet")
    if st in (4, 5):
        biz += " with a shaky balance sheet"
    price = {1: " at a cheap price", 2: " at a cheap price", 3: " at a fair price", 4: " at a rich price", 5: " at a very rich price"}.get(va, "")
    good = q in (1, 2) or va in (1, 2)
    mood = {1: ", and the market is buying in.", 2: ", and the market is starting to notice.", 3: ", and the price is starting to move.",
            4: (", but the price is going nowhere yet." if good else ", and the price is going nowhere."),
            5: (", but the price is weak." if good else ", and the price is weak.")}.get(mo, ".")
    return biz + price + mood


def plans_of(sym: str, theses: dict, forward: dict) -> list[dict]:
    th = theses.get(sym) or {}
    out = [{"text": x.get("text"), "due": x.get("due"), "quote": x.get("quote"), "source": x.get("source")}
           for x in th.get("drivers") or [] if x.get("text")]
    if not out:
        f = forward.get(sym) or {}
        out = [{"text": x.get("text"), "due": x.get("due"), "quote": x.get("quote"), "source": f.get("url")}
               for x in f.get("items") or [] if x.get("kind") in ("guidance", "capacity", "order", "demand", "product") and x.get("text")]
    return out[:4]


def risks_of(sym: str, theses: dict) -> list[str]:
    return [x["text"] for x in (((theses.get(sym) or {}).get("scan") or {}).get("kill_switches") or []) if x.get("text")][:2]


# ---------------------------------------------------------------- model-written sections
def _nums(s) -> set:
    out = set()
    s = re.sub(r"\bFY\s?'?(\d{2})\b", lambda m: f"FY{m.group(1)} 20{m.group(1)}", str(s or ""), flags=re.I)  # "FY27" is also 2027
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", s):
        try:
            out.add(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def check(out: dict, facts_text: str) -> list[str]:
    """Problems with a model's answer (empty = keep it)."""
    have, bad = _nums(facts_text), []
    for k in ("what", "money"):
        s = str(out.get(k) or "").strip()
        if not s:
            bad.append(f"{k} empty")
        elif len(s) > CAPS[k]:
            bad.append(f"{k} too long ({len(s)})")
    for s in [out.get("what"), out.get("money")] + list(out.get("plans") or []):
        if BANNED.search(str(s or "")):
            bad.append(f"jargon: {BANNED.search(str(s)).group(0)}")
        for v in _nums(s):
            if v > 12 and v not in have and not any(abs(v - h) < 1 for h in have):
                bad.append(f"number not in facts: {v:g}")
    for s in out.get("plans") or []:
        if len(str(s)) > CAPS["plan"]:
            bad.append(f"plan too long ({len(str(s))})")
    return bad


def check_label(label, facts_text: str) -> list[str]:
    """The model's label of what the company is (start of the one-line); a bad label is dropped, the phrase stays alone."""
    s = str(label or "").strip().rstrip(".;:")
    if not s:
        return ["label empty"]
    bad = [b.replace("line", "label") for b in check_line(s, facts_text) if "too long" not in b]
    if len(s) > CAPS["label"]:
        bad.append(f"label too long ({len(s)})")
    if re.search(r"\b(strong|weak|cheap|rich|good|great|best|leading|undervalued)\b", s, re.I):
        bad.append("label judges")
    return bad


def line_of(label: str | None, phrase: str | None) -> str | None:
    """The one-line shown in the app: "A maker of motorcycles and scooters; a strong business at a cheap price, ..." """
    if not phrase:
        return None
    lab = str(label or "").strip().rstrip(".;:")
    return f"{lab}; {phrase[0].lower()}{phrase[1:]}" if lab else phrase


def check_line(line, facts_text: str) -> list[str]:
    """The model's one-line story (kept apart: a bad line is dropped, the code phrase stays)."""
    s, have, bad = str(line or "").strip(), _nums(facts_text), []
    if not s:
        return ["line empty"]
    if len(s) > CAPS["line"]:
        bad.append(f"line too long ({len(s)})")
    if BANNED.search(s):
        bad.append(f"jargon: {BANNED.search(s).group(0)}")
    if re.search(r"\b(buy|sell|must|should|will (?:rise|double|grow)|multibagger|guaranteed?)\b", s, re.I):
        bad.append("advice or prediction")
    for v in _nums(s):
        if v > 12 and v not in have and not any(abs(v - h) < 1 for h in have):
            bad.append(f"number not in facts: {v:g}")
    return bad


def prompt(name: str, industry: str | None, desc: str, plans: list[dict], verdict: str | None = None, fix: str | None = None) -> str:
    return f"""You write the 'story' sheet of an Indian stock app for ordinary people who are not investors.
Write like this example (another company), same length and style: {json.dumps(EXAMPLE, ensure_ascii=False)}
Rules: plain everyday words; say concretely what it sells and to whom; no jargon (never: AUM, capex, consolidated, EBITDA,
guidance, leverage, synergy, robust, value chain); if a technical word is unavoidable, explain it in 2-3 words in brackets;
do not copy the description's wording; do not praise, predict or advise; use only facts below; never add a number that is not below.
Company: {name} ({industry or 'industry not known'})
Description: {desc}
Plans management stated: {json.dumps([p['text'] for p in plans], ensure_ascii=False)}
Our verdict in words (do not change its judgement, do not add one): {verdict or 'none'}
Return JSON only: {{"what": "max {CAPS['what']} characters", "money": "max {CAPS['money']} characters",
"plans": ["each plan above reworded plainly, max {CAPS['plan']} characters, keep its numbers and dates, at most 2"],
"label": "what the company is, 3 to 8 plain words starting with A or An, max {CAPS['label']} characters, e.g. 'A maker of motorcycles and scooters'; no judgement"}}""" + (f"\nYour last answer broke these limits; rewrite shorter: {fix}" if fix else "")


_QUOTA = []


def _count(model: str, chars: int, status: int) -> None:
    """The story job's calls in the reader's per-model day count (data/reader/usage.json): both share the free allowance of
    the same Pacific day (quota.py). Accounting only; a failure here never stops a sheet."""
    try:
        if not _QUOTA:
            from narrativ.quota import Quota
            _QUOTA.append(Quota())
        from narrativ.quota import tokens
        _QUOTA[0].count(model, tokens(chars, 600), refused=status == 429)
    except Exception as e:  # noqa: BLE001
        print(f"[story] usage count: {str(e)[:60]}")


def ask(key: str, model: str, text: str) -> tuple[dict | None, str | None]:
    import requests
    body = {"contents": [{"parts": [{"text": text}]}], "generationConfig": {"temperature": 0.2}}
    if not model.startswith("gemma"):
        body["generationConfig"]["responseMimeType"] = "application/json"
    for wait in (0, 15, 45):  # 503 = the free model is busy: wait and try again
        time.sleep(wait)
        try:
            r = requests.post(f"{API}/models/{model}:generateContent", headers={"x-goog-api-key": key}, json=body, timeout=180)
        except requests.RequestException as e:
            return None, f"request: {str(e)[:80]}"
        if r.status_code != 503:
            break
    _count(model, len(text), r.status_code)
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    try:
        # Gemma 4 can return its thinking as a first part (thought=true): use the answer parts only
        parts = r.json()["candidates"][0]["content"]["parts"]
        t = "".join(p.get("text", "") for p in parts if not p.get("thought")) or "".join(p.get("text", "") for p in parts)
        return json.loads(t[t.find("{"): t.rfind("}") + 1]), None
    except Exception as e:  # noqa: BLE001  keep the start of the answer so a format problem can be seen in the test file
        raw = ""
        try:
            raw = json.dumps(r.json()["candidates"][0]["content"]["parts"])[:160]
        except Exception:  # noqa: BLE001
            pass
        return None, f"parse: {str(e)[:40]} | {raw}"


def attempt(key: str, m: str, p: dict, desc: str, plans: list[dict], facts: str, verdict: str | None):
    """One model's answer for one stock, checked; when the only problems are lengths, one more try asking it to shorten."""
    out, err = ask(key, m, prompt(p.get("n") or p["s"], p.get("i"), desc, plans, verdict))
    if err:
        return None, [], err
    bad = check(out or {}, facts)
    if bad and all("too long" in b for b in bad):
        time.sleep(4)
        out2, err2 = ask(key, m, prompt(p.get("n") or p["s"], p.get("i"), desc, plans, verdict, fix="; ".join(bad)))
        if not err2:
            bad2 = check(out2 or {}, facts)
            if not bad2:
                return out2, [], None
    return out, bad, None


def compare(n: int = 30) -> None:
    """Side-by-side test (owner, 26 Nov 2026): the same stocks written by each COMPARE model, checks applied, nothing stored
    in the sheets. Output data/story_compare.json for the review board."""
    key = os.environ["GEMINI_API_KEY"]
    picks = json.loads(Path("docs/data/picks.json").read_text())
    theses = json.loads(Path("docs/data/theses.json").read_text()) if Path("docs/data/theses.json").exists() else {}
    forward = (json.loads(Path("docs/data/forward.json").read_text()) if Path("docs/data/forward.json").exists() else {}).get("stocks", {})
    rows = sorted([p for p in picks["picks"] if not p.get("out")], key=lambda p: (p.get("rk") or 10 ** 6, -(p.get("pr") or 0)))
    out, t0 = {"date": str(date.today()), "models": COMPARE, "stocks": []}, time.time()
    for p in rows:
        if len(out["stocks"]) >= n or time.time() - t0 > 35 * 60:
            break
        f = Path(f"docs/data/fin/{p['s']}.json")
        desc = ((json.loads(f.read_text()).get("stock") or {}).get("summary") or "").strip() if f.exists() else ""
        if len(desc) < 60:
            continue
        plans = plans_of(p["s"], theses, forward)
        facts = desc + " " + " ".join(f"{x['text']} {x.get('due') or ''}" for x in plans) + " " + (p.get("n") or "")
        verdict = one_line(p.get("t"))
        row = {"s": p["s"], "n": p.get("n"), "i": p.get("i"), "verdict": verdict, "by": {}}
        for m in COMPARE:
            t1 = time.time()
            a, bad, err = attempt(key, m, p, desc, plans, facts, verdict)
            row["by"][m] = {"secs": round(time.time() - t1, 1), "error": err, "held": bad,
                            "label_held": check_label((a or {}).get("label"), facts) if a else None,
                            "line": line_of((a or {}).get("label"), verdict),
                            **{k: (a or {}).get(k) for k in ("what", "money", "plans", "label")}}
            time.sleep(4)
        out["stocks"].append(row)
        print(f"[story] compare {p['s']}: " + ", ".join(f"{m} {'ok' if not r['error'] and not r['held'] else (r['error'] or 'held')}" for m, r in row["by"].items()))
    Path("data/story_compare.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))


def _load() -> dict:
    return json.loads(STORE.read_text()) if STORE.exists() else {"stocks": {}}


def write(max_minutes: float = 30, limit: int = 300) -> None:
    """Write the business sections for stocks that have none (or a changed description / older than a year), in priority order."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        print("[story] no GEMINI_API_KEY")
        return
    st, today, t0 = _load(), str(date.today()), time.time()
    picks = json.loads(Path("docs/data/picks.json").read_text())
    theses = json.loads(Path("docs/data/theses.json").read_text()) if Path("docs/data/theses.json").exists() else {}
    forward = (json.loads(Path("docs/data/forward.json").read_text()) if Path("docs/data/forward.json").exists() else {}).get("stocks", {})
    queue = [x.get("symbol") for x in (json.loads(Path("docs/data/queue.json").read_text()).get("items") or [])] if Path("docs/data/queue.json").exists() else []
    rows = [p for p in picks["picks"] if not p.get("out")]
    first = set(queue) | {p["s"] for p in rows if p.get("dc") in ("Buy", "Strong Buy") or p.get("cand")} | set(picks.get("top10") or [])
    order = sorted(rows, key=lambda p: (p["s"] not in first, p.get("rk") or 10 ** 6, -(p.get("pr") or 0)))
    done = errs = held = 0
    dead: set = set()
    for p in order:
        if done >= limit or time.time() - t0 > max_minutes * 60:
            break
        sym = p["s"]
        f = Path(f"docs/data/fin/{sym}.json")
        if not f.exists():
            continue
        desc = ((json.loads(f.read_text()).get("stock") or {}).get("summary") or "").strip()
        if len(desc) < 60:
            continue
        old = st["stocks"].get(sym) or {}
        # rewritten when the description changes, after a year, or once for sheets written before labels (26 Nov 2026)
        plans = plans_of(sym, theses, forward)
        # also rewritten when management's plans changed since (stored rewordings are of the old plans; audit 26 Nov 2026)
        same_plans = old.get("plans_src") == [x["text"] for x in plans] or ("plans_src" not in old and not plans)
        if old.get("desc_len") == len(desc) and str(old.get("date", "")) > str(int(today[:4]) - 1) + today[4:] and "label_tried" in old \
                and (same_plans or "plans_src" not in old):
            continue
        facts = desc + " " + " ".join(f"{x['text']} {x.get('due') or ''}" for x in plans) + " " + (p.get("n") or "")  # due dates: "by March 2027"
        verdict = one_line(p.get("t"))
        for m in [x for x in MODELS if x not in dead]:
            out, bad, err = attempt(key, m, p, desc, plans, facts, verdict)
            if err:
                errs += 1
                if err in ("HTTP 429", "HTTP 404"):
                    dead.add(m)  # out of today's allowance (or gone): skip it for the rest of the run
                continue
            if bad:
                held += 1
                st.setdefault("held", {})[sym] = {"model": m, "date": today, "why": bad[:4]}
                continue
            paired = pair_plans(plans, [str(x).strip() for x in (out.get("plans") or [])], n=4)
            st["stocks"][sym] = {"what": out["what"].strip(), "money": out["money"].strip(),
                                 "plans": [{"src": x["text"], "text": y["text"]} for x, y in zip(plans, paired) if y["text"] != x["text"]][:2],
                                 "plans_src": [x["text"] for x in plans],
                                 "model": m, "date": today, "desc_len": len(desc), "label_tried": True}
            if out.get("label") and not check_label(out["label"], facts):
                st["stocks"][sym]["label"] = str(out["label"]).strip().rstrip(".;:")
            st.get("held", {}).pop(sym, None)
            done += 1
            break
        if len(dead) == len(MODELS):
            print("[story] every model is out of today's allowance")
            break
        time.sleep(4)
        if done and done % 10 == 0:
            STORE.write_text(json.dumps(st, ensure_ascii=False, indent=0, sort_keys=True))
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(st, ensure_ascii=False, indent=0, sort_keys=True))
    print(f"[story] wrote {done}, held {held} (failed checks), {errs} model errors; {len(st['stocks'])} stored; {time.time() - t0:.0f}s")


# ---------------------------------------------------------------- pairing a reworded plan with its source
_STOP = {"the", "a", "an", "of", "in", "to", "by", "and", "for", "on", "at", "its", "with", "from", "into", "over", "per", "as"}


def _words(s) -> set:
    return {w for w in re.findall(r"[a-z]+", str(s or "").lower()) if len(w) > 2 and w not in _STOP}


def pair_plans(plans: list[dict], plain: list, n: int = 2) -> list[dict]:
    """[{text, due}] for the first n source plans, each with the model's plain rewording only when that rewording is of
    this plan (audit 26 Nov 2026: the model picks and reorders plans, so pairing by list position put "1,500 crore by
    2030" beside a March 2027 due date). A rewording is of a plan when it was stored with that plan's text ("src"), or,
    for sheets stored before, when every number in it is in the plan (its text and due date) and they share words.
    Anything else shows the plan's own words."""
    cands = []
    for x in plain or []:
        if isinstance(x, dict):
            cands.append((str(x.get("text") or "").strip(), x.get("src")))
        elif x:
            cands.append((str(x).strip(), None))
    used, out = set(), []
    for x in plans[:n]:
        src = x.get("text") or ""
        have = _nums(f"{src} {x.get('due') or ''}")
        best, score = None, 0.0
        for i, (t, s0) in enumerate(cands):
            if i in used or not t:
                continue
            if s0 is not None:
                if s0 == src:
                    best, score = i, 2.0
                    break
                continue
            big = {v for v in _nums(t) if v > 12}
            if not all(any(abs(v - h) < 1 for h in have) for v in big):
                continue
            a, b = _words(t), _words(src)
            ov = len(a & b) / max(1, min(len(a), len(b)))
            if ov >= 0.25 and ov > score:
                best, score = i, ov
        if best is not None:
            used.add(best)
        out.append({"text": cands[best][0] if best is not None else src, "due": x.get("due")})
    return out


# ---------------------------------------------------------------- the Next block (owner, 29 Nov 2026)
# Every line is built here by code from checked data (Claude's verified research, the reader's quoted plans only where
# Claude has none, the valuation level, the results calendar); a line whose data is missing is left out, never filled.
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WHY_MEASURES = ["revenue", "ebitda", "pat", "growth", "margin", "order_book", "aum"]  # targets that size the business, in this order
MONEY_UNITS = {"cr", "crore", "crores", "₹ cr", "rs cr", "inr cr"}
RESOLVED = ("delivered", "beat", "partly", "missed", "delayed")  # promises that came due (verify.py's credibility set)


def month(iso) -> str | None:
    """'2027-03-31' -> 'Mar 2027'."""
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return None
    return f"{MONTHS[d.month - 1]} {d.year}"


def _ahead(iso, today: date) -> bool:
    try:
        return date.fromisoformat(str(iso)[:10]) >= today
    except ValueError:
        return False


def _sentence(s) -> str:
    s = str(s or "").strip()
    return s if not s or s[-1] in ".!?…" else s + "."


def changing_of(sym: str, theses: dict, forward: dict, plain: list, today: date) -> list[dict]:
    """What's changing: Claude's dated drivers still ahead, soonest first, at most 4 (the reader's quoted plans only when
    Claude has no drivers, as for plans_of); undated ones only when none is dated. The model's plain rewording when it has one."""
    th = theses.get(sym) or {}
    rows = [{"text": x.get("text"), "due": x.get("due")} for x in th.get("drivers") or [] if x.get("text")]
    if not rows:
        f = forward.get(sym) or {}
        rows = [{"text": x.get("text"), "due": x.get("due")} for x in f.get("items") or []
                if x.get("kind") in ("guidance", "capacity", "order", "demand", "product") and x.get("text")]
    dated = sorted((x for x in rows if x["due"] and _ahead(x["due"], today)), key=lambda x: str(x["due"])[:10])
    pick = dated or [x for x in rows if not x["due"]]
    return pair_plans(pick[:4], plain, n=4)


def why_of(sym: str, theses: dict, forward: dict, metrics: dict, today: date) -> dict | None:
    """Why it matters: a company-wide target with a size (revenue, profit, growth, margin, order book) that management put on
    record and is still ahead, in its verified words; beside it, revenue growth now (the figure "How it's going" uses).
    None when there is no sized target. The reader's guidance only when Claude has no drivers for the stock."""
    th = theses.get(sym) or {}
    cands = []
    for x in th.get("drivers") or []:
        tg = x.get("target") or {}
        if x.get("text") and tg.get("of") == "company" and tg.get("measure") in WHY_MEASURES and (not x.get("due") or _ahead(x["due"], today)):
            cands.append((WHY_MEASURES.index(tg["measure"]), str(x.get("due") or "9999"), x.get("text"), x.get("quote"), x.get("source")))
    for x in th.get("promises") or []:
        tg = x.get("target") or {}
        if x.get("promise") and x.get("status") in ("pending", "raised") and tg.get("of") == "company" and tg.get("measure") in WHY_MEASURES \
                and (not x.get("due") or _ahead(x["due"], today)):
            cands.append((WHY_MEASURES.index(tg["measure"]), str(x.get("due") or "9999"), x.get("promise"), x.get("quote"), x.get("source")))
    if not cands and not th.get("drivers"):
        f = forward.get(sym) or {}
        for x in f.get("items") or []:
            if x.get("kind") == "guidance" and x.get("text") and x.get("value") is not None and str(x.get("unit") or "").strip().lower() in MONEY_UNITS \
                    and (not x.get("due") or _ahead(x["due"], today)):
                cands.append((0, str(x.get("due") or "9999"), x.get("text"), x.get("quote"), f.get("url")))
    if not cands:
        return None
    _, _, text, quote, src = sorted(cands, key=lambda c: (c[0], c[1]))[0]
    r = metrics.get("rev_yoy_pct")
    r = r.get("v") if isinstance(r, dict) and not r.get("nm") else None
    out = {"text": _sentence(text) + (f" Revenue today: {'up' if r >= 0 else 'down'} {abs(r):.0f}% on the same quarter last year." if r is not None else "")}
    if quote and src:
        out |= {"quote": quote, "source": src}
    return out


def trust_of(sym: str, theses: dict, today: date) -> dict | None:
    """Can we trust it: management's promise record (the promises the app's Promises card shows). Delivered X of Y once any
    came due; else too early, with the first due date. One verbatim quote and its source."""
    proms = [p for p in (theses.get(sym) or {}).get("promises") or [] if p.get("promise")]
    if not proms:
        return None
    due = [p for p in proms if p.get("status") in RESOLVED]
    n = len(proms)
    if due:
        kept = sum(p["status"] in ("delivered", "beat") for p in due)
        extra = [f"{c} {w}" for c, w in ((sum(p["status"] == "partly" for p in due), "partly"), (sum(p["status"] == "delayed" for p in due), "late"),
                                         (sum(p["status"] == "missed" for p in due), "missed")) if c]
        rest = n - len(due)
        text = (f"Delivered {kept} of {len(due)} promise{'s' if len(due) != 1 else ''} that came due" + (f" ({', '.join(extra)})" if extra else "")
                + (f"; {rest} more {'are' if rest != 1 else 'is'} still open." if rest else "."))
        last = max(due, key=lambda p: str(p.get("due") or ""))
        upd = [u for u in last.get("updates") or [] if u.get("quote") and u.get("source")]
        q = (upd[-1].get("quote"), upd[-1].get("source")) if upd else (last.get("quote"), last.get("source"))
    else:
        dues = sorted(str(p["due"])[:10] for p in proms if p.get("due") and month(p["due"]))
        word = f"{n} promise{'s' if n != 1 else ''} on record"
        if not dues:
            text = f"Too early: {word}, none with a date yet."
        elif _ahead(dues[0], today):
            text = f"Too early: {word}, " + (f"the first due {month(dues[0])}." if n > 1 else f"due {month(dues[0])}.")
        else:
            text = f"Not checked yet: {word}; " + (f"the first was due {month(dues[0])}." if n > 1 else f"it was due {month(dues[0])}.")
        first = min(proms, key=lambda p: str(p.get("due") or "9999"))
        q = (first.get("quote"), first.get("source"))
    out = {"text": text}
    if q[0] and q[1]:
        out |= {"quote": q[0], "source": q[1]}
    return out


def price_of(val: dict | None) -> str | None:
    """Price (owner, 29 Nov 2026): the valuation level's tier name and the multiple it judged, as the app writes multiples:
    "Deep value · P/E 22.8×". None when the level has no name, metric or value, or no tier (0, "Not enough data": a
    grey label says nothing about the price, so the row is hidden)."""
    val = val or {}
    name, metric, v = val.get("name"), val.get("metric"), val.get("mval")
    if not name or not metric or not isinstance(v, (int, float)) or val.get("t") not in (1, 2, 3, 4, 5):
        return None
    return f"{name} · {metric} {v:.1f}×"


def watch_of(sym: str, theses: dict, stock: dict | None, scan: dict | None, today: date) -> dict | None:
    """Watch: the next check still ahead (Claude's must-go-right with the filing it is checked in, else the next results
    date, else our next review of the story; never the soonest change, which What's changing already lists) and what breaks the story (Claude's kill switch)."""
    th = theses.get(sym) or {}
    sc = th.get("scan") or th.get("scan_raw") or {}
    out = {}
    mg = sorted((x for x in sc.get("must_go_right") or [] if x.get("text") and x.get("due") and _ahead(x["due"], today)), key=lambda x: str(x["due"]))
    nr = (stock or {}).get("next_results") or {}
    if mg:
        x = mg[0]
        out = {"next": x["text"] + (f" ({x['check']})" if x.get("check") else ""), "due": str(x["due"])[:10]}
    elif nr.get("date") and _ahead(nr["date"], today):
        out = {"next": "Next results", "due": str(nr["date"])[:10]}
    elif (sn := (scan or {}).get("next")) and _ahead(sn, today):
        out = {"next": "Our next review of this story", "due": str(sn)[:10]}
    ks = [x for x in sc.get("kill_switches") or [] if x.get("text")]
    if ks:
        out["breaks"] = ks[0]["text"]
        if ks[0].get("due") and month(ks[0]["due"]):
            out["breaks_due"] = str(ks[0]["due"])[:10]
    return out or None


RED_DAYS = 90
_INFORMED = re.compile(r"^.*?\bhas\s+(?:informed|intimated)\s+the\s+Exchanges?\s+(?:about|regarding|that|of)\s+", re.I)
_OAI = re.compile(r"US\s?FDA\s+Inspection\s+(?:at|of)\s+the\s+(?:facility|plant|site|unit)\s+of\s+(.+?)\s+as\s+OAI\b", re.I)


def red_line(text: str) -> str:
    """A red exchange filing in short plain words: a known pattern rewritten by code (US FDA OAI), otherwise the filing's
    subject without "<Company> has informed the Exchange about"."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    m = _OAI.search(t)
    if m:
        fac = re.sub(r"\((?:the\s+)?Company'?s\s+Subsidiary\)", "(a subsidiary)", m.group(1).strip(), flags=re.I)
        return f'US FDA rated the inspection of {fac} "Official Action Indicated", the worst of three ratings.'
    t = _INFORMED.sub("", t)
    if len(t) > CAPS["red"]:  # a long filing subject: its start, cut at a word, so the Watch row stays short
        t = t[:CAPS["red"]].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    return _sentence(t[:1].upper() + t[1:]) if t else ""


def watch_red(stock: dict | None, today: date) -> list[dict]:
    """Red exchange filings of the last RED_DAYS days (stock.events, sev red), newest first, at most 2: text, date, url."""
    out = []
    for e in sorted(((stock or {}).get("events") or []), key=lambda e: str(e.get("date") or ""), reverse=True):
        try:
            d = date.fromisoformat(str(e.get("date"))[:10])
        except ValueError:
            continue
        if e.get("sev") != "red" or not e.get("text") or not 0 <= (today - d).days <= RED_DAYS:
            continue
        t = red_line(e["text"])
        if t and t not in [x["text"] for x in out]:
            out.append({"text": t, "date": str(d), **({"url": e["url"]} if e.get("url") else {})})
        if len(out) == 2:
            break
    return out


def next_of(sym: str, theses: dict, forward: dict, metrics: dict, plain: list, levels: dict | None, stock: dict | None,
            scan: dict | None, today: date) -> dict | None:
    ch = changing_of(sym, theses, forward, plain, today)
    out = {"changing": ch, "why": why_of(sym, theses, forward, metrics, today), "trust": trust_of(sym, theses, today),
           "price": price_of((levels or {}).get("val")), "watch_red": watch_red(stock, today), "watch": watch_of(sym, theses, stock, scan, today)}
    out = {k: v for k, v in out.items() if v}
    t = ((levels or {}).get("val") or {}).get("t")
    if out.get("price") and isinstance(t, int):
        out["price_tier"] = t  # the valuation tier (1 best .. 5 worst, 0 not enough data): the app colours the tier name with it
    return out or None


# ---------------------------------------------------------------- the dossier field
def sheet(sym: str, row: dict, metrics: dict, summary: str | None, theses: dict, forward: dict, st: dict | None = None,
          levels: dict | None = None, stock: dict | None = None, scan: dict | None = None, today: date | None = None) -> dict | None:
    st = st if st is not None else _load()
    w = (st.get("stocks") or {}).get(sym) or {}
    plans = plans_of(sym, theses, forward)
    pl = pair_plans(plans, w.get("plans") or [])
    what = w.get("what")
    if not what and summary:
        what = re.split(r"(?<=[.!?])\s", summary.strip())[0][:CAPS["what"]]  # first sentence of the description until the model writes it
    out = {"what": what, "money": w.get("money"), "going": going(metrics, sym), "plans": pl, "risks": risks_of(sym, theses),
           "one_line": line_of(w.get("label"), one_line(row.get("t"))), "written": w.get("date"), "plain": bool(w)}
    nx = next_of(sym, theses, forward, metrics, w.get("plans") or [], levels, stock, scan, today or date.today())
    if nx:
        out["next"] = nx
    return out if any(out[k] for k in ("what", "going", "one_line")) else None


if __name__ == "__main__":
    if "--write" in sys.argv:
        write()
    elif "--compare" in sys.argv:
        compare(int(os.environ.get("STORY_COMPARE_N") or 30))
