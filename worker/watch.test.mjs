// node --test worker/watch.test.mjs : the Worker's watch (reruns, missed jobs, research queue, tick budget, /health)
import test from "node:test";
import assert from "node:assert/strict";
import worker, { rerunPlan, missed, queueWatch, lastSlot, wfOf } from "./worker.js";

const at = (iso) => Date.parse(iso);
const NOW = at("2026-11-30T10:00:00Z");  // Monday 15:30 IST
const ago = (h) => new Date(NOW - h * 3600000).toISOString();
let nextId = 1;
const run = (wf, h, conclusion, extra = {}) => ({ id: nextId++, path: `.github/workflows/${wf}`, created_at: ago(h), status: conclusion ? "completed" : "in_progress",
  conclusion: conclusion || null, run_attempt: 1, html_url: `https://github.com/x/runs/${wf}`, ...extra });
const plan = (rows, open = []) => {
  const recent = {};
  for (const r of rows) (recent[wfOf(r)] ||= []).push(r);
  for (const k in recent) recent[k].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  return rerunPlan(rows.filter((r) => ["failure", "timed_out", "startup_failure"].includes(r.conclusion)), recent, new Set(open), NOW);
};

test("a failed run is rerun up to 3 times; attempt 4 failing needs attention", () => {
  assert.deepEqual(plan([run("news.yml", 1, "failure")]).map((a) => a.do), ["rerun"]);
  assert.deepEqual(plan([run("news.yml", 1, "timed_out", { run_attempt: 3 })]).map((a) => a.do), ["rerun"]);
  const a = plan([run("news.yml", 1, "failure", { run_attempt: 4 })]);
  assert.equal(a.length, 1);
  assert.equal(a[0].do, "attention");
  assert.equal(a[0].title, "needs attention: news.yml");
  assert.match(a[0].why, /attempt 4 \(3 reruns\)/);
  // already flagged: no second issue, but a new failure of the job is still rerun
  assert.deepEqual(plan([run("news.yml", 1, "failure", { run_attempt: 4 })], ["needs attention: news.yml"]), []);
  assert.deepEqual(plan([run("news.yml", 1, "failure")], ["needs attention: news.yml"]).map((a) => a.do), ["rerun"]);
});

test("only the newest decisive run counts", () => {
  // a newer success skips the old failure and closes the issue
  const ok = plan([run("story.yml", 5, "failure", { run_attempt: 4 }), run("story.yml", 1, "success")], ["needs attention: story.yml"]);
  assert.deepEqual(ok.map((a) => [a.do, a.title]), [["close", "needs attention: story.yml"]]);
  // a rerun under way (the run is in progress again) waits
  assert.deepEqual(plan([run("story.yml", 5, "failure"), run("story.yml", 0.1, null)]), []);
  // a newer failure takes the reruns, the older one is superseded
  const two = plan([run("tests.yml", 5, "failure", { run_attempt: 2 }), run("tests.yml", 1, "failure")]);
  assert.equal(two.length, 1);
  assert.equal(two[0].attempt, 1);
  // a cancelled run says nothing: the failure before it is rerun
  assert.deepEqual(plan([run("tests.yml", 3, "failure"), run("tests.yml", 1, "cancelled")]).map((a) => a.do), ["rerun"]);
  // older than 24 hours: left alone
  assert.deepEqual(plan([run("tests.yml", 30, "failure")]), []);
  // a workflow not read this tick waits
  assert.deepEqual(rerunPlan([run("tests.yml", 1, "failure")], {}, new Set(), NOW), []);
});

test("never rerun: android, worker deploy, data trim, model trials", () => {
  for (const wf of ["android.yml", "worker.yml", "data-trim.yml", "lx-trial.yml", "reader-test.yml"]) {
    const a = plan([run(wf, 1, "failure")]);
    assert.deepEqual(a.map((x) => x.do), ["attention"], wf);
    assert.match(a[0].why, /not rerun automatically/);
  }
  for (const wf of ["mirror.yml", "cf-setup.yml", "android-test.yml", "tests.yml", "republish.yml"])
    assert.deepEqual(plan([run(wf, 1, "failure")]).map((x) => x.do), ["rerun"], wf);
});

