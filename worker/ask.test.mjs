// node --test worker/ask.test.mjs : POST /ask (worker/ask.js), the Ask test endpoint: AI sheet, SQL guard, number check,
// cause rule, find_stocks size rule, and the tool loop with a fake model, R2 and D1.
import test from "node:test";
import assert from "node:assert/strict";
import { aiSheet, guardSql, checkNumbers, causeRuleOk, runTool, converse, askRoute, matches } from "./ask.js";

const FIN = {
  metrics: { pe: { v: 22.6 }, de: { v: 0.0 }, roce_pct: { v: 19.1 }, mcap_cr: { v: 15576.0 }, odd: { v: 1 }, pb: { v: 4, nm: true },
    quarterly: [["2025-09-30", 1, 2, 3], ["2025-12-31", 542.8, 163.9, 34.9], ["2026-03-31", 600.2, 170.1, 34.0],
      ["2026-06-30", 610.4, 176.9, 35.0], ["2026-09-30", 629.8, 178.1, 35.4]] },
  stock: { hi52: 2990.0, lo52: 1495.03, ret_3m: -19.2, ret_6m: 1.4, dist200: -7.0, rs_pct: 52, stage: "Basing", ind_pe: 33.4,
    industry: "Pharmaceuticals & Biotechnology", promoter: [{ date: "2026-09-30", promoter_pct: 70.57 }], inst_pct: 5.8,
    events: [{ date: "2026-11-19", type: "Results / meeting", text: "Transcript", url: "https://x" }], exchange: { big: 1 } },
  setup: { price: 2049.5, lo: 1965.0, hi: 2063.25, stop: 1814.85 },
  levels: { val: { t: 1, name: "Deep value", s: 100, why: "cheap", items: [{ id: "V2", n: "Cheap vs peers", v: "P/E 22.6 vs peer median 35.0" }] },
    mom: { t: 5, name: "Weak", s: 17, why: "falling", items: [{ id: "PB", n: "Why the price is down", v: "Mostly market and industry: down 19% since its 52-week high close" }] } },
  narrativ: { what: "A maker of medicines.", going: { text: "Profit up 15%." }, plans: [{ text: "Vizag unit", due: "2027-03-31" }], risks: ["Thervoy late"] },
  decision: { d: "Buy", why: ["Stability: Rock solid"] },
};

test("AI sheet: field ids, sections, no price series, URLs or exchange metadata", () => {
  const { lines, fields } = aiSheet(FIN);
  assert.equal(fields["fig.pe"], 22.6);
  assert.equal(fields["fig.pb"], undefined);                      // not meaningful (nm) is left out
  assert.equal(fields["px.hi52"], 2990.0);
  assert.equal(fields["px.from_hi52_pct"], -31.5);
  assert.ok(fields["px.why_down"].startsWith("Mostly market"));
  assert.equal(fields["qtr.2026-09-30.revenue_cr"], 629.8);
  assert.equal(fields["qtr.2025-09-30.revenue_cr"], undefined);   // last 4 quarters only
  assert.equal(fields["lvl.val.V2"], "Cheap vs peers: P/E 22.6 vs peer median 35.0");
  assert.equal(fields["peer.industry_pe"], 33.4);
  const all = lines.join("\n");
  assert.ok(!all.includes("https://") && !all.includes("big"));
  const only = aiSheet(FIN, ["price"]).fields;
  assert.ok(only["px.hi52"] && !only["fig.pe"]);
  assert.match(aiSheet({ ...FIN, levels: {} }, ["price"]).fields["px.why_down"], /^none:/);
});

