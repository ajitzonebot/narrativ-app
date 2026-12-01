"""Lane P: why the price is down, read by the free models first (owner, 1 Dec 2026: "yes do it, make sure this change doesnt
affect anything, make entire code aligned with this new PR", on the plan "price-break looks by the free lane: Claude gets only
Buys and candidates, falls where two free models disagree, or ones still unexplained after the 30-day look").

An unexplained fall (narrativ/pricebreak.py; RULES.md "Why the price is down", information only: no score, tier, gate or
decision reads it) used to go to Claude as a price_break item, and again at each look of narrativ/pblooks.py (7, 14 and 30
days after it was first listed). Now the reader job (narrativ/reader.py daily) reads it first, once the daily run has listed
it (docs/data/price_breaks.json) and the research packs job has built its pack:

  when    a fall with no research in its window yet, or whose next look is due (pblooks.state, counting this lane's answers
          like Claude's research)
  read    what its pack lists with a link (documents, filings, events; requeue.pb_readable), at most DOCS documents of at
          most DOC_CHARS characters each. A pack with nothing to read: the answer is "still unknown" by code, with nothing
          read (`read` empty, model "code"), so the look is done without a model call.
  ask     Gemma (reader.CHECK_LANE) and Flash-Lite (reader.LITE_LANE), each once, with the same PROMPT: the cause (one of
          pricebreak.CAUSES) and a quote. A cause other than "still unknown" counts only with a quote found word for word
          in the document it names; otherwise that model's answer is "still unknown".
  route   `claude: true` (the feed serves the item to Claude with this answer attached) for a Buy or Buy candidate, when the
          two models name different causes, or when the third look is still unknown. Otherwise the answer stands: the daily
          build shows it in the Momentum line as read by a free AI model, not confirmed by Narrativ.ai.

Answers: docs/data/pb_free.json {"date", "stocks": {symbol: {date, since, look, cause, why, quote, source, read, models,
answers, agree, claude, claude_why}}}. Claude's own price_break research (theses.json) always wins when newer.
"""
import json
import re
import time
from datetime import date, datetime
from pathlib import Path

from narrativ import pblooks as PL
from narrativ.verify import quoted_in

FREE = Path("docs/data/pb_free.json")
BREAKS = Path("docs/data/price_breaks.json")
PACKS = Path("docs/data/packs")
CAUSES = ("real problem", "sentiment", "market", "still unknown")  # = pricebreak.CAUSES (pricebreak imports pandas)
BUY = ("Strong Buy", "Buy")
DOCS, DOC_CHARS = 3, 12_000     # per fall: documents read and characters of each (Gemma's minute allows ~15,000 tokens)
CALLS = 80                      # falls asked a day (each one Gemma call and one Flash-Lite call)
RESERVE = 60                    # calls of a model's day allowance the lane leaves for the other lanes and the story job
WAIT_DAYS = 2                   # the feed holds a non-Buy fall this long for the lane, then serves it to Claude as before
BY_CODE = "code"

PROMPT = """A listed Indian company's share price fell. {line}
Below are the company's filings and documents since the fall began ({since}). Say why the price fell, using only these
documents.
- cause: "real problem" (something in the business or its governance: lost customer, plant shutdown, regulator, accounting,
  management), "sentiment" (the business is unchanged: selling after a peer's or sector's news, a rumour, index exclusion, a
  large holder exiting), "market" (the fall is the wider market or the stock's theme), or "still unknown" (nothing in these
  documents explains it). A fall that only coincides with a filing is "still unknown" unless the document ties the two.
- why: one plain line; numbers only if they are in the quote.
- quote: the sentence(s) that show the cause, copied exactly as written, character for character; empty for still unknown.
- doc: the number of the document the quote is from (1, 2, ...); 0 for still unknown.
Reply with one JSON object only: {{"cause": "...", "why": "...", "quote": "...", "doc": 0}}

{docs}
"""