test("startup failures: a scheduled job is started again up to 3 times, anything else needs attention", () => {
  assert.deepEqual(plan([run("histfin.yml", 1, "startup_failure")]).map((a) => a.do), ["dispatch"]);
  const four = [4, 3, 2, 1].map((h) => run("histfin.yml", h, "startup_failure"));
  const a = plan(four);
  assert.deepEqual(a.map((x) => x.do), ["attention"]);
  assert.match(a[0].why, /4 times in a row \(started again 3 times\)/);
  assert.deepEqual(plan([run("sim.yml", 1, "startup_failure")]).map((x) => x.do), ["attention"]);
});

test("missed jobs: started again past the window, flagged 2 hours later", () => {
  const rows = { "republish.yml": [run("republish.yml", 3, "success")], "news.yml": [run("news.yml", 8.5, "success")],
    "story.yml": [run("story.yml", 0.2, null), run("story.yml", 40, "success")], "filings.yml": [run("filings.yml", 1, "cancelled"), run("filings.yml", 27, "failure")],
    "daily.yml": [run("daily.yml", 70, "success")] };
  const m = missed(rows, NOW);
  assert.deepEqual(m.map((x) => [x.wf, x.flag]), [["republish.yml", false], ["filings.yml", false], ["news.yml", true]]);
  assert.match(m.find((x) => x.wf === "news.yml").why, /no run for 8 hours \(window 6 h\)/);
  // daily.yml is not watched on Monday (watchDays) and story.yml has a run on its way
  assert.deepEqual(missed({ "daily.yml": [] }, NOW), []);
  assert.deepEqual(missed({ "daily.yml": [] }, at("2026-12-01T10:00:00Z")).map((x) => [x.wf, x.why]), [["daily.yml", "no run on record"]]);
});

test("lastSlot is the latest IST slot at or before a time", () => {
  assert.equal(new Date(lastSlot("09:05", NOW)).toISOString(), "2026-11-30T03:35:00.000Z");
  assert.equal(new Date(lastSlot("18:05", NOW)).toISOString(), "2026-11-29T12:35:00.000Z");
  assert.equal(new Date(lastSlot("04:05", at("2026-11-29T22:40:00Z"))).toISOString(), "2026-11-29T22:35:00.000Z");
});

const T0 = at("2026-11-30T09:00:00Z");  // 14:30 IST
const status = (o = {}) => ({ at: "2026-11-30T14:20+05:30", waiting: { review: 5, catalyst: 3 }, by_group: {}, skipped: {},
  last_runs: { review: { start: "2026-11-30T14:06+05:30", stopped: "limit" }, catalyst: { start: "2026-11-30T12:06+05:30", stopped: "limit" } },
  starts: { review: ["2026-11-30T04:06+05:30", "2026-11-30T09:06+05:30", "2026-11-30T14:06+05:30", "2026-11-29T18:06+05:30", "2026-11-29T23:06+05:30"],
    catalyst: ["2026-11-30T07:06+05:30", "2026-11-30T12:06+05:30", "2026-11-29T16:06+05:30"] },
  history: [], ...o });

test("queue watch: a healthy status opens nothing", () => {
  const p = queueWatch(status(), T0);
  assert.deepEqual([p.dispatch, p.open, p.close], [false, [], []]);
});

test("queue watch (a): an empty feed re-sorts the queue every 2 hours, then needs attention", () => {
  const empty = { waiting: { review: 0, catalyst: 0 } };
  const p1 = queueWatch(status(empty), T0);
  assert.equal(p1.dispatch, true);
  assert.deepEqual(p1.open, []);
  const p2 = queueWatch(status(empty), T0 + 600000, p1.state);   // same status: wait for the next write
  assert.deepEqual([p2.dispatch, p2.open], [false, []]);
  const p3 = queueWatch(status({ ...empty, at: "2026-11-30T15:00+05:30" }), T0 + 3600000, p2.state);
  assert.deepEqual(p3.open.map((o) => o.title), ["queue empty"]);
  assert.equal(p3.dispatch, false);
  assert.equal(queueWatch(status({ ...empty, at: "2026-11-30T16:20+05:30" }), T0 + 2 * 3600000, p3.state).dispatch, true);
  const p4 = queueWatch(status(), T0 + 3 * 3600000 - 1800000, p3.state, new Set(["queue empty"]));
  assert.deepEqual(p4.close.map((c) => c.title), ["queue empty"]);
  assert.equal(p4.state.requeue, undefined);
});