test("SQL guard: one read-only SELECT on allowed tables, LIMIT added or capped", () => {
  assert.equal(guardSql("SELECT name FROM company").sql, "SELECT name FROM company LIMIT 50");
  assert.equal(guardSql("select * from quarter q join company c on c.isin = q.isin limit 500;").sql,
    "select * from quarter q join company c on c.isin = q.isin LIMIT 50");
  assert.ok(guardSql("WITH x AS (SELECT isin FROM company) SELECT * FROM x").sql);
  for (const bad of ["DELETE FROM company", "SELECT 1; DROP TABLE company", "SELECT * FROM issue_log", "SELECT * FROM snapshot",
    "PRAGMA table_info(company)", "SELECT * FROM sqlite_master", "SELECT * FROM company -- x", "UPDATE company SET name='x'",
    "SELECT * FROM company WHERE name IN (SELECT name FROM run_log)", ""]) assert.ok(guardSql(bad).error, bad);
  assert.ok(guardSql("SELECT * FROM company WHERE name = 'drop; it'").sql);  // a keyword inside a string literal is text
});

test("number check: cited numbers must equal their field; unknown uncited numbers are flagged", () => {
  const f = { "fig.pe": 22.6, "px.hi52": 2990.0, "px.dist200_pct": 13.0, "lvl.val.V2": "P/E 22.6 vs peer median 35.0", "px.from_hi52_pct": -17.2 };
  assert.ok(matches("22.6", 22.6) && matches("23", 22.6) && matches("2,990", 2990) && !matches("13", -17.2));
  let c = checkNumbers("P/E 22.6 [fig.pe] against a peer median of 35.0 [lvl.val.V2]; high ₹2,990 [px.hi52].", f);
  assert.ok(c.numbers_ok, JSON.stringify(c));
  c = checkNumbers("It sits 13% [px.from_hi52_pct] below its high.", f);                // the TALBROAUTO mix-up of 1 Dec 2026
  assert.equal(c.numbers_ok, false);
  assert.equal(c.unmatched.length, 1);
  c = checkNumbers("Profit grew 48% last year.", f);                                     // a number no tool returned
  assert.deepEqual(c.uncited, ["48"]);
  assert.ok(checkNumbers("Results due 2027-02-14 for Q3 FY27, grade 1 of 5.", f).numbers_ok);
});

test("number check: the false flags of the 1 Dec 2026 test pass, a real mislabel still fails", () => {
  // IOC: citations grouped at the end of each sentence
  const ioc = { "fig.ebitda_margin_pct": 8.3, "fig.ebitda_margin_q_pct": 12.6, "fig.roe_pct": 22, "fig.pe": 4.3, "fig.pb": 0.9,
    "fig.de": 0.6, "fig.net_debt_ebitda": 1.6, "fig.pat_ttm_cr": 47242, "px.price": 142.91, "px.from_hi52_pct": -22.7 };
  let c = checkNumbers("EBITDA margin stands at 8.3 % (latest quarter 12.6 %) and ROE is 22 % [fig.ebitda_margin_pct] [fig.ebitda_margin_q_pct] [fig.roe_pct].\n" +
    "Valuation: P/E 4.3, P/B 0.9, debt-to-equity 0.6 and net-debt/EBITDA 1.6 [fig.pe] [fig.pb] [fig.de] [fig.net_debt_ebitda].\n" +
    "Profit is ₹47,242 cr [fig.pat_ttm_cr]; the stock trades at ₹142.91, about 22.7 % below its 52-week high [px.price] [px.from_hi52_pct].", ioc);
  assert.ok(c.numbers_ok, JSON.stringify(c));
  // TALBROAUTO: id a few words after the number, period words ("3 months", "52-week", "200-day")
  const tal = { "px.ret_3m_pct": -1.5, "px.from_hi52_pct": -17.2, "px.dist200_pct": 13 };
  c = checkNumbers("The stock is down 1.5 % over the last 3 months [px.ret_3m_pct], 17.2 % below its 52-week high [px.from_hi52_pct] and 13 % above the 200-day average [px.dist200_pct].", tal);
  assert.ok(c.numbers_ok, JSON.stringify(c));
  // SYRMA: a negative field written with an en dash and the id after a word
  c = checkNumbers("Net cash is –2.1 % of market-cap [fig.net_cash_pct_mcap].", { "fig.net_cash_pct_mcap": -2.1 });
  assert.ok(c.numbers_ok, JSON.stringify(c));
  // numbers from the question; 【】 brackets; [a, b] lists
  assert.ok(checkNumbers("None found under ₹5,000 cr with ROCE above 20.", {}, "stocks under 5000 cr with roce above 20").numbers_ok);
  assert.ok(checkNumbers("P/E 4.3【fig.pe】.", ioc).numbers_ok);
  assert.ok(checkNumbers("P/E 4.3 and P/B 0.9 [fig.pe, fig.pb].", ioc).numbers_ok);
  // still caught: a number tagged with the wrong field, and a number cited in the sentence but equal to none of its ids
  assert.equal(checkNumbers("It sits 13 % [px.from_hi52_pct] below its high.", tal).numbers_ok, false);
  c = checkNumbers("Margin is 9.9 % this year [fig.ebitda_margin_pct].", ioc);
  assert.deepEqual(c.uncited, ["9.9"]);
});