def _d(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def _load(p: Path, default):
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except (ValueError, OSError):
        return default


def latest(research: dict | None, free: dict | None) -> dict | None:
    """The newer of Claude's price_break research and this lane's answer (Claude's on a tie); the lane's carries by="free"."""
    if not free or free.get("cause") not in CAUSES:
        return research
    if research and str(research.get("date") or "")[:10] >= str(free.get("date") or "")[:10]:
        return research
    return {**free, "by": "free"}


def current(entry: dict | None, since: str | None) -> dict | None:
    """The lane's answer when it is about this fall (the same window start)."""
    if not entry or not since or str(entry.get("since") or "")[:10] != str(since)[:10]:
        return None
    return entry


def urls(pack: dict | None) -> list[tuple[str, str]]:
    """(url, kind) of what the pack lists with a link: documents, then filings, then events (requeue.pb_readable's keys)."""
    out, seen = [], set()
    for k in ("documents", "filings", "events"):
        for x in (pack or {}).get(k) or []:
            u = str((x or {}).get("url") or "")
            if u.startswith("http") and u not in seen:
                seen.add(u)
                out.append((u, (x or {}).get("kind") or k.rstrip("s")))
    return out


def parse(text: str | None) -> dict | None:
    """The first JSON object in a model's reply (Gemma may add words around it)."""
    t = str(text or "")
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        v = json.loads(t[i:j + 1])
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def checked(ans: dict | None, texts: list[tuple[str, str]], model: str) -> dict | None:
    """A model's answer kept: cause in CAUSES; a cause other than still unknown needs its quote word for word in the document
    it names (else it is read as still unknown). texts: [(url, text)]."""
    if not ans or ans.get("cause") not in CAUSES:
        return None
    c, q = ans["cause"], str(ans.get("quote") or "").strip()
    why = re.sub(r"\s+", " ", str(ans.get("why") or "")).strip()[:300]
    if c == "still unknown":
        return {"cause": c, "why": why or "nothing in the documents read explains the fall", "model": model}
    try:
        n = int(ans.get("doc") or 0) - 1
    except (TypeError, ValueError):
        n = -1
    where = [texts[n]] if 0 <= n < len(texts) else texts
    hit = next((u for u, t in where if q and quoted_in(q, t)), None)
    if not hit:
        return {"cause": "still unknown", "why": "the model's quote was not found in the document", "model": model,
                "rejected": c}
    return {"cause": c, "why": why, "quote": q, "source": hit, "model": model}


def decide(answers: list[dict], buy: bool, look: int | None) -> dict:
    """The lane's result from the kept answers: the cause both name (or the one answer), agree, and whether Claude must look
    (claude_why: a Buy or candidate, the models disagree, the third look still unknown, no model answered)."""
    causes = [a["cause"] for a in answers]
    agree = len(set(causes)) == 1 if len(causes) >= 2 else None
    pick = next((a for a in answers if a["cause"] != "still unknown"), answers[0] if answers else None)
    if len(set(causes)) > 1:
        pick = answers[0]
    res = {k: (pick or {}).get(k) for k in ("cause", "why", "quote", "source")}
    res = {k: v for k, v in res.items() if v}
    res.setdefault("cause", "still unknown")
    why = [w for w, on in (("a Buy or Buy candidate", buy), ("the two free models disagree", agree is False),
                           ("still unknown at the last look", res["cause"] == "still unknown" and look == len(PL.LOOK_DAYS)),
                           ("no free model answered", not answers)) if on]
    return {**res, "agree": agree, "claude": bool(why), "claude_why": "; ".join(why) or None,
            "models": [a["model"] for a in answers], "answers": [{k: a.get(k) for k in ("model", "cause", "rejected") if a.get(k)}
                                                                for a in answers]}


def due(fall: dict, research: dict | None, free: dict | None, today: date) -> tuple[bool, int | None]:
    """(read now, look number): a fall with no answer in its window, or whose next look is due."""
    looks = fall.get("looks")
    since = str((fall.get("window") or [None])[0] or (looks or {}).get("since") or "")[:10]
    have = latest(research, current(free, since))
    in_window = have and since and str(have.get("date") or "")[:10] >= since
    st = PL.state(looks, have, today) if looks else None
    if not in_window:
        return True, None
    if st and st.get("due"):
        return True, PL.look_number(st)
    return False, None


def _gemini(key: str, model: str, prompt: str, json_mode: bool) -> str | None:
    import requests

    from narrativ import reader as R
    cfg = {"temperature": 0, **({"responseMimeType": "application/json"} if json_mode else {})}
    try:
        r = requests.post(f"{R.API}/models/{model}:generateContent", headers={"x-goog-api-key": key}, timeout=(30, 180),
                          json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": cfg})
    except requests.RequestException:
        return None
    if r.status_code != 200:
        return None
    try:
        parts = r.json()["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, ValueError):
        return None
    return "".join(p.get("text", "") for p in parts if not p.get("thought")) or "".join(p.get("text", "") for p in parts)


def run(key: str, lock, stop_at: float, ns_box: list, log: dict, quota, ask=None, today: date | None = None,
        lanes: dict | None = None) -> dict:
    """Read the falls that are due (see the module note); writes docs/data/pb_free.json. `ask(model, prompt)` -> reply text
    (tests pass a stub); `lanes` {"gemma": [...], "lite": [...]} resolved model ids."""
    from narrativ import packs
    from narrativ import reader as R
    from narrativ.quota import tokens
    today = today or datetime.now(R.IST).date()
    falls = (_load(BREAKS, {}) or {}).get("items") or []
    theses = _load(Path("docs/data/theses.json"), {})
    picks = {p.get("s"): p for p in (_load(Path("docs/data/picks.json"), {}) or {}).get("picks") or []}
    doc = _load(FREE, {}) or {}
    out = doc.get("stocks") or {}
    lanes = lanes or {"gemma": R.CHECK_LANE, "lite": R.LITE_LANE}
    for fall in falls:
        s = fall.get("symbol")
        if not s or time.time() > stop_at or log.get("pb_asked", 0) >= CALLS:
            break
        go, look = due(fall, (theses.get(s) or {}).get("price_break"), out.get(s), today)
        if not go:
            continue
        pack = _load(PACKS / f"{s}.json", None)
        if pack is None or pack.get("light"):
            log["pb_wait_pack"] = log.get("pb_wait_pack", 0) + 1
            continue  # the packs job has not built it yet: next run
        p = picks.get(s) or {}
        buy = p.get("dc") in BUY or p.get("cand") in BUY
        since = str((fall.get("window") or [None])[0] or "")[:10]
        base = {"date": str(today), "since": since, "look": look}
        links = urls(pack)[:DOCS]
        if not links:  # nothing filed with a link: the look is answered by code
            res = decide([{"cause": "still unknown", "why": "nothing filed with a link since the fall began", "model": BY_CODE}],
                         buy, look)
            out[s] = {**base, **res, "read": [], "agree": None}
            log["pb_code"] = log.get("pb_code", 0) + 1
            continue
        texts = []
        with lock:
            if ns_box[0] is None and ask is None:
                from narrativ.filings import NSESession
                ns_box[0] = NSESession()
            for u, k in links:
                t, _p, _src = packs.doc_text(u, ns_box[0], k if k in ("transcript", "presentation") else None)
                if t and t.strip():
                    texts.append((u, t[:DOC_CHARS]))
        if not texts:
            log["pb_no_text"] = log.get("pb_no_text", 0) + 1
            continue
        prompt = PROMPT.format(line=fall.get("line") or "", since=since,
                               docs="\n\n".join(f"DOCUMENT {i + 1} ({u}):\n{t}" for i, (u, t) in enumerate(texts)))
        answers, called = [], 0
        for lane_name in ("gemma", "lite"):
            model = next((m for m in lanes.get(lane_name) or [] if quota.left(m) > RESERVE
                          and quota.take(m, tokens(len(prompt), 400), stop_at)), None)
            if not model:
                continue
            called += 1
            reply = ask(model, prompt) if ask else _gemini(key, model, prompt, lane_name == "lite")
            a = checked(parse(reply), texts, model)
            if a:
                answers.append(a)
        if not called:  # no model had allowance left: the fall waits for the next run (the feed's WAIT_DAYS still apply)
            log["pb_stop_quota"] = log.get("pb_stop_quota", 0) + 1
            break
        res = decide(answers, buy, look)
        out[s] = {**base, **res, "read": [u for u, _t in texts]}
        log["pb_asked"] = log.get("pb_asked", 0) + 1
        log["pb_claude"] = log.get("pb_claude", 0) + bool(res["claude"])
    doc = {"date": str(today), "note": "Why the price fell, read by the free AI models from the filings in the stock's pack; quotes "
           "verified word for word by code. Not confirmed by Narrativ.ai unless the stock's research says so.", "stocks": out}
    FREE.parent.mkdir(parents=True, exist_ok=True)
    FREE.write_text(json.dumps(doc, ensure_ascii=False, indent=0))
    return doc


def feed_route(it: dict, research: dict | None, entry: dict | None, buy: bool, today: date,
               lane_on: bool = True) -> tuple[str, dict | None]:
    """How the feed treats a price-break item (narrativ/next.py): ("skip", answer) when the free models' answer stands,
    ("claude", answer) when it needs Claude (Buy or candidate, disagreement, still unknown at the last look), ("wait", answer)
    while it is the lane's turn (no answer in the window yet, or a look due) for under WAIT_DAYS and the stock is not a Buy or
    candidate, else ("old", answer): the item goes to Claude as before. `lane_on` False (docs/data/pb_free.json not written
    yet): never "wait", so the feed works as before until the lane has run once."""
    looks = it.get("pb_looks")
    since = it.get("price_break_since") or (looks or {}).get("since")
    pf = current(entry, since)
    eff = latest(research, pf)
    st = PL.state(looks, eff, today) if looks else None
    in_window = bool(eff and since and str(eff.get("date") or "")[:10] >= str(since)[:10])
    lane_turn = not in_window or bool(st and st.get("due"))
    if eff and eff.get("by") == "free" and not lane_turn:
        return ("claude" if (pf or {}).get("claude") else "skip"), pf
    if lane_turn and not buy and lane_on:
        ref = _d(st["next"]) if (st and st.get("due")) else (_d((looks or {}).get("first")) or _d(it.get("data_date")))
        if ref and (today - ref).days < WAIT_DAYS:
            return "wait", pf
    return "old", pf


def claude_item(it: dict, pf: dict) -> dict:
    """The item as Claude gets it when the free models' answer needs a look: the answer attached (`pb_free`)."""
    return {**it, "pb_free": pf, "reason": f"Check the free models' answer in `pb_free` ({pf.get('claude_why')}): confirm it "
            f"with its quote or record your own price_break (RESEARCH.md price_break). {it.get('reason') or ''}".strip()}
