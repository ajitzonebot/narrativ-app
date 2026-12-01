/**
 * POST /ask: a TEST endpoint for Ask Narrativ.ai with a free cloud model and tools (owner, 1 Dec 2026: "How could we let an ai
 * access the entire data"; "Or can ai call the cloudfare and fetch the info from there"; "yes build the test endpoint").
 * Not used by the app yet: it measures the design (narrativ/askspeed.py --engine ask-worker) before the app is built on it.
 *
 * Body {q, stock?: "CAPLIPOINT.NS", model?: "groq/openai/gpt-oss-120b" (default) | a Gemini id, e.g. "gemini-3.5-flash-lite"}.
 * The model gets the question and a tool list; the Worker runs each tool call against our Cloudflare data and sends the
 * result back; at most MAX_ROUNDS rounds; then the final answer. The model never sees a key or the storage itself.
 *
 * Tools and their data:
 *   get_stock(code, sections)  R2 app/data/fin/<code>.json (the stock page's file), trimmed to an "AI sheet": every value has
 *                              a field id (fig.pe, px.hi52, qtr.2026-09-30.revenue_cr, lvl.val.V2 ...); no price series, URLs or
 *                              exchange metadata. The price-break line (Momentum item PB) is px.why_down. The decision and
 *                              level grades (ALWAYS) come with every call, so "cheap" or "strong" has the app's grade beside it.
 *   find_stocks(filter)        D1 stock_detail.pick (the app's compact row, one per stock: 2,359 rows read a call), filtered
 *                              by decision, verified, industry, sector, market cap, level grades and the "why" text.
 *   query(sql)                 D1, read-only: one SELECT on the allow-listed tables (ALLOWED), LIMIT 50 added when missing.
 *   events(code, days)         D1 event (the stock's filings, newest first, 20 at most).
 *   promises(code)             D1 forward_item (drivers and promises with quotes) and checkpoint (dates to watch).
 *
 * Rules (system prompt, and checked in code, `checks`): answer only from tool results; every number is cited with its field
 * id, "22.6 [fig.pe]"; a cited number must equal that field (to the precision shown) or appear in that field's text; an
 * uncited number found in no tool result is flagged; "why is the price falling" may only use px.why_down, else the price facts
 * and "no cause found in the data"; vague sizes ("small cap", "cheap", "low debt") use the app's grades or ask which size is
 * meant (find_stocks refuses a market-cap bound when the question names no number); no forecasts. The number check accepts
 * citations grouped at the end of a sentence, "[a, b]" lists and 【】 brackets, and ignores period words ("52-week", "3 months")
 * and numbers from the question (test of 1 Dec 2026: 6 of 6 flags on gpt-oss-120b were these, not wrong numbers). A Gemini
 * 429 keeps its quota id in the error and is waited out once when its retryDelay is at most GEMINI_WAIT_MAX seconds.
 *
 * Tool calling: Groq lists openai/gpt-oss-120b as supporting local tool use (https://console.groq.com/docs/tool-use,
 * https://console.groq.com/docs/tool-use/local-tool-calling); Gemini function calling:
 * https://ai.google.dev/gemini-api/docs/function-calling. On a Groq 429 or 5xx the question is asked again of Gemini 3.5
 * Flash-Lite once.
 */

export const MAX_ROUNDS = 4;
export const ASK_DAILY_CAP = 200;          // questions a UTC day (R2 counter ask/usage/<day>.json; best effort)
export const GROQ_URL = "https://api.groq.com/openai/v1/chat/completions";
export const GEMINI_URL = (m) => `https://generativelanguage.googleapis.com/v1beta/models/${m}:generateContent`;
export const DEFAULT_MODEL = "groq/openai/gpt-oss-120b";
export const FALLBACK_MODEL = "gemini-3.5-flash-lite";
export const GEMINI_WAIT_MAX = 8;          // seconds: a Gemini 429 whose retryDelay is at most this is waited out once
const LEVELS = ["surv", "qual", "val", "mgmt", "mom", "disc", "out"];
const LEVEL_NAMES = { surv: "Company stability", qual: "Business quality", val: "Business valuation", mgmt: "Management evaluation",
  mom: "Momentum", disc: "Discovery stage", out: "Future outlook" };
// D1 tables a query may read: market data and research only (no logs, queue or issue tables; no snapshot: it has no date index,
// a whole-market query would read every row of a year of history)
export const ALLOWED = new Set(["company", "quarter", "event", "checkpoint", "verdict_log", "forward_item", "forward_signal",
  "narrativ_sheet", "market_day", "industry_breadth", "research"]);