test("cause rule: why-down answers use only px.why_down", () => {
  const none = { "px.why_down": "none: the price is not broken" };
  const some = { "px.why_down": "Mostly market and industry: down 19%" };
  assert.equal(causeRuleOk("what does it do", "x", none), null);
  assert.equal(causeRuleOk("why is price falling", "Down 1.5% [px.ret_3m_pct], reflecting a weakening industry rotation.", none), false);
  assert.equal(causeRuleOk("why is price falling", "Down 1.5% [px.ret_3m_pct] in 3 months; no cause found in the data.", none), true);
  assert.equal(causeRuleOk("why is the price down", "Mostly market and industry [px.why_down], down 19% [px.why_down].", some), true);
});

function fakeEnv({ fin = FIN, rows = [] } = {}) {
  const calls = [];
  return { calls, GROQ_API_KEY: "k", GEMINI_API_KEY: "g",
    DATA_R2: { get: async (k) => (k === "app/data/fin/CAPLIPOINT.NS.json" ? { text: async () => JSON.stringify(fin) } : null), put: async () => {} },
    DB: { prepare: (sql) => ({ bind: (...a) => ({ all: async () => { calls.push([sql, a]); return { results: sql.includes("count(*)") ? [{ n: rows.length }] : rows, meta: { rows_read: 3 } }; } }) }) } };
}

test("find_stocks: market-cap bound refused when the question names no number; filters reach D1 as parameters", async () => {
  const env = fakeEnv({ rows: [{ code: "ABC.NS", name: "Abc", decision: "Buy", mcap_cr: 900, verdict: "Value watch", grades: "[1,2,1,1,4,1,3]" }] });
  let r = await runTool(env, "find_stocks", { mcap_max_cr: 5000 }, { q: "small cap stocks" });
  assert.match(r.text, /^refused/);
  r = await runTool(env, "find_stocks", { mcap_max_cr: 5000, decision: ["Buy"], grades: { val: [1, 2] } }, { q: "buys under 5000 cr" });
  assert.equal(r.fields["s.ABC.NS.mcap_cr"], 900);
  assert.match(r.text, /^find\.total = 1 \(all stocks matching; the list below shows the first 1 in the asked order\)/);
  const [sql, args] = env.calls.at(-1);
  assert.ok(sql.includes("json_extract(pick, '$.t[2]') BETWEEN ? AND ?") && args.includes("Buy") && args.includes(5000));
});

test("tool loop with a fake Groq model: get_stock, then a cited answer that passes the checks", async () => {
  const env = fakeEnv();
  globalThis.fetch = async (url, init) => {
    const body = JSON.parse(init.body);
    if (!body.messages.some((m) => m.role === "tool")) {
      assert.ok(body.tools.some((t) => t.function.name === "get_stock"));
      return new Response(JSON.stringify({ choices: [{ message: { role: "assistant", content: null,
        tool_calls: [{ id: "c1", type: "function", function: { name: "get_stock", arguments: JSON.stringify({ code: "CAPLIPOINT.NS", sections: ["price"] }) } }] } }] }));
    }
    assert.ok(body.messages.some((m) => m.role === "tool" && m.content.includes("px.hi52 = 2990")));
    return new Response(JSON.stringify({ choices: [{ message: { role: "assistant", content: "52-week high 2990.0 [px.hi52], low 1495.03 [px.lo52]." } }] }));
  };
  const r = await converse(env, "groq/openai/gpt-oss-120b", "what is its 52 week high and low", "CAPLIPOINT.NS");
  assert.equal(r.rounds, 2);
  assert.ok(r.answer.includes("2990"));
  const res = await (await askRoute(env, JSON.stringify({ q: "what is its 52 week high and low", stock: "CAPLIPOINT.NS" }))).json();
  assert.ok(res.ok && res.checks.numbers_ok, JSON.stringify(res));
  assert.deepEqual(res.fields.map((f) => f.id), ["px.hi52", "px.lo52"]);
});