test("queue watch (b): a missed research slot, cleared once the task runs", () => {
  const noon = status({ starts: { review: ["2026-11-30T09:06+05:30"], catalyst: ["2026-11-30T07:06+05:30"] },
    last_runs: { review: { start: "2026-11-30T09:06+05:30", stopped: "limit" }, catalyst: { start: "2026-11-30T07:06+05:30", stopped: "limit" } },
    at: "2026-11-30T13:00+05:30" });
  const t = at("2026-11-30T07:40:00Z");  // 13:10 IST: catalyst 12:05 + 45 min passed, nothing since 07:06
  assert.deepEqual(queueWatch(noon, t).open.map((o) => o.title), ["research run missed: catalyst 12:05 IST"]);
  // the status was written before the grace ended: cannot tell yet
  assert.deepEqual(queueWatch({ ...noon, at: "2026-11-30T12:40+05:30" }, t).open, []);
  // a run that has claimed items but not logged yet counts (claims files are in `starts`)
  const claimed = { ...noon, starts: { ...noon.starts, catalyst: ["2026-11-30T07:06+05:30", "2026-11-30T12:09+05:30"] } };
  assert.deepEqual(queueWatch(claimed, t).open, []);
  const done = queueWatch(claimed, t, {}, new Set(["research run missed: catalyst 12:05 IST"]));
  assert.deepEqual(done.close.map((c) => c.title), ["research run missed: catalyst 12:05 IST"]);
});

test("queue watch (c): a run that stopped with no work while the feed had work", () => {
  const s = status({ last_runs: { review: { start: "2026-11-30T14:06+05:30", stopped: "no work: feed returned none" },
    catalyst: { start: "2026-11-30T12:06+05:30", stopped: "limit" } },
  history: [{ at: "2026-11-30T13:00+05:30", review: 0, catalyst: 0 }, { at: "2026-11-30T13:50+05:30", review: 4, catalyst: 2 },
    { at: "2026-11-30T14:20+05:30", review: 4, catalyst: 2 }] });
  const p = queueWatch(s, T0);
  assert.deepEqual(p.open.map((o) => o.title), ["research run idle with work waiting"]);
  assert.match(p.open[0].body, /review run of 30 Nov 14:06 IST .* 4 item\(s\)/);
  s.history[1].review = 0;  // the feed had nothing then either: fine
  assert.deepEqual(queueWatch(s, T0, {}, new Set(["research run idle with work waiting"])).close.map((c) => c.title), ["research run idle with work waiting"]);
});

test("queue watch (d): stale or missing status", () => {
  assert.deepEqual(queueWatch(status({ at: "2026-11-30T12:50+05:30" }), T0).open.map((o) => o.title), ["queue status stale"]);
  assert.deepEqual(queueWatch(null, T0).open.map((o) => o.title), ["queue status stale"]);
  // a daily run is on: publish runs skip meanwhile, so an old status is expected (neither opened nor closed)
  const busy = queueWatch(status({ at: "2026-11-30T12:50+05:30" }), T0, {}, new Set(["queue status stale"]), true);
  assert.deepEqual([busy.open, busy.close], [[], []]);
  assert.deepEqual(queueWatch(status(), T0, {}, new Set(["queue status stale"])).close.map((c) => c.title), ["queue status stale"]);
});