export const METRICS = {
  mcap_cr: ["Market cap", "₹ cr"], revenue_ttm_cr: ["Revenue, last 4 quarters", "₹ cr"], pat_ttm_cr: ["Profit, last 4 quarters", "₹ cr"],
  pe: ["P/E", "x"], pb: ["P/B", "x"], ev_ebitda: ["EV/EBITDA", "x"], peg: ["PEG", "x"], de: ["Debt to equity", "x"],
  net_debt_ebitda: ["Net debt / EBITDA", "x"], interest_cover: ["Interest cover", "x"], net_cash_pct_mcap: ["Net cash, % of market cap", "%"],
  lease_cr: ["Lease liabilities", "₹ cr"], current_ratio: ["Current ratio", "x"], roe_pct: ["ROE", "%"], roce_pct: ["ROCE", "%"],
  roce_3y_avg_pct: ["ROCE, 3-year average", "%"], ebitda_margin_pct: ["EBITDA margin, last 4 quarters", "%"],
  ebitda_margin_q_pct: ["EBITDA margin, latest quarter", "%"], rev_yoy_pct: ["Revenue growth vs same quarter last year", "%"],
  pat_yoy_pct: ["Profit growth vs same quarter last year", "%"], rev_ttm_growth_pct: ["Revenue growth, last 4 quarters vs the year before", "%"],
  pat_ttm_growth_pct: ["Profit growth, last 4 quarters vs the year before", "%"], rev_cagr_3y_pct: ["Revenue growth a year, 3 years", "%"],
  pat_cagr_3y_pct: ["Profit growth a year, 3 years", "%"], cfo_to_ebitda_pct: ["Cash from operations, % of EBITDA", "%"],
  fcf_yield_pct: ["Free cash flow yield", "%"], capex_pct_rev: ["Capex, % of revenue", "%"], receivable_days: ["Receivable days", "days"],
  inventory_days: ["Inventory days", "days"], other_income_pct_pbt: ["Other income, % of profit before tax", "%"],
  cwip_pct_ppe: ["Capital work in progress, % of fixed assets", "%"], dilution_3y_pct: ["Share dilution over 3 years", "%"],
};
export const ALWAYS = ["decision", "levels"];  // sections get_stock adds to any asked list
export const SECTIONS = ["figures", "quarters", "price", "holdings", "levels", "story", "analysts", "setup", "decision", "filings", "peers"];

// ---------------------------------------------------------------- the AI sheet
/** One stock's file trimmed to the asked sections: {lines: ["fig.pe = 22.6 (P/E, x)", ...], fields: {id: value}}. */
export function aiSheet(fin, sections) {
  const want = new Set((Array.isArray(sections) && sections.length ? sections : SECTIONS).filter((s) => SECTIONS.includes(s)));
  const lines = [], fields = {};
  const put = (id, v, label, unit) => {
    if (v === null || v === undefined || v === "") return;
    fields[id] = v;
    lines.push(`${id} = ${typeof v === "string" ? v : JSON.stringify(v)}${label ? ` (${label}${unit ? `, ${unit}` : ""})` : ""}`);
  };
  const m = fin.metrics || {}, st = fin.stock || {}, lv = fin.levels || {}, nv = fin.narrativ || {};
  const num = (x) => (x && typeof x === "object" ? (x.nm ? null : x.v) : typeof x === "number" ? x : null);
  if (want.has("figures")) for (const [k, [label, unit]] of Object.entries(METRICS)) put(`fig.${k}`, num(m[k]), label, unit);
  if (want.has("quarters")) {
    for (const r of (Array.isArray(m.quarterly) ? m.quarterly : []).slice(-4)) {
      if (!Array.isArray(r) || r.length < 4) continue;
      put(`qtr.${r[0]}.revenue_cr`, r[1], `Revenue, quarter to ${r[0]}`, "₹ cr");
      put(`qtr.${r[0]}.profit_cr`, r[2], `Profit, quarter to ${r[0]}`, "₹ cr");
      put(`qtr.${r[0]}.ebitda_margin_pct`, r[3], `EBITDA margin, quarter to ${r[0]}`, "%");
    }
  }
  if (want.has("price")) {
    const price = (fin.setup || {}).price;
    put("px.price", price, "Last close", "₹");
    put("px.hi52", st.hi52, "52-week high", "₹");
    put("px.lo52", st.lo52, "52-week low", "₹");
    if (typeof price === "number" && typeof st.hi52 === "number" && st.hi52 > 0)
      put("px.from_hi52_pct", Math.round((price / st.hi52 - 1) * 1000) / 10, "Below (-) the 52-week high", "%");
    put("px.ret_3m_pct", st.ret_3m, "Return over 3 months", "%");
    put("px.ret_6m_pct", st.ret_6m, "Return over 6 months", "%");
    put("px.dist200_pct", st.dist200, "Above (+) or below (-) the 200-day average", "%");
    put("px.rs_pct", st.rs_pct, "Relative strength percentile in the universe", "");
    put("px.stage", st.stage, "Price stage", "");
    put("px.industry_rotation", st.rotation, "Industry price rotation", "");
    const pb = ((lv.mom || {}).items || []).find((i) => i && i.id === "PB");
    put("px.why_down", pb ? pb.v : "none: the price is not broken (no 'why the price is down' line)", "Why the price is down (the app's own analysis)", "");
  }
  if (want.has("holdings")) {
    for (const x of (Array.isArray(st.promoter) ? st.promoter : []).slice(-4)) put(`hold.promoter.${x.date}`, x.promoter_pct, `Promoter holding at ${x.date}`, "%");
    put("hold.inst_pct", st.inst_pct, "Institutional holding", "%");
    put("hold.inst_down_q", st.inst_down_q, "Quarters in a row institutions cut their holding", "");
  }
  if (want.has("levels")) {
    for (const k of LEVELS) {
      const L = lv[k];
      if (!L || typeof L !== "object") continue;
      put(`lvl.${k}`, `${L.name} (grade ${L.t} of 5, score ${L.s}): ${L.why}`, LEVEL_NAMES[k], "");
      for (const it of (L.items || []).slice(0, 8)) if (it && it.id && it.id !== "PB") put(`lvl.${k}.${it.id}`, `${it.n}: ${it.v}`, "", "");
    }
  }
  if (want.has("story")) {
    put("story.what", nv.what, "What it does", "");
    put("story.money", nv.money, "How it makes money", "");
    const g = nv.going || {};
    put("story.going", typeof g === "object" ? g.text : g, "How it is going", "");
    (nv.plans || []).forEach((p, i) => put(`story.plan${i + 1}`, typeof p === "object" ? `${p.text} (due ${p.due})` : p, "Plan", ""));
    (nv.risks || []).forEach((r, i) => put(`story.risk${i + 1}`, r, "Risk", ""));
    put("story.summary", st.summary ? String(st.summary).slice(0, 600) : null, "Company summary", "");
  }
  if (want.has("analysts")) {
    const a = fin.analyst || {};
    put("an.n", a.n, "Analysts", "");
    put("an.mix", a.mix, "Analyst ratings", "");
    put("an.mean", a.mean, "Average target", "₹");
    put("an.low", a.low, "Lowest target", "₹");
    put("an.high", a.high, "Highest target", "₹");
    put("an.upside_pct", a.upside, "Average target above today's price", "%");
  }
  if (want.has("setup")) {
    const s = fin.setup || {};
    put("setup.buy_low", s.lo, "Entry zone low", "₹");
    put("setup.buy_high", s.hi, "Entry zone high", "₹");
    put("setup.stop", s.stop, "Stop", "₹");
    put("setup.sma50", s.sma50, "50-day average", "₹");
    put("setup.note", s.note, "Setup", "");
  }
  if (want.has("decision")) {
    const d = fin.decision || {};
    put("dec.decision", d.d, "Narrativ decision", "");
    put("dec.verdict", fin.verdict, "Verdict", "");
    (d.why || []).slice(0, 8).forEach((w, i) => put(`dec.why${i + 1}`, String(w), "Reason", ""));
  }
  if (want.has("filings")) {
    (Array.isArray(st.events) ? st.events : []).slice(0, 5).forEach((e, i) =>
      put(`file.${i + 1}`, `${e.date}: ${e.type}: ${String(e.text || "").slice(0, 200)}`, "Filing", ""));
  }
  if (want.has("peers")) {
    put("peer.industry", st.industry, "Industry", "");
    put("peer.industry_pe", st.ind_pe, "Industry P/E", "x");
    for (const k of ["val", "qual"]) for (const it of ((lv[k] || {}).items || []))
      if (it && /peer/i.test(String(it.n || ""))) put(`lvl.${k}.${it.id}`, `${it.n}: ${it.v}`, "", "");
  }
  return { lines, fields };
}