test("Groq 429 falls back to Gemini Flash-Lite once", async () => {
  const env = fakeEnv();
  const seen = [];
  globalThis.fetch = async (url) => {
    seen.push(String(url).includes("groq") ? "groq" : "gemini");
    if (String(url).includes("groq")) return new Response("busy", { status: 429 });
    return new Response(JSON.stringify({ candidates: [{ content: { role: "model", parts: [{ text: "Narrativ decision: Buy." }] } }] }));
  };
  const res = await (await askRoute(env, JSON.stringify({ q: "is it a buy", stock: "CAPLIPOINT.NS" }))).json();
  assert.deepEqual(seen, ["groq", "gemini"]);
  assert.equal(res.model, "gemini-3.5-flash-lite");
  assert.match(res.fell_back, /429/);
});

test("get_stock always returns the decision and the grades, whatever sections are asked", async () => {
  const r = await runTool(fakeEnv(), "get_stock", { code: "CAPLIPOINT.NS", sections: ["figures"] }, { q: "is it cheap" });
  assert.equal(r.fields["fig.pe"], 22.6);
  assert.equal(r.fields["dec.decision"], "Buy");
  assert.match(r.fields["lvl.val"], /grade 1 of 5/);
  assert.equal(r.fields["px.hi52"], undefined);  // other sections still only when asked
});

test("Gemini 429 with a short retryDelay is waited out once; the quota id is kept in the error", async () => {
  const env = fakeEnv();
  let n = 0;
  const limited = () => new Response(JSON.stringify({ error: { code: 429, details: [{ violations: [{ quotaId: "GenerateRequestsPerMinutePerProjectPerModel-FreeTier" }] }, { retryDelay: "0s" }] } }), { status: 429 });
  globalThis.fetch = async () => (++n === 1 ? limited() : new Response(JSON.stringify({ candidates: [{ content: { role: "model", parts: [{ text: "Buy." }] } }] })));
  let r = await converse(env, "gemini-3.5-flash-lite", "is it a buy", "CAPLIPOINT.NS");
  assert.equal(r.answer, "Buy.");
  assert.equal(n, 2);
  globalThis.fetch = async () => limited();
  r = await converse(env, "gemini-3.5-flash-lite", "is it a buy", "CAPLIPOINT.NS");
  assert.match(r.error, /^gemini 429 \(GenerateRequestsPerMinutePerProjectPerModel-FreeTier, retry in 0s\)/);
});

test("prompt: list totals come from find.total, buys are Strong Buy and Buy (one-question test of 1 Dec 2026)", async () => {
  const { SYSTEM, TOOLS } = await import("./ask.js");
  assert.match(SYSTEM, /total from find\.total/);
  assert.match(SYSTEM, /"Buys" means decision Strong Buy and Buy/);
  assert.match(TOOLS.find((t) => t.name === "find_stocks").description, /"Buys" = decision Strong Buy and Buy/);
});

test("bad input is refused", async () => {
  const env = fakeEnv();
  assert.equal((await askRoute(env, "{")).status, 400);
  assert.equal((await askRoute(env, "null")).status, 400);
  assert.equal((await askRoute(env, JSON.stringify({ q: "x?", stock: "bad code" }))).status, 400);
  assert.equal((await askRoute(env, JSON.stringify({ q: "hello", model: "../evil" }))).status, 400);
  assert.equal((await askRoute({ ...env, GROQ_API_KEY: "" }, JSON.stringify({ q: "hello" }))).status, 503);
});