// ---------------------------------------------------------------- a whole tick against a fake GitHub and R2
function fakeEnv({ now = NOW, failures = 0, attention = 0, queue = status(), r2 = true } = {}) {
  const rel = (h) => new Date(now - h * 3600000).toISOString();
  const calls = [], r2ops = [], store = new Map();
  if (queue) store.set("app/data/queue_status.json", JSON.stringify(queue));
  const res = (body, status = 200) => new Response(status === 204 ? null : JSON.stringify(body), { status });
  globalThis.fetch = async (url, init = {}) => {
    const u = new URL(url), m = (init.method || "GET").toUpperCase(), p = u.pathname;
    calls.push(`${m} ${p}${u.search}`);
    if (p.endsWith("/dispatches")) return res(null, 204);
    if (/\/actions\/workflows\/[^/]+\/runs$/.test(p)) {
      const wf = p.split("/")[6];
      return res({ workflow_runs: [run(wf.endsWith(".yml") ? wf : `w${wf}.yml`, 0, failures ? "failure" : "success", { workflow_id: 1, created_at: rel(0.5) })] });
    }
    if (p.endsWith("/actions/runs")) {
      const n = Math.min(failures, Number(u.searchParams.get("per_page")));
      return res({ workflow_runs: Array.from({ length: u.searchParams.get("status") === "failure" ? n : 0 }, (_, i) => run(`w${i}.yml`, 0, "failure", { created_at: rel(1) })) });
    }
    if (p.endsWith("/rerun-failed-jobs")) return res({}, 201);
    if (p.endsWith("/jobs")) return res({ jobs: [{ name: "build", conclusion: "failure" }] });
    if (p.endsWith("/issues") && m === "GET") {
      const label = u.searchParams.get("labels");
      return res(label === "attention" ? Array.from({ length: attention }, (_, i) => ({ number: i + 1, title: `needs attention: done${i}.yml` })) : []);
    }
    if (p.endsWith("/issues")) return res({ number: 99 }, 201);
    return res({});
  };
  const env = { REPO: "o/private", RUN_REPO: "o/public", GH_TOKEN: "t" };
  if (r2) env.DATA_R2 = {
    async get(k) { r2ops.push(`get ${k}`); const v = store.get(k); return v == null ? null : { json: async () => JSON.parse(v) }; },
    async put(k, v) { r2ops.push(`put ${k}`); store.set(k, v); },
  };
  return { env, calls, r2ops, store };
}

test("a busy tick stays inside the budget and writes its heartbeat", async () => {
  // 01:00 UTC: two jobs due (republish, story), 20 failed workflows, 30 open attention issues to check
  const now = at("2026-12-01T01:00:00Z");
  const f = fakeEnv({ now, failures: 40, attention: 30 });
  await worker.scheduled({ scheduledTime: now }, f.env);
  const total = f.calls.length + f.r2ops.length;
  if (process.env.TRACE) console.log([...f.calls, ...f.r2ops, f.store.get("watch/heartbeat.json")].join("\n"));
  assert.ok(total <= 40, `${total} subrequests: ${[...f.calls, ...f.r2ops].join("\n")}`);
  assert.ok(f.calls.filter((c) => c.endsWith("/rerun-failed-jobs")).length <= 3);
  const hb = JSON.parse(f.store.get("watch/heartbeat.json"));
  assert.equal(hb.at, "2026-12-01T01:00:00.000Z");
  assert.equal(hb.calls, total);
  assert.ok(hb.rerun >= 1 && hb.dispatched >= 2 && hb.deferred > 0, JSON.stringify(hb));
  assert.ok(f.store.has("watch/state.json"));
});

test("a quiet tick costs a handful of calls", async () => {
  const now = at("2026-12-01T01:10:00Z");  // 06:40 IST: one watched group read, nothing due
  const f = fakeEnv({ now, queue: status({ at: "2026-12-01T06:30+05:30",
    starts: { review: ["2026-12-01T04:06+05:30"], catalyst: ["2026-11-30T16:06+05:30"] } }) });
  await worker.scheduled({ scheduledTime: now }, f.env);
  assert.ok(f.calls.length + f.r2ops.length <= 12, [...f.calls, ...f.r2ops].join("\n"));
  assert.deepEqual(JSON.parse(f.store.get("watch/heartbeat.json")).errors, []);
});

test("/health reads the heartbeat; plain ok without R2", async () => {
  const f = fakeEnv();
  await f.env.DATA_R2.put("watch/heartbeat.json", JSON.stringify({ at: new Date(Date.now() - 12 * 60000).toISOString(), rerun: 2, errors: ["x"] }));
  const r = await worker.fetch(new Request("https://w/health"), f.env, {});
  const j = await r.json();
  assert.deepEqual(Object.keys(j).sort(), ["age_min", "last_tick", "ok"]);
  assert.equal(j.ok, true);
  assert.equal(j.age_min, 12);
  assert.equal(await (await worker.fetch(new Request("https://w/health"), fakeEnv({ r2: false }).env, {})).text(), "ok");
});