// ---------------------------------------------------------------- the read-only SQL guard
/** {sql} with LIMIT added, or {error}. One SELECT (WITH allowed), allow-listed tables only, no writes, no pragmas. */
export function guardSql(sql) {
  let s = String(sql || "").trim().replace(/;\s*$/, "");
  if (!s) return { error: "empty query" };
  if (s.length > 2000) return { error: "query too long" };
  if (/--|\/\*/.test(s)) return { error: "no comments" };
  const bare = s.replace(/'(?:[^']|'')*'/g, "''");  // string literals out before the keyword checks
  if (bare.includes(";")) return { error: "one statement only" };
  if (!/^\s*(select|with)\b/i.test(bare)) return { error: "SELECT only" };
  if (/\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex|analyze|trigger)\b/i.test(bare))
    return { error: "read-only: that keyword is not allowed" };
  if (/\bsqlite_\w*/i.test(bare)) return { error: "system tables are not allowed" };
  const ctes = new Set([...bare.matchAll(/(?:\bwith|,)\s*([a-z_][\w]*)\s+as\s*\(/gi)].map((x) => x[1].toLowerCase()));
  const tables = [...bare.matchAll(/\b(?:from|join)\s+([a-z_][\w]*)/gi)].map((x) => x[1].toLowerCase());
  if (!tables.length) return { error: "no table named" };
  const bad = tables.filter((t) => !ALLOWED.has(t) && !ctes.has(t));
  if (bad.length) return { error: `tables not allowed: ${[...new Set(bad)].join(", ")} (allowed: ${[...ALLOWED].join(", ")})` };
  if (!/\blimit\s+\d+\s*$/i.test(bare)) s += " LIMIT 50";
  else s = s.replace(/\blimit\s+(\d+)\s*$/i, (_, n) => `LIMIT ${Math.min(50, Number(n))}`);
  return { sql: s };
}

// ---------------------------------------------------------------- the checks
const NUM = /-?\d[\d,]*(?:\.\d+)?/g;
const norm = (x) => String(x).replace(/,/g, "");
function decimals(s) {
  const i = s.indexOf(".");
  return i < 0 ? 0 : s.length - i - 1;
}
/** Whether the number `txt` (as written) matches the field's value: equal to the shown precision, or present in its text. */
export function matches(txt, value) {
  const t = norm(txt);
  const n = Number(t);
  if (typeof value === "number") {
    const d = decimals(t), f = 10 ** d;
    return Math.abs(Math.round(value * f) / f - n) <= 0.5 / f + 1e-9 || Math.abs(Math.abs(value) - Math.abs(n)) <= 0.5 / f + 1e-9;
  }
  const inText = (String(value).match(NUM) || []).map(norm);
  return inText.some((x) => x === t || Number(x) === n);
}

const ID = "[A-Za-z][A-Za-z0-9_.&\\-]*";
const GROUP = new RegExp(`^\\s*(?:%|x|×|cr|crore|days|₹)?\\s*((?:\\[\\s*${ID}(?:\\s*,\\s*${ID})*\\s*\\]\\s*,?\\s*)+)`);
const idsIn = (g) => [...g.matchAll(new RegExp(ID, "g"))].map((x) => x[0]);
// period words are labels, not figures: "52-week high", "200-day average", "3 months", "past 2 years"
const PERIOD = /\b(?:52|200|100|50|20)\s*-?\s*(?:week|day|dma)s?\b|\b\d{1,2}\s*-?\s*(?:month|year|quarter)s?\b/gi;

/** Citations checked against the fields the tools returned. A number followed by one or more ids, "22.6 [fig.pe]",
 *  "22 % [fig.a] [fig.b]", "[fig.a, fig.b]", must equal one of them. A number with no id right after it is fine when it equals a
 *  field cited in the same sentence (citations grouped at the end of a sentence), or a value in any tool result, or a number in
 *  the question ("above 20", "under 5,000 cr"); otherwise it is listed as uncited. 【】 brackets count as []. */
export function checkNumbers(answer, fields, q = "") {
  const a = String(answer || "").replace(/【/g, "[").replace(/】/g, "]");
  const has = (id) => Object.prototype.hasOwnProperty.call(fields, id);
  const cited = [], unmatched = [], uncited = [];
  const vals = Object.values(fields).map((v) => String(v)).join(" | ");
  const known = new Set((vals.match(NUM) || []).flatMap((x) => [norm(x), norm(x).replace(/^-/, "")]));
  const asked = new Set((String(q).match(NUM) || []).map(norm));
  // dates, period labels ("Q3 FY27", "CY27") and period words are text: blanked so offsets stay the same
  const blank = (x) => " ".repeat(x.length);
  const plain = a.replace(/\[[^\]]*\]/g, blank).replace(/\d{4}-\d\d(-\d\d)?/g, blank)
    .replace(/\b(Q[1-4]|H[12])\s*(FY|CY)?\s*\d{2,4}\b/gi, blank).replace(/\b(FY|CY)\s*\d{2,4}\b/gi, blank).replace(PERIOD, blank);
  // sentences: split after . ! ? followed by a space, and at line breaks (a decimal point is never followed by a space)
  const cuts = [0];
  for (const m of a.matchAll(/[.!?](?=\s)|\n/g)) cuts.push(m.index + 1);
  cuts.push(a.length);
  const sentenceIds = (i) => {
    let k = 0;
    while (k + 1 < cuts.length && cuts[k + 1] <= i) k++;
    return [...a.slice(cuts[k], cuts[k + 1]).matchAll(/\[([^\]]*)\]/g)].flatMap((m) => idsIn(m[1])).filter(has);
  };
  for (const mt of plain.matchAll(NUM)) {
    const txt = mt[0], t = norm(txt), end = mt.index + txt.length;
    const g = a.slice(end).match(GROUP);
    if (g) {
      const ids = idsIn(g[1]);
      const hit = ids.find((id) => has(id) && matches(txt, fields[id]));
      cited.push({ id: hit || ids[0], value: txt, ok: !!hit });
      if (!hit) unmatched.push(`${txt} [${ids.join(", ")}]: ${ids.map((id) => has(id) ? `field is ${JSON.stringify(fields[id]).slice(0, 80)}` : "no such field").join("; ")}`);
      continue;
    }
    const near = sentenceIds(mt.index).find((id) => matches(txt, fields[id]));
    if (near) { cited.push({ id: near, value: txt, ok: true }); continue; }
    if (t.replace(/^-/, "").length <= 1 || known.has(t) || known.has(t.replace(/^-/, "")) || asked.has(t) || /^(19|20)\d\d$/.test(t)) continue;
    uncited.push(txt);
  }
  return { cited, unmatched, uncited, numbers_ok: unmatched.length === 0 && uncited.length === 0 };
}

const WHY_DOWN_Q = /\bwhy\b.*\b(fall|falling|fell|down|drop|dropping|declin\w*|crash\w*|weak|slid\w*|tank\w*)\b|\bprice\b.*\b(falling|down|dropping)\b/i;
const CAUSAL = /\b(because|due to|reflect\w*|driven by|as a result|caused|weigh\w* on|on the back of|amid)\b/i;
/** null when the question does not ask why the price fell; else whether the answer used only px.why_down for the cause. */
export function causeRuleOk(q, answer, fields) {
  if (!WHY_DOWN_Q.test(String(q || ""))) return null;
  const a = String(answer || "");
  const line = fields["px.why_down"];
  const broken = typeof line === "string" && !/^none:/.test(line);
  if (/no cause (was )?found in the data/i.test(a)) return !CAUSAL.test(a.replace(/no cause (was )?found in the data/gi, ""));
  if (broken && a.includes("[px.why_down]")) return true;
  return !CAUSAL.test(a);
}

// ---------------------------------------------------------------- tools
export const TOOLS = [
  { name: "get_stock", description: "One stock's data as field = value lines (every value has a field id to cite). Sections: " + SECTIONS.join(", ") +
      ". price includes px.why_down, the app's only analysis of why a price fell.",
    parameters: { type: "object", properties: { code: { type: "string", description: "Stock code with exchange suffix, e.g. CAPLIPOINT.NS" },
      sections: { type: "array", items: { type: "string", enum: SECTIONS } } }, required: ["code"] } },
  { name: "find_stocks", description: "Stocks matching a filter over the whole list (latest data). Grades: 1 best to 5 worst. Use grades for vague " +
      "words: cheap = val 1-2, good outlook = out 1-2, weak momentum = mom 4-5, strong business = qual 1-2. \"Buys\" = decision Strong Buy and Buy. " +
      "\"Top\" = the default sort (the app's priority order). A market-cap bound only when the user " +
      "names a number; otherwise ask which size they mean.",
    parameters: { type: "object", properties: {
      decision: { type: "array", items: { type: "string", enum: ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"] } },
      verified: { type: "boolean" }, industry: { type: "string" }, sector: { type: "string" },
      mcap_min_cr: { type: "number" }, mcap_max_cr: { type: "number" },
      grades: { type: "object", description: "level -> [min, max], levels: " + LEVELS.join(", "), properties: Object.fromEntries(LEVELS.map((k) => [k, { type: "array", items: { type: "integer" } }])) },
      why_contains: { type: "string" }, sort: { type: "string", enum: ["priority", "mcap_asc", "mcap_desc", "upside"] }, limit: { type: "integer" } } } },
  { name: "query", description: "One read-only SQL SELECT on the database (SQLite). Tables: company(isin, symbol, name, sector, industry, mcap_cr), " +
      "quarter(isin, period_end, basis, revenue_cr, ebitda_cr, pat_cr, eps, equity_cr, borrowings_cr, cash_cr), event(isin, symbol, date, category, " +
      "subject, severity, type), checkpoint(isin, type, due, what, status, outcome), forward_item(isin, kind, metric, value, unit, due, status, origin, " +
      "quote, doc_date), verdict_log(isin, date, verdict_from, verdict_to), narrativ_sheet(isin, date, symbol, what, money), market_day(date, mood_score, zone), " +
      "industry_breadth(date, level, grp, n, momentum, above200). At most 50 rows.",
    parameters: { type: "object", properties: { sql: { type: "string" } }, required: ["sql"] } },
  { name: "events", description: "A stock's exchange filings, newest first.", parameters: { type: "object", properties: {
      code: { type: "string" }, days: { type: "integer" } }, required: ["code"] } },
  { name: "promises", description: "A stock's tracked promises and drivers (with quotes) and its dates to watch.", parameters: { type: "object",
      properties: { code: { type: "string" } }, required: ["code"] } },
];

const CODE = /^[A-Z0-9&\-]+\.(NS|BO)$/;
async function d1(env, sql, args = []) {
  if (!env.DB) throw new Error("query not available (no D1 binding)");
  const r = await env.DB.prepare(sql).bind(...args).all();
  return { rows: r.results || [], read: (r.meta || {}).rows_read };
}
async function isinOf(env, code) {
  const { rows } = await d1(env, "SELECT isin FROM company WHERE symbol = ? LIMIT 1", [code]);
  return rows[0] ? rows[0].isin : null;
}

/** Runs one tool call: {text for the model, fields: {id: value}, size}. Errors come back as text so the model can recover. */
export async function runTool(env, name, args, ctx) {
  args = args && typeof args === "object" ? args : {};
  try {
    if (name === "get_stock") {
      const code = String(args.code || "").toUpperCase();
      if (!CODE.test(code)) return { text: `bad code ${code}: use e.g. CAPLIPOINT.NS`, fields: {} };
      const o = env.DATA_R2 ? await env.DATA_R2.get(`app/data/fin/${code}.json`) : null;
      if (!o) return { text: `no data for ${code}`, fields: {} };
      // the decision and the level grades come with every call: "is it cheap" asked only for figures and missed the val grade
      // (test 1 Dec 2026), so a judgement word always has the app's grade beside it
      const secs = Array.isArray(args.sections) && args.sections.length ? [...new Set([...args.sections, ...ALWAYS])] : null;
      const { lines, fields } = aiSheet(JSON.parse(await o.text()), secs);
      return { text: `${code}\n${lines.join("\n")}`, fields, size: lines.length };
    }
    if (name === "find_stocks") {
      const f = args;
      if ((f.mcap_min_cr != null || f.mcap_max_cr != null) && !/\d/.test(ctx.q))
        return { text: "refused: the question names no market-cap number. Ask the user which size they mean (for example under ₹5,000 cr).", fields: {} };
      const w = [], a = [];
      const j = (p) => `json_extract(pick, '$.${p}')`;
      if (Array.isArray(f.decision) && f.decision.length) { w.push(`${j("dc")} IN (${f.decision.map(() => "?").join(",")})`); a.push(...f.decision.map(String)); }
      if (f.verified === true) w.push(`${j("vf")} = 'pass'`);
      if (f.industry) { w.push(`lower(${j("i")}) LIKE ?`); a.push(`%${String(f.industry).toLowerCase()}%`); }
      if (f.sector) { w.push(`lower(${j("sec")}) LIKE ?`); a.push(`%${String(f.sector).toLowerCase()}%`); }
      if (typeof f.mcap_min_cr === "number") { w.push(`${j("mc")} >= ?`); a.push(f.mcap_min_cr); }
      if (typeof f.mcap_max_cr === "number") { w.push(`${j("mc")} <= ?`); a.push(f.mcap_max_cr); }
      for (const [k, r] of Object.entries(f.grades || {})) {
        const i = LEVELS.indexOf(k);
        if (i < 0 || !Array.isArray(r) || r.length !== 2) continue;
        w.push(`json_extract(pick, '$.t[${i}]') BETWEEN ? AND ?`); a.push(Number(r[0]), Number(r[1]));
      }
      if (f.why_contains) { w.push(`lower(${j("why")}) LIKE ?`); a.push(`%${String(f.why_contains).toLowerCase()}%`); }
      const order = { mcap_asc: `${j("mc")} ASC`, mcap_desc: `${j("mc")} DESC`, upside: `${j("up")} DESC` }[f.sort] || `${j("pr")} DESC`;
      const lim = Math.max(1, Math.min(20, Number(f.limit) || 10));
      const sql = `SELECT ${j("s")} AS code, ${j("n")} AS name, ${j("dc")} AS decision, ${j("mc")} AS mcap_cr, ${j("vd")} AS verdict, ` +
        `${j("t")} AS grades FROM stock_detail${w.length ? ` WHERE ${w.join(" AND ")}` : ""} ORDER BY ${order} LIMIT ${lim}`;
      const cnt = await d1(env, `SELECT count(*) AS n FROM stock_detail${w.length ? ` WHERE ${w.join(" AND ")}` : ""}`, a);
      const { rows, read } = await d1(env, sql, a);
      const fields = { "find.total": cnt.rows[0] ? cnt.rows[0].n : rows.length };
      const lines = [`find.total = ${fields["find.total"]} (all stocks matching; the list below shows the first ${rows.length} in the asked order)`];
      for (const r of rows) {
        fields[`s.${r.code}.mcap_cr`] = r.mcap_cr;
        lines.push(`${r.code} ${r.name}: ${r.decision}, ${r.verdict}, s.${r.code}.mcap_cr = ${r.mcap_cr} (₹ cr), grades ${r.grades} (${LEVELS.join("/")})`);
      }
      return { text: lines.join("\n"), fields, size: rows.length, read };
    }
    if (name === "query") {
      const g = guardSql(args.sql);
      if (g.error) return { text: `refused: ${g.error}`, fields: {} };
      const { rows, read } = await d1(env, g.sql);
      const fields = {};
      rows.forEach((r, i) => { for (const [k, v] of Object.entries(r)) fields[`q.${i + 1}.${k}`] = v; });
      return { text: rows.length ? rows.map((r, i) => `q.${i + 1}: ${JSON.stringify(r)}`).join("\n").slice(0, 6000) : "no rows", fields, size: rows.length, read };
    }
    if (name === "events" || name === "promises") {
      const code = String(args.code || "").toUpperCase();
      if (!CODE.test(code)) return { text: `bad code ${code}`, fields: {} };
      const isin = await isinOf(env, code);
      if (!isin) return { text: `no company ${code}`, fields: {} };
      const fields = {}, lines = [];
      if (name === "events") {
        const days = Math.max(1, Math.min(365, Number(args.days) || 90));
        const since = new Date(Date.now() - days * 864e5).toISOString().slice(0, 10);
        const { rows } = await d1(env, "SELECT date, category, subject, severity FROM event WHERE isin = ? AND date >= ? ORDER BY date DESC LIMIT 20", [isin, since]);
        rows.forEach((r, i) => { const id = `ev.${i + 1}`; fields[id] = `${r.date}: ${r.subject || r.category} (${r.severity})`; lines.push(`${id} = ${fields[id]}`); });
      } else {
        const f = await d1(env, "SELECT kind, metric, value, unit, due, status, origin, quote, doc_date FROM forward_item WHERE isin = ? AND (origin = 'claude' OR origin = 'promise') ORDER BY due LIMIT 20", [isin]);
        f.rows.forEach((r, i) => { const id = `fw.${i + 1}`; fields[id] = `${r.kind} ${r.metric || ""} ${r.value ?? ""} ${r.unit || ""}, due ${r.due}, ${r.status}: "${String(r.quote || "").slice(0, 200)}" (${r.doc_date})`; lines.push(`${id} = ${fields[id]}`); });
        const c = await d1(env, "SELECT type, due, what, status FROM checkpoint WHERE isin = ? ORDER BY due LIMIT 10", [isin]);
        c.rows.forEach((r, i) => { const id = `cp.${i + 1}`; fields[id] = `${r.due}: ${r.what} (${r.type}, ${r.status})`; lines.push(`${id} = ${fields[id]}`); });
      }
      return { text: lines.length ? lines.join("\n") : "none found", fields, size: lines.length };
    }
    return { text: `unknown tool ${name}`, fields: {} };
  } catch (e) {
    return { text: `tool error: ${String(e && e.message || e).slice(0, 200)}`, fields: {} };
  }
}

// ---------------------------------------------------------------- the models
export const SYSTEM = `You answer questions for the Narrativ app about listed Indian companies. Use the tools to get data; answer ONLY from tool results.
Rules:
1. Cite every number with the field id it came from, right after it in square brackets, like: P/E 22.6 [fig.pe], 52-week high 2990.0 [px.hi52]. Copy numbers exactly; do not compute new ones.
2. If the data does not answer the question, say what is missing. Never guess, never forecast prices.
3. "Why is the price falling/down": use ONLY px.why_down. If it says none, give the price facts (px.ret_3m_pct, px.from_hi52_pct, px.dist200_pct) and say "no cause found in the data". Never name a cause yourself.
4. Judgement words (cheap, expensive, strong, weak, risky) come only from the app's grades (lvl.*), never from a number alone. Vague words map to the grades (1 best, 5 worst): cheap = val 1-2, good outlook = out 1-2, weak or bad momentum = mom 4-5, strong business = qual 1-2, low debt = surv 1-2. For "small/mid/large cap" with no number, ask which size they mean.
5. At most 4 short sentences, plain words. For a list, give the total from find.total (all matches, cited) and the codes shown; never call the number shown (the limit) the total.
6. "Buys" means decision Strong Buy and Buy together; "sells" means Sell and Strong Sell.`;

function geminiSchema(s) {
  if (Array.isArray(s)) return s.map(geminiSchema);
  if (!s || typeof s !== "object") return s;
  const o = {};
  for (const [k, v] of Object.entries(s)) o[k] = k === "type" && typeof v === "string" ? v.toUpperCase() : geminiSchema(v);
  return o;
}

async function groqRound(env, model, messages, noTools = false) {
  const body = { model: model.replace(/^groq\//, ""), messages, temperature: 0, max_completion_tokens: 900 };
  if (!noTools) Object.assign(body, { tool_choice: "auto", tools: TOOLS.map((t) => ({ type: "function", function: t })) });
  const r = await fetch(GROQ_URL, { method: "POST", headers: { authorization: `Bearer ${env.GROQ_API_KEY}`, "content-type": "application/json" },
    body: JSON.stringify(body) });
  if (!r.ok) return { status: r.status, error: `groq ${r.status}: ${(await r.text()).slice(0, 200)}` };
  const got = (((await r.json()).choices || [])[0] || {}).message || {};
  // only the fields the API takes back (gpt-oss also returns its `reasoning`, which is not sent again)
  const msg = { role: "assistant", content: got.content ?? null, ...(got.tool_calls ? { tool_calls: got.tool_calls } : {}) };
  return { msg, calls: (got.tool_calls || []).map((c) => ({ id: c.id, name: c.function && c.function.name, args: safeJson(c.function && c.function.arguments) })), text: got.content || "" };
}
async function geminiRound(env, model, contents, noTools = false) {
  const r = await fetch(`${GEMINI_URL(model)}?key=${env.GEMINI_API_KEY}`, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ systemInstruction: { parts: [{ text: SYSTEM }] }, contents, generationConfig: { temperature: 0 },
      ...(noTools ? {} : { tools: [{ functionDeclarations: TOOLS.map((t) => ({ name: t.name, description: t.description, parameters: geminiSchema(t.parameters) })) }] }) }) });
  if (!r.ok) {
    const t = await r.text();
    // a 429 names its quota ("...PerMinute..." or "...PerDay...") and a retryDelay: kept in the error so a test shows which limit
    const quota = (t.match(/"quotaId"\s*:\s*"([^"]+)"/) || [])[1], wait = Number((t.match(/"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"/) || [])[1]);
    return { status: r.status, wait: isFinite(wait) ? wait : null,
      error: `gemini ${r.status}${quota ? ` (${quota}${isFinite(wait) ? `, retry in ${wait}s` : ""})` : ""}: ${t.slice(0, 160)}` };
  }
  const content = ((((await r.json()).candidates || [])[0] || {}).content) || { role: "model", parts: [] };
  const parts = content.parts || [];
  return { content, calls: parts.filter((p) => p.functionCall).map((p) => ({ name: p.functionCall.name, args: p.functionCall.args || {} })),
    text: parts.filter((p) => p.text).map((p) => p.text).join("") };
}
function safeJson(s) {
  try { return JSON.parse(s || "{}"); } catch { return {}; }
}

/** One question through one model: {answer, fields, tool_calls, rounds, model, error, retryable}. */
export async function converse(env, model, q, stock) {
  const user = stock ? `Stock on screen: ${stock}. Question: ${q}` : `Question: ${q}`;
  const ctx = { q };
  const fields = {}, tool_calls = [];
  const groq = model.startsWith("groq/");
  const messages = [{ role: "system", content: SYSTEM }, { role: "user", content: user }];
  const contents = [{ role: "user", parts: [{ text: user }] }];
  let waited = false;
  for (let round = 1; round <= MAX_ROUNDS + 1; round++) {
    const last = round > MAX_ROUNDS;  // the last round gets no tools: answer with what you have
    const res = groq ? await groqRound(env, model, last ? [...messages, { role: "user", content: "Answer now from the tool results above." }] : messages, last)
      : await geminiRound(env, model, last ? [...contents, { role: "user", parts: [{ text: "Answer now from the tool results above." }] }] : contents, last);
    if (res.error && res.status === 429 && !groq && res.wait !== null && res.wait <= GEMINI_WAIT_MAX && !waited) {
      waited = true;  // one short wait per question (a per-minute limit); a daily limit asks for longer and is not waited for
      await new Promise((ok) => setTimeout(ok, res.wait * 1000));
      round--;
      continue;
    }
    if (res.error) return { error: res.error, retryable: res.status === 429 || res.status >= 500, fields, tool_calls, rounds: round, model };
    if (!res.calls.length || last) return { answer: res.text, fields, tool_calls, rounds: round, model };
    if (groq) messages.push(res.msg); else contents.push(res.content);
    const outs = [];
    for (const c of res.calls.slice(0, 4)) {
      const t0 = Date.now();
      const out = await runTool(env, c.name, c.args, ctx);
      Object.assign(fields, out.fields);
      tool_calls.push({ name: c.name, args: c.args, ms: Date.now() - t0, size: out.size ?? null, rows_read: out.read ?? null, refused: /^refused|^tool error|^bad code/.test(out.text) ? out.text.slice(0, 160) : undefined });
      if (groq) messages.push({ role: "tool", tool_call_id: c.id, content: out.text });
      else outs.push({ functionResponse: { name: c.name, response: { content: out.text } } });
    }
    if (!groq) contents.push({ role: "user", parts: outs });
  }
  return { error: "no answer", fields, tool_calls, rounds: MAX_ROUNDS + 1, model };
}

// ---------------------------------------------------------------- the route
async function capReached(env) {
  if (!env.DATA_R2) return false;
  const key = `ask/usage/${new Date().toISOString().slice(0, 10)}.json`;
  try {
    const o = await env.DATA_R2.get(key);
    const n = o ? Number((JSON.parse(await o.text()) || {}).n) || 0 : 0;
    if (n >= ASK_DAILY_CAP) return true;
    await env.DATA_R2.put(key, JSON.stringify({ n: n + 1 }));
  } catch {
    return false;  // fails open, like globalCapReached
  }
  return false;
}

/** POST /ask (the caller has checked the app key, the IP limit and read the body). */
export async function askRoute(env, raw) {
  const json = (o, status = 200) => new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8" } });
  let b;
  try { b = JSON.parse(raw); } catch { return json({ ok: false, error: "json" }, 400); }
  if (!b || typeof b !== "object" || Array.isArray(b)) return json({ ok: false, error: "json" }, 400);
  const q = String((b && b.q) || "").replace(/[\u0000-\u001f]/g, " ").trim().slice(0, 500);
  if (q.length < 2) return json({ ok: false, error: "empty question" }, 400);
  const stock = b.stock ? String(b.stock).toUpperCase() : null;
  if (stock && !CODE.test(stock)) return json({ ok: false, error: "stock" }, 400);
  let model = String(b.model || DEFAULT_MODEL);
  if (!/^(groq\/[\w.\/-]+|gemini-[\w.-]+|gemma-[\w.-]+)$/.test(model)) return json({ ok: false, error: "model" }, 400);
  if (model.startsWith("groq/") && !env.GROQ_API_KEY) return json({ ok: false, error: "GROQ_API_KEY not set on the Worker" }, 503);
  if (!model.startsWith("groq/") && !env.GEMINI_API_KEY) return json({ ok: false, error: "GEMINI_API_KEY not set on the Worker" }, 503);
  if (await capReached(env)) return json({ ok: false, error: "daily limit" }, 429);
  const t0 = Date.now();
  let r = await converse(env, model, q, stock);
  let fellBack = null;
  if (r.error && r.retryable && model.startsWith("groq/") && env.GEMINI_API_KEY) {
    fellBack = r.error;
    model = FALLBACK_MODEL;
    r = await converse(env, model, q, stock);
  }
  const checks = r.answer != null ? { ...checkNumbers(r.answer, r.fields, q), cause_rule_ok: causeRuleOk(q, r.answer, r.fields) } : null;
  const cited = checks ? checks.cited.map((c) => ({ id: c.id, value: c.value, field: r.fields[c.id] ?? null })) : [];
  return json({ ok: !r.error, answer: r.answer ?? null, fields: cited, tool_calls: r.tool_calls, rounds: r.rounds, model, fell_back: fellBack,
    secs: Math.round((Date.now() - t0) / 10) / 100, checks, error: r.error || null });
}
