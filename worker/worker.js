/**
 * Narrativ API (Cloudflare Worker).
 *  GET  /data/<path>   -> docs/<path> of the private repo: from R2 (binding DATA_R2, key app/<path>, uploaded by the pipeline
 *                         after each push: narrativ/appsync.py) when R2 is known to be current for that file, else from GitHub
 *                         (read with a server-side token) as before. Held in isolate memory for DATA_TTL_MS (then re-checked
 *                         by ETag with whichever source it came from) and, on a custom domain only, 5 min at the edge.
 *                         Sends a content-derived ETag (the same for the R2 and the GitHub copy of the same bytes) and
 *                         answers 304 to a matching If-None-Match (the app sends its copy's ETag).
 *                         Freshness guard (r2State): at most once a minute per isolate, R2's app/_manifest.json commit is
 *                         compared with GitHub main (one sha call, a 304 when main did not move; one compare call when it
 *                         did). Files changed since that commit, files the upload flagged as failed, and everything while
 *                         the check cannot tell (no manifest, compare over 300 files or over 1 MB, or refused) are read
 *                         from GitHub.
 *                         Source branch (data-branch plan): the manifest's "ref" ("main" or "data"; none = DATA_REF, default
 *                         "main") is the branch the generated files come from; the freshness check compares against it and
 *                         GitHub reads use it. Files people and Claude write (MAIN_PATHS) and paths outside data/ always come
 *                         from main and never from R2.
 *  GET  /data/_version[?f=data/fin/X.json,...] -> the app's auto refresh (owner, 30 Nov 2026: "I need the latest data all
 *                         the time"; asked once a minute while the app is open): {ok, v, sha, ct, at, ref, tip, main, files:
 *                         {path: version}} for every top-level data/*.json file the R2 manifest lists, MAIN_PATHS and up to
 *                         24 paths named in f (the open stock's files). A version is the manifest's blob id when /data serves
 *                         R2's copy (or, for a MAIN_PATHS file, while main has not changed it since the manifest commit),
 *                         else "@<tip sha>" of the branch GitHub serves it from; v changes whenever anything may have.
 *                         Without R2 every version is "@<tip sha>". Content ETag and 304; no-store. Manifest held 30 s and
 *                         the freshness state 60 s in isolate memory (shared with /data), branch tips 60 s: 0 to 4
 *                         subrequests a call, usually 0 or 1.
 *  POST /ask           -> TEST: one Ask Narrativ.ai question answered by a free cloud model with tools over our R2 and D1 data
 *                         (worker/ask.js; owner, 1 Dec 2026). Groq gpt-oss-120b by default, Gemini 3.5 Flash-Lite on a Groq
 *                         429 / 5xx; Worker secrets GROQ_API_KEY, GEMINI_API_KEY; D1 binding DB. Not used by the app yet.
 *  POST /feedback      -> issue in the private repo, label "feedback"
 *  POST /scan          -> issue "scan: SYMBOL", label "scan" (the daily pipeline queues it for Claude research)
 *  GET  /feedback/stats -> open / closed counts and the latest in-app feedback issues
 *  GET  /quotes?s=A,B -> delayed quotes (Yahoo chart endpoint, unofficial), 60 s in isolate memory, max 40 symbols
 *                         (NSE unless the symbol carries .BO); one Yahoo call per symbol, inside the Free plan's 50 subrequests
 *  GET  /ticker        -> Home strip: Nifty 50, Sensex (Yahoo), Gift Nifty near-month future (NSE IX), gold 22K (Abharan)
 *  GET  /health        -> {ok, last_tick, age_min, db} from R2 watch/heartbeat.json (ok: the newest tick is at most
 *                         HEALTH_MAX_MIN old; db: whether the D1 binding DB is there); plain "ok" without the R2 binding.
 *                         The only route without the key: it says nothing but the tick time and that one yes/no.
 *  cron (wrangler.toml [triggers], one trigger every 10 minutes). Each tick, in this order:
 *   1. due jobs: starts the jobs of SCHEDULE due in that 10-minute slot in RUN_REPO (GitHub's own schedules often start hours
 *      late or not at all; they stay in the workflows as a backup). A job already queued or running is not started again.
 *   2. daily watchdog (WATCHDOG_AT, 09:00 IST): a "watchdog: <wf>" issue in REPO for any job that has not run within its
 *      window or whose last run failed; closed once it has run again within its window.
 *   3. missed jobs: a watched job (maxH) past its window is started again at once (watchDays respected; a third of the
 *      watched jobs is read each tick, so each every 30 minutes) and gets the "watchdog: <wf>" issue when it is still overdue
 *      MISSED_GRACE_H hours later.
 *   4. research queue watch: reads docs/data/queue_status.json (narrativ/queuewatch.py) from R2 and applies `queueWatch`:
 *      empty feed (republish.yml started again, at most every 2 hours; "queue empty"), a research slot with no run ("research
 *      run missed: <task> <slot> IST"), a run idle while work waited ("research run idle with work waiting"), a status older
 *      than 90 minutes ("queue status stale"). Label "attention", one open issue per title, closed when the condition clears.
 *      Queue refill (`refillPlan`; owner, 30 Nov 2026: "whenever the queue runs out of stock, we need a mechanism to load it
 *      back ... we need a threshold"): when the items a run can take (`queued`) fall below 150 review or 150 catalyst
 *      (`refill_min`), republish.yml is started (its `requeue --refill` tops up backlog.json from the research on disk,
 *      narrativ/refill.py, then, still below, rebuilds the queue with the daily run's rules on its stored state, no download:
 *      narrativ/queuebuild.py, status `queue_only`), at most every 30 minutes; when a task is still below after both, NSE filed new announcements
 *      of tracked stocks since the daily build (`filings`), no daily run is queued or running, the IST time is outside 16:30
 *      to 18:00 and none was started today, one extra daily.yml (retry=false) a day: R2 state `queue.daily`, heartbeat `daily`.
 *   5. reruns: failed and timed-out runs of the last 24 h in RUN_REPO (`rerunPlan`): the newest run of each workflow is
 *      rerun (failed jobs only) while run_attempt <= 3; when attempt 4 fails, "needs attention: <wf>" (label "attention",
 *      failed job names), closed once a later run succeeds. Startup failures cannot be rerun: a SCHEDULE job is started
 *      again up to 3 times, anything else gets the issue. NO_RERUN workflows (app release, Worker deploy, data trim, model
 *      trials) get the issue on the first failure.
 *   Then R2 watch/state.json (the queue watch's memory) and watch/heartbeat.json ({at, dispatched, rerun, flagged, closed,
 *   deferred, errors, calls}; with `below` (tasks under their refill threshold), `refill` (the republish start) and `daily`
 *   ({at, why} of an extra daily run) when they apply).
 *  Budget per tick (Workers Free: 50 subrequests, 10 ms CPU): every GitHub and R2 call counts against TICK_BUDGET = 40, two of
 *   them kept for the R2 writes; whatever does not fit waits for the next tick (heartbeat `deferred`). Worst case by the caps:
 *   due jobs 2 x 4 (list + 3 dispatch tries), R2 4 (2 reads, 2 writes) + GitHub fallback 1, missed jobs 3 lists + 1 start
 *   again x 3 + 1 issue list, attention issue list 1, republish start 4 (empty or short queue: at most every 30 minutes),
 *   extra daily start 1 list + 3 tries (at most once a day), failed-run lists 2 (3 once an hour), workflow lists 6, reruns 3,
 *   job lists 2, issue writes 6 (16 at the watchdog tick, plus its 9 lists): about 49 (68 at 09:00 IST), so the budget, not
 *   the caps, is the limit there. A quiet tick uses about 10. Run lists are small for
 *   the CPU limit (a run row is about 12 KB of JSON: RUNS_PER_PAGE = 4 a workflow, 10 / 5 / 5 failed runs).
 * Secrets (wrangler secret): GH_TOKEN (fine-grained narrativ-runner: Narrativ contents + issues, narrativ-app actions);
 *  APP_KEY (sent by the app in X-App-Key, compared in constant time). The key is the only gate on the private data behind
 *  /data, so it is a secret, not a var; a missing APP_KEY refuses every keyed route.
 * Vars: REPO (the private data repo), RUN_REPO (the public repo whose Actions run the jobs), DATA_REF (branch of the generated
 *  data when the manifest names none: "main" until the data branch is live).
 * Binding: DATA_R2 (R2 bucket narrativ-data: app/<path> copies of docs/, app/_manifest.json, ticker/gold22.json,
 *  watch/heartbeat.json and watch/state.json; the tick writes 2 objects, about 9,000 Class A writes a month).
 * Abuse limits on POST /feedback and /scan (no KV / D1 binding exists, so nothing here is a hard guarantee):
 *  - body capped at MAX_BODY bytes, text fields truncated, non-string fields rejected;
 *  - per-IP daily cap (IP_DAILY_CAP) held in isolate memory: best-effort only, it resets when the isolate is evicted and is not
 *    shared between isolates / colos (the Cache API does not persist on workers.dev, so it cannot hold the counter);
 *  - global daily cap (GLOBAL_DAILY_CAP): counts the feedback / scan issues GitHub already holds for the last 24 h, so it is exact
 *    across isolates (GitHub is the shared store); fails open if GitHub's list call fails;
 *  - /scan for a symbol that already has a "scan: SYMBOL" issue (open or closed) created in the last 7 days returns that issue
 *    number with duplicate:true instead of creating another.
 */
import { askRoute } from "./ask.js";
const JSON_HDR = { "content-type": "application/json; charset=utf-8" };
// Scheduler (owner, 27 Nov 2026): the free plan allows 5 cron triggers per account, and GitHub's own schedules started the
// 20:10 IST daily retry and the history backfill late or never (27 Nov 2026). One trigger every 10 minutes runs this table.
// Times are UTC (IST - 5:30) in 10-minute slots; days are UTC weekdays (0 = Sunday). `every` / `offset` in minutes of the
// UTC day. `maxH`: the watchdog flags the job when its newest run is older (checked on `watchDays`, default every day);
// every tick starts such a job again at once (missed jobs).
const TICK_MIN = 10;
const WEEKDAYS = [1, 2, 3, 4, 5];
const SCHEDULE = [
  // 17:10 IST after the NSE close; 20:10 and 22:10 IST retries (NSE's closing file is often late); each run skips in about a
  // minute when the day is already built
  { wf: "daily.yml", at: ["11:40"], days: WEEKDAYS, maxH: 26, watchDays: [2, 3, 4, 5, 6] },
  { wf: "daily.yml", at: ["14:40", "16:40"], days: WEEKDAYS, inputs: { retry: "true" } },  // retries skip in a minute when built
  { wf: "republish.yml", every: 30, maxH: 2 },                       // publish finished research (exits when nothing new)
  { wf: "filings.yml", at: ["15:20"], maxH: 26 },                    // 20:50 IST: quarterly results beyond the daily top 300
  { wf: "news.yml", every: 120, offset: 20, maxH: 6 },               // every 2 hours: feeds hold only their latest items
  { wf: "reader.yml", at: ["09:20"], days: [0, 6] },                 // 14:50 IST Sat / Sun: backlog (weekdays: after the daily run)
  { wf: "histfin.yml", every: 120, offset: 40 },                     // benchmark history backfill, resumable; exits when done
  { wf: "story.yml", at: ["01:00", "04:00"], maxH: 26 },             // 06:30 and 09:30 IST
  { wf: "factors.yml", at: ["06:50"], days: [6], maxH: 8 * 24 },     // 12:20 IST Saturday, before the Sunday review
  { wf: "split-check.yml", at: ["07:50"], days: [6], maxH: 8 * 24 }, // 13:20 IST Saturday: charts vs eod2's adjusted closes
  { wf: "replay.yml", at: ["07:20"], monthDay: 1, maxH: 32 * 24 },   // 12:50 IST on the 1st
  // 23:00 IST publish audit, after the 17:10 run and its 20:10 / 22:10 retries: GitHub's own timer fired it 5 to 14 hours late
  // (26 Nov to 1 Dec 2026: 13:20, 04:46, 04:24, 06:07, 06:35 IST), so the Worker starts it (owner, 1 Dec 2026)
  { wf: "audit.yml", at: ["17:30"], maxH: 26 },
  { wf: "mirror.yml", at: ["14:30"] },                               // 20:00 IST code copy (also run by hand on each release)
  { wf: "ipo.yml", at: ["03:00", "10:00"], days: WEEKDAYS },         // 08:30 and 15:30 IST (not critical)
];
const WATCHDOG_AT = "03:30"; // 09:00 IST
const SIG = "\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_";
const ACTIVE = new Set(["queued", "in_progress", "waiting", "requested", "pending"]);
const hm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

/** The jobs due in the 10-minute slot of `ms` (UTC), as workflow file names (dueRuns: with their inputs). Pure: tested. */
export function dueJobs(ms, schedule = SCHEDULE) {
  return dueRuns(ms, schedule).map((j) => j.wf);
}

export function dueRuns(ms, schedule = SCHEDULE) {
  const d = new Date(Math.round(ms / (TICK_MIN * 60000)) * TICK_MIN * 60000);
  const min = d.getUTCHours() * 60 + d.getUTCMinutes(), day = d.getUTCDay(), slot = hm(min);
  return schedule.filter((j) => {
    if (j.days && !j.days.includes(day)) return false;
    if (j.monthDay && d.getUTCDate() !== j.monthDay) return false;
    if (j.every) return min >= (j.offset || 0) && (min - (j.offset || 0)) % j.every === 0;
    return (j.at || []).includes(slot);
  });
}

// ---------------------------------------------------------------- the tick: budget, run lists, dispatch
// Owner, 30 Nov 2026: "I dont want delayed jobs. I want every job to be monitored, if failing it should rerun atleast thrice
// and even then failing then it needs attention. we would also need monitoring jobs like research queue jobs which keeps the
// research up always." Every tick (header comment): due jobs, missed jobs, reruns, the research queue watch.
//
// Budget: the Workers Free plan allows 50 subrequests per invocation and 10 ms CPU. A tick counts every GitHub call and every
// R2 call against TICK_BUDGET (R2 binding calls may have a limit of their own; counting them here is the safe side) and keeps
// TICK_RESERVE for its two R2 writes at the end. Work that does not fit waits for the next tick. Caps inside the budget:
// RERUNS_PER_TICK reruns, REDISPATCH_PER_TICK jobs started again, ISSUE_CALLS_PER_TICK issue writes (open 1, close 2),
// LOOKUPS_PER_TICK workflow run lists for the rerun decision, JOB_LISTS_PER_TICK job lists. Lists stay small for the CPU limit:
// a run row is about 12 KB of JSON, so run lists ask for RUNS_PER_PAGE rows (per workflow) or 10 / 5 / 5 (failed runs).
const TICK_BUDGET = 40;
const TICK_RESERVE = 2;
const RUNS_PER_PAGE = 4;
const RERUN_MAX = 3;               // a failed run with run_attempt <= 3 is rerun (3 reruns); attempt 4 is the last
const FAILED_SINCE_H = 24;
const RERUNS_PER_TICK = 3;
const LOOKUPS_PER_TICK = 6;
const REDISPATCH_PER_TICK = 1;
const ISSUE_CALLS_PER_TICK = 6;
const WATCHDOG_ISSUE_CALLS = 10;   // extra issue writes for the daily watchdog's tick
const JOB_LISTS_PER_TICK = 2;
const MISSED_GRACE_H = 2;          // a missed job still overdue this long after its window is flagged ("watchdog: <wf>")
const MISSED_GROUPS = 3;           // the watched jobs are read in 3 groups, one a tick: each job every 30 minutes
const ATTENTION = "needs attention: ";
const FAIL_STREAK = 3;  // failed runs in a row of one workflow that need a person even while reruns go on
const FAILED = new Set(["failure", "timed_out", "startup_failure"]);
const DECISIVE = new Set(["success", ...FAILED]);  // cancelled / skipped / neutral runs say nothing about the job
// Never rerun by the Worker: the first failure opens "needs attention: <wf>". Every other workflow is rerun: the scheduled
// jobs are idempotent (each run rebuilds or re-checks from the repo as it is and commits only what changed), and so are the
// checks people start by hand. Checked 30 Nov 2026:
//  - android.yml: a run with "release" publishes an app release, and the owner approves every release.
//  - worker.yml: deploys this Worker and rewrites its secrets from the private main as it is at rerun time, which may hold
//    code nobody meant to deploy yet; a failed production deploy needs a person.
//  - data-trim.yml: force-pushes the data branch the app reads (after writing a backup bundle); a run that failed part way
//    needs a look before another force push.
//  - lx-trial.yml, reader-test.yml: model trials started by hand that spend the free model quotas the daily reader shares;
//    whoever started one reads its result.
// Checked and rerun: cf-setup.yml (creates the D1 database and the R2 bucket only when missing), mirror.yml (copies the
// public paths and commits only what changed: a rerun does what the next evening run does), android-test.yml (screenshots
// replace the private ci-shots branch each run; nothing is published).
const NO_RERUN = {
  "android.yml": "it can publish an app release, and the owner approves every release",
  "worker.yml": "it deploys the Worker from the private main as it is now; a failed deploy needs a person",
  "data-trim.yml": "it force-pushes the data branch the app reads; a failed trim needs a look first",
  "lx-trial.yml": "a model trial started by hand: a rerun spends free model quota the daily reader needs",
  "reader-test.yml": "a model trial started by hand: a rerun spends free model quota the daily reader needs",
};

class BudgetSpent extends Error {
  constructor() {
    super("tick budget spent: the rest waits for the next tick");
  }
}

/** One tick's counters: the subrequest budget, run lists read so far, jobs started, heartbeat counts. */
function tick(ms) {
  const hb = { at: new Date(ms).toISOString(), dispatched: 0, rerun: 0, flagged: 0, closed: 0, deferred: 0, errors: [] };
  return {
    used: 0, memo: new Map(), started: new Set(), hb, issueCalls: 0, issueCap: ISSUE_CALLS_PER_TICK, redispatched: 0, state: {},
    left() { return TICK_BUDGET - TICK_RESERVE - this.used; },
    err(e) {
      if (e instanceof BudgetSpent) { hb.deferred++; return; }
      const m = String((e && e.message) || e).slice(0, 200);
      console.error(m);
      if (hb.errors.length < 10) hb.errors.push(m);
    },
  };
}

// Count `n` subrequests, or throw BudgetSpent. `last`: the R2 writes at the end may use the reserve.
function spend(T, n = 1, last = false) {
  if ((last ? TICK_BUDGET - T.used : T.left()) < n) throw new BudgetSpent();
  T.used += n;
}

function ghT(env, T, path, init, repo) {
  spend(T);
  return gh(env, path, init, repo);
}

const runRow = (x) => ({ id: x.id, workflow_id: x.workflow_id, path: x.path, name: x.name, status: x.status, conclusion: x.conclusion,
  created_at: x.created_at, run_attempt: x.run_attempt, html_url: x.html_url });

/** Workflow file name of a run row (".github/workflows/daily.yml" -> "daily.yml"). */
export function wfOf(r) {
  return String(r.path || r.name || "").split("@")[0].split("/").pop();
}

// The newest RUNS_PER_PAGE runs of one workflow (by file name, or by id for a workflow without a file), once per tick.
async function runsOf(env, T, wf, id) {
  if (T.memo.has(wf)) return T.memo.get(wf);
  const r = await ghT(env, T, `/actions/workflows/${id || wf}/runs?per_page=${RUNS_PER_PAGE}&exclude_pull_requests=true`,
    { headers: { accept: "application/vnd.github+json" } }, env.RUN_REPO || env.REPO);
  if (!r.ok) throw new Error(`runs of ${wf}: ${r.status}`);
  const rows = ((await r.json()).workflow_runs || []).map(runRow);
  T.memo.set(wf, rows);
  return rows;
}

/** Start one workflow unless a run of it is already queued or running. Returns "started", "busy" or throws. */
async function startJob(env, T, wf, inputs) {
  if (T.started.has(wf)) return "busy";
  let runs = [];
  try { runs = await runsOf(env, T, wf); } catch (e) { // cannot tell: start anyway (concurrency groups queue it)
    if (e instanceof BudgetSpent) throw e;
    console.error(String(e));
  }
  if (runs.some((x) => ACTIVE.has(x.status))) return "busy";
  let status = 0, detail = "";
  for (let i = 1; i <= 3; i++) {  // 204 = started; retry transient failures (5xx, network) while the budget allows
    if (i > 1 && T.left() < 1) break;
    try {
      // The runs live in the public repo (RUN_REPO); the data stays in REPO.
      const r = await ghT(env, T, `/actions/workflows/${wf}/dispatches`, {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/vnd.github+json" },
        body: JSON.stringify(inputs ? { ref: "main", inputs } : { ref: "main" }),
      }, env.RUN_REPO || env.REPO);
      status = r.status;
      if (status === 204) {
        T.started.add(wf);
        T.memo.delete(wf);
        T.hb.dispatched++;
        return "started";
      }
      detail = (await r.text().catch(() => "")).slice(0, 200);
    } catch (e) {
      if (e instanceof BudgetSpent) throw e;
      status = 0;
      detail = String(e).slice(0, 200);
    }
    if (status >= 400 && status < 500) break;  // bad token / missing workflow: retrying will not help
    if (i < 3) await new Promise((res) => setTimeout(res, 3000 * i));
  }
  throw new Error(`${wf} dispatch failed: ${status} ${detail}`);
}

async function listIssues(env, T, label) {
  const r = await ghT(env, T, `/issues?labels=${label}&state=open&per_page=100`);
  if (!r.ok) throw new Error(`open ${label} issues: ${r.status}`);
  return (await r.json()).filter((x) => !x.pull_request).map((x) => ({ number: x.number, title: x.title }));
}

// Open one issue in REPO; false when this tick's issue writes are used up (it is opened on a later tick).
async function openIssue(env, T, title, body, labels) {
  if (T.issueCalls + 1 > T.issueCap) { T.hb.deferred++; return false; }
  spend(T);
  T.issueCalls++;
  const r = await gh(env, "/issues", {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/vnd.github+json" },
    body: JSON.stringify({ title: title.slice(0, 120), body, labels }),
  });
  if (!r.ok) throw new Error(`open "${title}": ${r.status}`);
  T.hb.flagged++;
  return true;
}

async function closeIssue(env, T, number, comment) {
  if (T.issueCalls + 2 > T.issueCap || T.left() < 2) { T.hb.deferred++; return false; }
  T.issueCalls += 2;
  await ghT(env, T, `/issues/${number}/comments`, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ body: comment + SIG }) });
  const r = await ghT(env, T, `/issues/${number}`, { method: "PATCH", headers: { "content-type": "application/json" },
    body: JSON.stringify({ state: "closed", state_reason: "completed" }) });
  if (!r.ok) throw new Error(`close #${number}: ${r.status}`);
  T.hb.closed++;
  return true;
}

// ---------------------------------------------------------------- daily watchdog (WATCHDOG_AT)
/** Jobs that missed their window or whose newest finished run failed: [{wf, why}]. Pure: tested. */
export function overdue(rowsByWf, nowMs, schedule = SCHEDULE) {
  const day = new Date(nowMs).getUTCDay(), out = [];
  for (const j of schedule) {
    if (!j.maxH || (j.watchDays && !j.watchDays.includes(day)) || !(j.wf in rowsByWf)) continue;
    const runs = rowsByWf[j.wf] || [];
    const newest = runs[0];
    const ageH = newest ? (nowMs - Date.parse(newest.created_at)) / 3600000 : Infinity;
    const done = runs.find((x) => x.status === "completed");
    if (ageH > j.maxH) out.push({ wf: j.wf, why: newest ? `no run for ${Math.floor(ageH)} hours (window ${j.maxH} h)` : "no run on record" });
    else if (done && FAILED.has(done.conclusion))
      out.push({ wf: j.wf, why: `last run ${done.conclusion} (${String(done.created_at).slice(0, 16).replace("T", " ")} UTC): ${done.html_url}` });
  }
  return out;
}

async function watchdog(env, T, nowMs) {
  const rows = {};
  for (const j of SCHEDULE.filter((x) => x.maxH)) {
    try { rows[j.wf] = await runsOf(env, T, j.wf); } catch (e) {
      if (e instanceof BudgetSpent) throw e;
      console.error(String(e));
    }
  }
  const bad = overdue(rows, nowMs);
  const issues = await listIssues(env, T, "watchdog");
  const open = new Set(issues.map((x) => x.title));
  const badTitles = new Set(bad.map((b) => `watchdog: ${b.wf}`));
  const day = new Date(nowMs).getUTCDay();  // a job not checked today (watchDays) keeps its issue open
  const checked = new Set(SCHEDULE.filter((j) => j.maxH && (!j.watchDays || j.watchDays.includes(day))).map((j) => j.wf));
  for (const x of issues) {  // the job ran again since: close its issue (owner, 28 Nov 2026)
    const wf = String(x.title || "").replace(/^watchdog: /, "");
    if (!badTitles.has(x.title) && wf in rows && checked.has(wf))
      await closeIssue(env, T, x.number, `${wf} has run again within its window: closed by the Worker's watchdog.`);
  }
  let n = 0;
  for (const b of bad) {
    const title = `watchdog: ${b.wf}`;
    if (open.has(title)) continue;  // one open issue per job; close it once the job runs again
    if (await openIssue(env, T, title, `${b.why}\n\nOpened by the Worker's daily watchdog (worker/worker.js SCHEDULE).${SIG}`, ["watchdog"])) n++;
  }
  return n;
}

// ---------------------------------------------------------------- missed jobs (every tick)
/** Watched jobs (maxH) past their window: [{wf, inputs, maxH, ageH, flag, why}]. Age counts from the newest run that ran
 * (completed, not cancelled or skipped); a job with a run queued or running is on its way and not listed. `flag`: still
 * overdue MISSED_GRACE_H hours after the window, although the Worker started it again. Pure: tested. */
export function missed(rowsByWf, nowMs, schedule = SCHEDULE) {
  const day = new Date(nowMs).getUTCDay(), out = [], seen = new Set();
  for (const j of schedule) {
    if (!j.maxH || seen.has(j.wf) || !(j.wf in rowsByWf)) continue;
    seen.add(j.wf);
    if (j.watchDays && !j.watchDays.includes(day)) continue;
    const runs = rowsByWf[j.wf] || [];
    if (runs.some((x) => ACTIVE.has(x.status))) continue;
    const last = runs.find((x) => x.status === "completed" && !["cancelled", "skipped"].includes(x.conclusion));
    const ageH = last ? (nowMs - Date.parse(last.created_at)) / 3600000 : Infinity;
    if (ageH <= j.maxH) continue;
    out.push({ wf: j.wf, inputs: j.inputs, maxH: j.maxH, ageH, flag: ageH > j.maxH + MISSED_GRACE_H,
      why: last ? `no run for ${Math.floor(ageH)} hours (window ${j.maxH} h)` : "no run on record" });
  }
  return out;
}

async function missedTick(env, T, ms) {
  const slot = Math.round(ms / (TICK_MIN * 60000));
  const rows = {};
  [...new Set(SCHEDULE.filter((j) => j.maxH).map((j) => j.wf))].forEach((wf, i) => {
    if (!T.started.has(wf) && (i % MISSED_GROUPS === slot % MISSED_GROUPS || T.memo.has(wf))) rows[wf] = null;
  });
  for (const wf of Object.keys(rows)) {
    try { rows[wf] = await runsOf(env, T, wf); } catch (e) {
      if (e instanceof BudgetSpent) throw e;
      T.err(e);
      delete rows[wf];
    }
  }
  const late = missed(rows, ms);
  for (const m of late) {
    if (T.redispatched >= REDISPATCH_PER_TICK || T.left() < 2) break;
    T.redispatched++;
    try { console.log(`missed ${m.wf} (${m.why}): ${await startJob(env, T, m.wf, m.inputs)}`); } catch (e) {
      if (e instanceof BudgetSpent) throw e;
      T.err(e);
    }
  }
  const flags = late.filter((m) => m.flag);
  if (!flags.length) return;
  const open = new Set((await listIssues(env, T, "watchdog")).map((x) => x.title));
  for (const m of flags) {
    const title = `watchdog: ${m.wf}`;
    if (open.has(title)) continue;
    await openIssue(env, T, title, `${m.why}. The Worker starts a job again as soon as it is past its window (every 10 minutes); ` +
      `${m.wf} is still overdue ${MISSED_GRACE_H} hours later.\n\nOpened by the Worker's watchdog (worker/worker.js, missed jobs). ` +
      `The daily watchdog closes it once the job has run again within its window.${SIG}`, ["watchdog"]);
  }
}

// ---------------------------------------------------------------- reruns (every tick)
/** What to do about failed runs. `failedRows`: failed / timed out / startup-failed runs of the last FAILED_SINCE_H hours;
 * `recentByWf`: the newest runs of each workflow read this tick (a workflow not read waits for the next tick); `open`: titles
 * of the open "attention" issues. Only a workflow's newest decisive run counts: a newer success skips an older failure (and
 * closes the workflow's attention issue), a newer failure takes the reruns, a run queued or running (a rerun under way) waits.
 * Actions: {do: "rerun" | "dispatch" | "attention" | "close", wf, id, attempt, url, why}. Pure: tested. */
export function rerunPlan(failedRows, recentByWf, open, nowMs, schedule = SCHEDULE) {
  const since = nowMs - FAILED_SINCE_H * 3600000;
  const sched = new Set(schedule.map((j) => j.wf));
  const wfs = new Set(failedRows.filter((r) => Date.parse(r.created_at) >= since).map(wfOf));
  for (const t of open) if (t.startsWith(ATTENTION)) wfs.add(t.slice(ATTENTION.length));
  const out = [];
  for (const wf of wfs) {
    const rows = recentByWf[wf];
    if (!rows) continue;
    const title = ATTENTION + wf;
    const dec = rows.filter((r) => ACTIVE.has(r.status) || (r.status === "completed" && DECISIVE.has(r.conclusion)));
    const head = dec[0];
    if (!head || ACTIVE.has(head.status)) continue;
    if (head.conclusion === "success") {
      if (open.has(title)) out.push({ do: "close", wf, title, url: head.html_url });
      continue;
    }
    if (Date.parse(head.created_at) < since) continue;
    const a = { wf, title, id: head.id, attempt: head.run_attempt || 1, url: head.html_url, conclusion: head.conclusion };
    let why = null;
    if (NO_RERUN[wf]) why = `not rerun automatically: ${NO_RERUN[wf]}`;
    else if (head.conclusion === "startup_failure") {  // such a run cannot be rerun: start the job again instead
      let k = 0;
      while (k < dec.length && dec[k].conclusion === "startup_failure") k++;
      if (sched.has(wf) && k <= RERUN_MAX) { out.push({ do: "dispatch", ...a, k }); continue; }
      why = sched.has(wf) ? `failed to start ${k} times in a row (started again ${k - 1} times)`
        : "failed to start; such a run cannot be rerun, and the job is not in the Worker's schedule";
    } else if (a.attempt <= RERUN_MAX) {
      out.push({ do: "rerun", ...a });
      // a job on a short schedule (republish every 30 minutes) starts a new run before an old one reaches its last rerun, so
      // "newest run failed on attempt 4" may never happen: FAIL_STREAK failed runs in a row also need a person (1 Dec 2026:
      // republish failed every run from 00:00 to 08:20 IST and no issue opened)
      let k = 0;
      while (k < dec.length && dec[k].status === "completed" && dec[k].conclusion !== "success") k++;
      if (k >= FAIL_STREAK && !open.has(title)) out.push({ do: "attention", ...a, why: `failed ${k} runs in a row (newest on attempt ${a.attempt}; reruns continue)` });
      continue;
    }
    else why = `${head.conclusion} on attempt ${a.attempt} (${a.attempt - 1} reruns)`;
    if (!open.has(title)) out.push({ do: "attention", ...a, why });
  }
  return out;
}

function attentionBody(a, jobs) {
  return `${a.wf} failed and needs a person.\n\n- Run: ${a.url}\n- Result: ${a.conclusion}, attempt ${a.attempt}\n- Why it was not rerun: ${a.why}\n` +
    (jobs && jobs.length ? `- Failed jobs: ${jobs.join(", ")}\n` : "") +
    `\nThe Worker reruns a failed run up to ${RERUN_MAX} times (worker/worker.js, reruns; never ${Object.keys(NO_RERUN).join(", ")}). ` +
    `This issue closes by itself once a later run of ${a.wf} succeeds.${SIG}`;
}

async function rerunTick(env, T, ms, att) {
  const run = env.RUN_REPO || env.REPO, acc = { headers: { accept: "application/vnd.github+json" } };
  const since = new Date(ms - FAILED_SINCE_H * 3600000).toISOString().slice(0, 19) + "Z";
  // startup_failure is not a documented filter (an unknown one returns nothing): read hourly only; the watched jobs' own
  // lists (missed jobs) show such runs too
  const lists = [["failure", 10], ["timed_out", 5], ...(Math.round(ms / (TICK_MIN * 60000)) % 6 === 0 ? [["startup_failure", 5]] : [])];
  const failed = [];
  for (const [s, n] of lists) {
    const r = await ghT(env, T, `/actions/runs?status=${s}&created=${encodeURIComponent(">=" + since)}&per_page=${n}&exclude_pull_requests=true`, acc, run);
    if (!r.ok) throw new Error(`${s} runs: ${r.status}`);
    failed.push(...((await r.json()).workflow_runs || []).map(runRow));
  }
  failed.sort((x, y) => Date.parse(y.created_at) - Date.parse(x.created_at));
  const open = att || new Map();
  const ids = new Map(failed.map((r) => [wfOf(r), r.workflow_id]).reverse());
  const wfs = [...new Set([...failed.map(wfOf), ...[...open.keys()].filter((t) => t.startsWith(ATTENTION)).map((t) => t.slice(ATTENTION.length))])];
  const recent = {};
  let reads = 0;
  for (const wf of wfs) {
    if (!T.memo.has(wf) && reads >= LOOKUPS_PER_TICK) continue;
    if (!T.memo.has(wf)) reads++;
    try { recent[wf] = await runsOf(env, T, wf, ids.get(wf)); } catch (e) {
      if (e instanceof BudgetSpent) break;
      T.err(e);
    }
  }
  let reruns = 0, lists_ = 0;
  for (const a of rerunPlan(failed, recent, new Set(open.keys()), ms)) {
    try {
      if (a.do === "rerun") {
        if (reruns >= RERUNS_PER_TICK) { T.hb.deferred++; continue; }
        reruns++;
        const r = await ghT(env, T, `/actions/runs/${a.id}/rerun-failed-jobs`, { method: "POST", ...acc }, run);
        if (r.status === 201) {
          T.hb.rerun++;
          console.log(`rerun ${a.wf} ${a.id} (attempt ${a.attempt} failed)`);
          continue;
        }
        if (r.status >= 500) throw new Error(`rerun ${a.wf}: ${r.status}`);
        a.why = `GitHub refused the rerun (${r.status}: ${(await r.text().catch(() => "")).slice(0, 120)})`;  // flag it below
        if (open.has(a.title)) continue;
      } else if (a.do === "dispatch") {
        if (T.redispatched >= REDISPATCH_PER_TICK) { T.hb.deferred++; continue; }
        T.redispatched++;
        const j = SCHEDULE.find((x) => x.wf === a.wf && x.maxH) || SCHEDULE.find((x) => x.wf === a.wf);
        console.log(`startup failure ${a.wf} ${a.id}: ${await startJob(env, T, a.wf, j && j.inputs)}`);
        continue;
      } else if (a.do === "close") {
        await closeIssue(env, T, open.get(a.title), `${a.wf} succeeded again: ${a.url}. Closed by the Worker's rerun watch.`);
        continue;
      }
      if (!att) continue;  // the open issues could not be read: no new issue this tick (it could be a duplicate)
      let jobs = null;
      if (lists_ < JOB_LISTS_PER_TICK && T.left() >= 2 && T.issueCalls < T.issueCap) {
        lists_++;
        const r = await ghT(env, T, `/actions/runs/${a.id}/jobs?filter=latest&per_page=30`, acc, run);
        if (r.ok) jobs = ((await r.json()).jobs || []).filter((x) => FAILED.has(x.conclusion)).map((x) => x.name);
      }
      if (await openIssue(env, T, a.title, attentionBody(a, jobs), ["attention"])) open.set(a.title, 0);
    } catch (e) {
      if (e instanceof BudgetSpent) { T.err(e); break; }
      T.err(e);
    }
  }
}

// ---------------------------------------------------------------- research queue watch (every tick)
// Reads docs/data/queue_status.json (narrativ/queuewatch.py, written every 30 to 60 minutes by narrativ/requeue.py and by the
// daily run) from R2 (app/data/queue_status.json, uploaded after each push), from GitHub when R2 has no copy. The R2 manifest
// and the freshness check of /data are skipped on purpose (the manifest is large to parse in a tick); a copy that R2 failed
// to update shows as "queue status stale".
// Research run slots (IST): tasks/README.md, the scheduled tasks' times.
// owner, 1 Dec 2026 ("build it"): runs moved to when the feed holds work. The 09:05 / 14:05 / 16:05 / 18:05 runs mostly found it
// empty (the feed drains overnight and refills after the 17:10 daily run); runs started by hand near 21:00 did 60 and 80 items.
const RESEARCH_SLOTS = { review: ["01:05", "04:05", "09:05", "20:05", "23:05"], catalyst: ["07:05", "12:05", "21:05"] };
const QUEUE_STATUS = "data/queue_status.json";
const RUN_GRACE_MIN = 45;          // a slot passed by this long with no run seen: "research run missed"
const RUN_EARLY_MIN = 30;          // a run started this long before its slot still counts for it
const REQUEUE_EVERY_H = 2;         // an empty feed starts republish.yml (narrativ/requeue.py) at most this often
const STATUS_STALE_MIN = 90;
const IDLE_SAMPLE_MIN = 90;        // the waiting count read for an idle run is at most this much older than its start
const Q_EMPTY = "queue empty", Q_STALE = "queue status stale", Q_IDLE = "research run idle with work waiting";
const Q_MISSED = "research run missed: ";
const IST_MS = 5.5 * 3600000;
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function fmtIST(ms) {
  const d = new Date(ms + IST_MS);
  return `${d.getUTCDate()} ${MON[d.getUTCMonth()]} ${hm(d.getUTCHours() * 60 + d.getUTCMinutes())} IST`;
}

/** The latest time at or before `ms` of a daily IST slot "HH:MM" (epoch ms). */
export function lastSlot(slot, ms) {
  const [h, m] = slot.split(":").map(Number);
  const t = Math.floor((ms + IST_MS) / 864e5) * 864e5 + (h * 60 + m) * 60000 - IST_MS;
  return t > ms ? t - 864e5 : t;
}

/** The research queue rules. `status`: queue_status.json (null: missing); `st`: the watch's saved state; `open`: titles of
 * the open "attention" issues. Returns {dispatch (start republish.yml), open: [{title, body}], close: [{title, why}], state}.
 *  (a) waiting 0 for both tasks: start republish.yml (it runs narrativ/requeue.py) at most every REQUEUE_EVERY_H hours;
 *      "queue empty" when a status written after that start still says 0; closed when anything waits.
 *  (b) a research slot passed by RUN_GRACE_MIN with no run of its task started since (run log or claims file, `starts`):
 *      "research run missed: <task> <slot> IST", only once the status was written after the grace; closed when the task
 *      has run since.
 *  (c) the newest run of a task (last 24 h) did no item and stopped with "no work" while the status written before its start
 *      counted work for that task: "research run idle with work waiting"; closed when no newest run is such a run. A run that
 *      did items and then found the feed empty is not idle (the review and catalyst runs share items).
 *  (d) status older than STATUS_STALE_MIN or missing: "queue status stale"; closed when it is current. Not while `dailyBusy`
 *      (a daily run is queued or running: publish runs skip meanwhile, and the daily run writes the status itself).
 * Pure: tested. */
export function queueWatch(status, nowMs, st = {}, open = new Set(), dailyBusy = false) {
  const out = { dispatch: false, open: [], close: [], state: { ...st } };
  const want = (title, body) => { if (!open.has(title)) out.open.push({ title, body }); };
  const clear = (title, why) => { if (open.has(title)) out.close.push({ title, why }); };
  const at = status ? Date.parse(status.at) : NaN;
  const src = "docs/data/queue_status.json (narrativ/queuewatch.py, written by narrativ/requeue.py every 30 to 60 minutes and by the daily run)";
  if (!status || !isFinite(at)) {
    want(Q_STALE, `${src} is missing or unreadable, so the Worker cannot watch the research queue.`);
    return out;
  }
  const ageMin = (nowMs - at) / 60000;
  if (ageMin > STATUS_STALE_MIN) {
    if (!dailyBusy) want(Q_STALE, `${src} was last written ${fmtIST(at)}, ${Math.round(ageMin)} minutes ago (limit ` +
      `${STATUS_STALE_MIN}). Check the Publish research runs (republish.yml) and the R2 upload after its push.`);
  } else clear(Q_STALE, `queue_status.json is current again (written ${fmtIST(at)}).`);

  const w = status.waiting || {}, n = (t) => Number(w[t]) || 0;
  if (n("review") === 0 && n("catalyst") === 0) {  // (a)
    const q = st.requeue;
    if (q && at > q.status_at) want(Q_EMPTY, `The research feed has nothing for the review or the catalyst runs (status of ` +
      `${fmtIST(at)}), also after the Worker re-sorted the queue at ${fmtIST(q.at)} (republish.yml).\n\nSkipped: ` +
      `${JSON.stringify(status.skipped || {})}\nQueue groups waiting: ${JSON.stringify(status.by_group || {})}`);
    if (!q || nowMs - q.at >= REQUEUE_EVERY_H * 3600000) {
      out.dispatch = true;
      out.state.requeue = { at: nowMs, status_at: at };
    }
  } else {
    clear(Q_EMPTY, `The research feed has work again: ${n("review")} item(s) for review runs, ${n("catalyst")} for catalyst runs.`);
    delete out.state.requeue;
  }

  const lr = status.last_runs || {};
  for (const [task, slots] of Object.entries(RESEARCH_SLOTS)) {  // (b)
    const ts = [...(status.starts || {})[task] || [], (lr[task] || {}).start].map((x) => Date.parse(x)).filter(isFinite);
    const newest = ts.length ? Math.max(...ts) : NaN;
    for (const slot of slots) {
      const title = `${Q_MISSED}${task} ${slot} IST`;
      const occ = lastSlot(slot, nowMs - RUN_GRACE_MIN * 60000);
      if (newest >= occ - RUN_EARLY_MIN * 60000) clear(title, `A ${task} run has started since (${fmtIST(newest)}).`);
      else if (at >= occ + RUN_GRACE_MIN * 60000)
        want(title, `No ${task} research run started for the ${fmtIST(occ)} slot: nothing in docs/data/research_runs.jsonl or ` +
          `docs/data/claims/ by ${fmtIST(at)}. Newest ${task} run: ${isFinite(newest) ? fmtIST(newest) : "none in the last 36 hours"}.\n\n` +
          `Check the scheduled task (tasks/README.md). This issue closes by itself once a ${task} run has started.`);
    }
  }

  const idle = [];  // (c)
  const hist = (status.history || []).map((h) => ({ ...h, t: Date.parse(h.at) })).filter((h) => isFinite(h.t)).sort((x, y) => x.t - y.t);
  for (const task of Object.keys(RESEARCH_SLOTS)) {
    const r = lr[task], s = r ? Date.parse(r.start) : NaN;
    if (!isFinite(s) || nowMs - s > 24 * 3600000 || !/no work/i.test(r.stopped || "") || Number(r.done) > 0) continue;
    const h = hist.filter((x) => x.t <= s).pop();
    if (h && s - h.t <= IDLE_SAMPLE_MIN * 60000 && Number(h[task]) > 0)
      idle.push(`- ${task} run of ${fmtIST(s)} stopped "${r.stopped}" while the feed counted ${h[task]} item(s) for ${task} runs (status of ${fmtIST(h.t)})`);
  }
  if (idle.length) want(Q_IDLE, `${idle.join("\n")}\n\nThe live feed (narrativ/next.py) and the run disagree: check the run's ` +
    `transcript and the feed's skip reasons. This issue closes by itself once the newest run of each task is not such a run.`);
  else clear(Q_IDLE, "The newest research runs did not stop idle while work was waiting.");
  return out;
}

// Queue refill (owner, 30 Nov 2026: "whenever the queue runs out of stock, we need a mechanism to load it back, either rerun
// the daily job, or atleast some parts of daily job which pulls new data ... we need a threshold"; agreed thresholds: 150
// review, 150 catalyst items the next run can take).
const REFILL_MIN = { review: 150, catalyst: 150 };   // = narrativ/config.py REFILL_MIN_*; the status carries its own (refill_min)
const REFILL_EVERY_MIN = 30;       // republish.yml (requeue --refill) started for a short queue at most this often
const DAILY_QUIET = [16 * 60 + 30, 18 * 60];  // IST minutes: no extra daily run here (the 17:10 IST daily run is due)

/** The refill rules. `status`: queue_status.json; `st`: the watch's saved state; `dailyBusy`: a daily.yml run is queued or
 * running (null: not known yet). Returns {refill, daily, check, below, why, state}.
 *  (e) a task's servable queue.json + backlog.json items (`queued`, else `waiting`) under its threshold: start
 *      republish.yml, whose requeue --refill tops up backlog.json from the research on disk (narrativ/refill.py) and, still
 *      under, rebuilds queue.json / backlog.json from the daily build's stored state (narrativ/queuebuild.py, `queue_only`),
 *      at most every REFILL_EVERY_MIN minutes, and not when the status was written by a refill less than REFILL_EVERY_MIN
 *      minutes ago. `refill` carries the counts after both steps, so (f) is the last resort.
 *  (f) still under after a refill (the status carries `refill`, the counts after it) AND NSE filed announcements of tracked
 *      stocks since the daily build (`filings.new` > 0 for `filings.since` = `built`) AND the IST time is outside 16:30 to
 *      18:00 AND no extra daily run was started this IST day (st.daily) AND no daily run is queued or running: start
 *      daily.yml with retry=false (a full build that reads the new filings). `check` asks the caller for `dailyBusy` first;
 *      the caller keeps state.daily only when the run started.
 * Pure: tested. */
export function refillPlan(status, nowMs, st = {}, dailyBusy = null) {
  const out = { refill: false, daily: false, check: false, below: [], why: "", state: { ...st } };
  const at = status ? Date.parse(status.at) : NaN;
  if (!isFinite(at)) return out;
  const mins = { ...REFILL_MIN, ...(status.refill_min || {}) }, counts = status.queued || status.waiting || {};
  out.below = Object.keys(mins).filter((t) => (Number(counts[t]) || 0) < Number(mins[t]));
  if (!out.below.length) { out.why = "every task at or above its threshold"; return out; }
  const r = st.refill, recent = status.refill && nowMs - at < REFILL_EVERY_MIN * 60000;
  if (!recent && (!r || nowMs - r.at >= REFILL_EVERY_MIN * 60000)) {  // (e)
    out.refill = true;
    out.state.refill = { at: nowMs };
  }
  const ist = new Date(nowMs + IST_MS), min = ist.getUTCHours() * 60 + ist.getUTCMinutes(), day = ist.toISOString().slice(0, 10);
  const f = status.filings || {};
  if (!status.refill) out.why = "below threshold; no refill since the daily build yet";  // (f)
  else if (!(Number(f.new) > 0 && f.since && f.since === status.built)) out.why = "below threshold after the refill; no new filings since the daily build";
  else if (min >= DAILY_QUIET[0] && min < DAILY_QUIET[1]) out.why = "below threshold with new filings; 16:30 to 18:00 IST: the daily run is due";
  else if (st.daily && st.daily.day === day) out.why = `below threshold with new filings; an extra daily run was already started today (${fmtIST(st.daily.at)})`;
  else if (dailyBusy === null) out.check = true;
  else if (dailyBusy) out.why = "below threshold with new filings; a daily run is queued or running";
  else {
    out.daily = true;
    out.state.daily = { at: nowMs, day };
    out.why = `below threshold after the refill (${out.below.map((t) => `${t} ${Number(counts[t]) || 0} < ${mins[t]}`).join(", ")}), ` +
      `${f.new} new filing(s) since the daily build of ${fmtIST(Date.parse(status.built))}`;
  }
  return out;
}

async function readQueueStatus(env, T) {
  if (env.DATA_R2) {
    spend(T);
    try {
      const o = await env.DATA_R2.get(R2_PREFIX + QUEUE_STATUS);
      if (o) return await o.json();
    } catch (e) {
      console.error(`r2 ${QUEUE_STATUS}: ${String(e).slice(0, 200)}`);
    }
  }
  spend(T);
  const e = await readData(env, QUEUE_STATUS, null, refFor(env, fresh, QUEUE_STATUS));
  if (e.status === 404) return null;
  if (e.status) throw new Error(`${QUEUE_STATUS}: github ${e.status}`);
  return JSON.parse(new TextDecoder().decode(e.body));
}

async function queueTick(env, T, ms, att) {
  const status = await readQueueStatus(env, T);
  let busy = false;  // a stale status during a daily run is expected (republish skips meanwhile): one list call, only then
  if (status && (ms - Date.parse(status.at)) / 60000 > STATUS_STALE_MIN) {
    try { busy = (await runsOf(env, T, "daily.yml")).some((x) => ACTIVE.has(x.status)); } catch (e) {
      if (e instanceof BudgetSpent) throw e;
      T.err(e);
    }
  }
  const plan = queueWatch(status, ms, T.state.queue || {}, new Set(att ? att.keys() : []), busy);
  let rp = refillPlan(status, ms, plan.state);
  if (rp.check) {  // one list call, only when every other condition for an extra daily run holds
    try { rp = refillPlan(status, ms, plan.state, (await runsOf(env, T, "daily.yml")).some((x) => ACTIVE.has(x.status))); } catch (e) {
      if (e instanceof BudgetSpent) throw e;
      T.err(e);
    }
  }
  const state = rp.state;
  if (plan.dispatch || rp.refill) {
    try {
      const r = await startJob(env, T, "republish.yml");
      console.log(`${plan.dispatch ? "queue empty" : "queue refill"}: republish.yml ${r}`);
      if (rp.refill) T.hb.refill = r;
    } catch (e) {
      T.err(e);
      for (const k of ["requeue", "refill"]) {  // not started: try again next tick
        if ((T.state.queue || {})[k]) state[k] = T.state.queue[k];
        else delete state[k];
      }
    }
  }
  if (rp.daily) {
    let r = "";
    try { r = await startJob(env, T, "daily.yml", { retry: "false" }); } catch (e) { T.err(e); }
    console.log(`queue refill: extra daily.yml ${r || "not started"} (${rp.why})`);
    if (r === "started") T.hb.daily = { at: new Date(ms).toISOString(), why: rp.why };
    else if ((T.state.queue || {}).daily) state.daily = T.state.queue.daily;
    else delete state.daily;
  }
  if (rp.below.length) T.hb.below = rp.below;
  T.state.queue = state;
  if (!att) return;
  for (const o of plan.open) if (await openIssue(env, T, o.title, o.body + SIG, ["attention"])) att.set(o.title, 0);
  for (const c of plan.close) await closeIssue(env, T, att.get(c.title), `${c.why} Closed by the Worker's queue watch.`);
}

// ---------------------------------------------------------------- tick state and heartbeat (R2)
const HEARTBEAT = "watch/heartbeat.json";   // {at, dispatched, rerun, flagged, closed, deferred, errors, calls}: GET /health
const WATCH_STATE = "watch/state.json";     // {queue: {requeue: {at, status_at}, refill: {at}, daily: {at, day}}}
const HEALTH_MAX_MIN = 25;                  // /health says ok while the newest tick is at most this old

async function r2Read(env, T, key) {
  if (!env.DATA_R2) return null;
  spend(T);
  const o = await env.DATA_R2.get(key);
  return o ? o.json() : null;
}

async function r2Write(env, T, key, obj) {
  if (!env.DATA_R2) return;
  spend(T, 1, true);
  await env.DATA_R2.put(key, JSON.stringify(obj), { httpMetadata: { contentType: "application/json" } });
}

async function phase(T, fn) {
  try { await fn(); } catch (e) { T.err(e); }
}

/** Everything after the due jobs: missed jobs, the open attention issues, the queue watch, reruns. Never throws. */
async function watchTick(env, T, ms) {
  await phase(T, async () => {  // a state that could not be read is not written back (it would reset the queue watch)
    T.state = (await r2Read(env, T, WATCH_STATE)) || {};
    T.stateRead = true;
  });
  await phase(T, () => missedTick(env, T, ms));
  let att = null;
  await phase(T, async () => { att = new Map((await listIssues(env, T, "attention")).map((x) => [x.title, x.number])); });
  await phase(T, () => queueTick(env, T, ms, att));
  await phase(T, () => rerunTick(env, T, ms, att));
}

async function health(env) {
  if (!env.DATA_R2) return new Response("ok");
  let h;
  try {
    const o = await env.DATA_R2.get(HEARTBEAT);
    h = o ? await o.json() : null;
  } catch {
    return new Response("ok");
  }
  const t = h ? Date.parse(h.at) : NaN;
  const age = isFinite(t) ? Math.max(0, Math.round((Date.now() - t) / 60000)) : null;
  // db: whether the D1 binding DB is there (POST /ask's database tools); the deploy prints it
  return new Response(JSON.stringify({ ok: age !== null && age <= HEALTH_MAX_MIN, last_tick: isFinite(t) ? h.at : null, age_min: age, db: !!env.DB }),
    { headers: { ...JSON_HDR, "cache-control": "no-store" } });
}

const MAX_BODY = 8 * 1024;
const IP_DAILY_CAP = 10;      // feedback + scan posts per IP per UTC day (best-effort, per isolate)
const GLOBAL_DAILY_CAP = 100; // feedback + scan issues per rolling 24 h, counted from GitHub
const SCAN_DEDUPE_DAYS = 7;
const ipHits = new Map();     // ip -> { day, n }
const ASK_IP_DAILY_CAP = 100; // /ask questions per IP per UTC day (best-effort, per isolate; the test runner asks 24 in a row)
const askIpHits = new Map();

// /data in isolate memory. The Cache API is a no-op on workers.dev, so without this every /data request went to api.github.com.
// Best-effort like ipHits: per isolate, gone when it is evicted. After DATA_TTL_MS a copy is re-checked with GitHub using its
// ETag (GitHub answers 304 without the body; conditional 304s do not count against the token's rate limit).
const DATA_TTL_MS = 60 * 1000;
const DATA_MEM_BUDGET = 32 * 1024 * 1024; // bytes held across files (an isolate has 128 MB)
const DATA_MEM_MAX_FILE = 4 * 1024 * 1024;
const dataMem = new Map();     // encoded path -> { body: Uint8Array, etag (content), gEtag (GitHub's), at, src: "r2" | "gh", r2etag }; LRU first
let dataMemBytes = 0;
const dataPending = new Map(); // encoded path -> { p, at }: the one read in flight (concurrent requests share it)
// A shared read belongs to the request that started it; if that request is cancelled, its promise may never settle. Each
// waiter therefore waits at most PENDING_WAIT_MS, and an entry older than PENDING_MAX_MS is replaced by a new read.
const PENDING_WAIT_MS = 25 * 1000;
const PENDING_MAX_MS = 20 * 1000;
const NOT_FOUND_TTL_MS = 60 * 1000;
const notFound = new Map();    // encoded path -> time a 404 was seen (each 404 cost a GitHub call)
const quoteMem = new Map();    // Yahoo symbol -> { v, at } (the Cache API does nothing on workers.dev)
const QUOTE_TTL_MS = 60 * 1000;

// `p`, or a rejection after `ms` (timer in the caller's own request).
function within(p, ms) {
  let t;
  return Promise.race([p, new Promise((_, rej) => { t = setTimeout(() => rej(new Error("timeout")), ms); })]).finally(() => clearTimeout(t));
}

// R2 copy of docs/data (see the header). The state is per isolate like dataMem.
const R2_PREFIX = "app/";
const R2_MANIFEST = "app/_manifest.json";
const FRESH_TTL_MS = 60 * 1000;     // re-check R2 against GitHub main at most this often per isolate
const FRESH_MAX_MS = 3 * 60 * 1000; // a result older than this is waited for; younger, it is used while the re-check runs
const COMPARE_MAX_BYTES = 1024 * 1024; // a larger compare response is not parsed (CPU), see checkFresh
let fresh = null;        // { at, mEtag, sha, ref, failed: Set, main, mainEtag, stale: Set of paths | null (null = trust nothing) }
const REFS = new Set(["main", "data"]);
// authored on main (Claude's research, the owner's schedule): read from main, never from R2 or the data branch
const MAIN_PATHS = new Set(["data/theses.json", "data/industry_why.json", "data/schedule.json", "data/lessons.jsonl",
  "data/research_runs.jsonl"]);
function defaultRef(env) {
  return env && REFS.has(env.DATA_REF) ? env.DATA_REF : "main";
}
// GitHub branch for one /data path: main for paths outside data/ and for MAIN_PATHS, else the manifest's branch
function refFor(env, st, path) {
  if (!path.startsWith("data/") || MAIN_PATHS.has(path)) return "main";
  return st && REFS.has(st.ref) ? st.ref : defaultRef(env);
}
let freshPending = null;
let freshPendingAt = 0;

// The R2 manifest, parsed, held in isolate memory for MAN_TTL_MS: the freshness check and /data/_version share one read and
// one parse (the manifest lists every docs/data file, about 6,000). A re-read is conditional (R2 answers without the body when
// the manifest did not change). man = { at, m } with m = { etag, sha, ct, at, ref, failed: Set, blobs: {path: blob id} } or
// null (nothing uploaded yet).
const MAN_TTL_MS = 30 * 1000;
let man = null;
let manPending = null;
let manPendingAt = 0;

async function readManifest(env) {
  const prev = man && man.m;
  const obj = await env.DATA_R2.get(R2_MANIFEST, prev && prev.etag ? { onlyIf: { etagDoesNotMatch: prev.etag } } : undefined);
  let m = null;
  if (obj !== null && typeof obj.text === "function") {  // a body: the manifest changed (or the first read)
    const j = JSON.parse(await obj.text());
    m = {
      etag: obj.etag,
      sha: typeof j.sha === "string" && /^[0-9a-f]{40}$/.test(j.sha) ? j.sha : null,
      ct: Number(j.ct) || 0,
      at: typeof j.at === "string" ? j.at : null,
      ref: REFS.has(j.ref) ? j.ref : null,
      failed: new Set(Array.isArray(j.failed) ? j.failed : []),
      blobs: j.blobs && typeof j.blobs === "object" && !Array.isArray(j.blobs) ? j.blobs : {},
    };
  } else if (obj !== null) m = prev || null;  // unchanged since the copy held
  man = { at: Date.now(), m };
  return m;
}

// The manifest (see readManifest), read again when the copy held is MAN_TTL_MS old. Throws when R2 fails.
async function manifest(env) {
  if (man && Date.now() - man.at < MAN_TTL_MS) return man.m;
  if (!manPending || Date.now() - manPendingAt > PENDING_MAX_MS) {
    manPendingAt = Date.now();
    const mine = readManifest(env).finally(() => {
      if (manPending === mine) manPending = null;
    });
    manPending = mine;
  }
  return within(manPending, PENDING_WAIT_MS);
}

function dataMemSet(enc, e) {
  const old = dataMem.get(enc);
  if (old) {
    dataMem.delete(enc);
    dataMemBytes -= old.body.byteLength;
  }
  if (e.body.byteLength > DATA_MEM_MAX_FILE) return;
  dataMem.set(enc, e);
  dataMemBytes += e.body.byteLength;
  for (const [k, v] of dataMem) {
    if (dataMemBytes <= DATA_MEM_BUDGET) break;
    dataMem.delete(k);
    dataMemBytes -= v.body.byteLength;
  }
}

async function sha256Hex(buf) {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", buf));
  return Array.from(d.slice(0, 16), (b) => b.toString(16).padStart(2, "0")).join("");
}

// The ETag the app sees: derived from the bytes, so the R2 and GitHub copies of one file share it and a switch of source
// around a publish is a 304, not a second download (cost report 26 Nov 2026). Hashed once per new body (native SHA-256).
async function contentEtag(body) {
  return `"c${await sha256Hex(body)}"`;
}

// One GitHub read of docs/<enc>: { body, etag, at }, or { status } when GitHub refused. A held copy's ETag goes as If-None-Match.
async function readData(env, enc, held, ref = "main") {
  const headers = { accept: "application/vnd.github.raw" };
  // GitHub's own ETag (per branch); the app sees the content ETag
  if (held && held.gEtag && (held.gRef || "main") === ref) headers["if-none-match"] = held.gEtag;
  const r = await gh(env, `/contents/docs/${enc}?ref=${ref}`, { headers });
  if (r.status === 304 && held) {
    held.at = Date.now();
    return held;
  }
  if (!r.ok) return { status: r.status };
  const body = new Uint8Array(await r.arrayBuffer());
  const e = { body, etag: await contentEtag(body), gEtag: r.headers.get("etag"), gRef: ref, at: Date.now(), src: "gh" };
  dataMemSet(enc, e);
  return e;
}

// One freshness check (see the header). Never throws for GitHub trouble. When main cannot be read, the last stale set found
// for this manifest commit is kept; without one the state is "trust nothing" (stale null): files come from GitHub, and from R2
// only when that GitHub read fails (loadData). Until 26 Nov 2026 one failed /commits/main call meant "trust everything" and R2
// served files older than main (audit).
async function checkFresh(env) {
  const prev = fresh;
  const st = { at: Date.now(), mEtag: null, sha: null, ref: defaultRef(env), failed: new Set(), main: null, mainEtag: null, stale: null,
    blobs: null };
  const m = await manifest(env);
  if (m === null) return st;  // nothing uploaded yet
  st.sha = m.sha;
  st.failed = m.failed;
  st.blobs = m.blobs;  // the blob ids at st.sha (/data/_version: a MAIN_PATHS file unchanged since then has that version on main)
  if (m.ref) st.ref = m.ref;
  st.mEtag = m.etag;
  if (!st.sha) return st;
  // `main` / `mainEtag` hold the tip of st.ref; a branch switch starts afresh (nothing of the other branch carries over)
  const sameRef = prev && (prev.ref || "main") === st.ref;
  const same = sameRef && prev.sha === st.sha && prev.stale;  // what the last check found for this manifest commit
  try {
    const h = { accept: "application/vnd.github.sha" };
    if (sameRef && prev.mainEtag) h["if-none-match"] = prev.mainEtag;
    const r = await gh(env, `/commits/${st.ref}`, { headers: h });
    if (r.status === 304 && sameRef && prev.main) {
      st.main = prev.main;
      st.mainEtag = prev.mainEtag;
    } else if (r.ok) {
      st.main = (await r.text()).trim();
      st.mainEtag = r.headers.get("etag");
    }
  } catch {
    // network: below
  }
  if (!st.main) {
    st.stale = same ? prev.stale : null;
    return st;
  }
  if (st.main === st.sha) {
    st.stale = new Set();
    return st;
  }
  if (same && prev.main === st.main) {  // (same implies the same branch)
    st.stale = prev.stale;
    return st;
  }
  try {
    const r = await gh(env, `/compare/${st.sha}...${st.main}?per_page=1`, { headers: { accept: "application/vnd.github+json" } });
    // a daily push makes this response several MB of patches; parsing it can exceed the Free plan's 10 ms CPU. Above
    // COMPARE_MAX_BYTES it is treated like "300 or more files": stale stays null and files come from GitHub until appsync
    // records the new commit (cost report 26 Nov 2026)
    const len = Number(r.headers.get("content-length"));
    let raw = null;
    if (r.ok && !(len > COMPARE_MAX_BYTES)) {
      const buf = await r.arrayBuffer();
      if (buf.byteLength <= COMPARE_MAX_BYTES) raw = buf;
    } else if (r.body) {
      r.body.cancel().catch(() => {});
    }
    if (r.ok && raw) {
      const j = JSON.parse(new TextDecoder().decode(raw));
      const files = Array.isArray(j.files) ? j.files : [];
      if ((j.status === "ahead" || j.status === "identical") && files.length < 300) {  // GitHub lists at most 300 files
        st.stale = new Set();
        for (const f of files) {
          for (const n of [f.filename, f.previous_filename]) if (typeof n === "string" && n.startsWith("docs/")) st.stale.add(n.slice(5));
        }
      }
    } else if (r.status >= 500 && same) st.stale = prev.stale;
  } catch {
    if (same) st.stale = prev.stale;
  }
  return st;
}

// The freshness state, or null without an R2 binding. Re-checked at most once per FRESH_TTL_MS; up to FRESH_MAX_MS old it is
// used while the re-check runs in the background.
async function r2State(env, ctx) {
  if (!env.DATA_R2) return null;
  const age = fresh ? Date.now() - fresh.at : Infinity;
  if (age < FRESH_TTL_MS) return fresh;
  if (!freshPending || Date.now() - freshPendingAt > PENDING_MAX_MS) {
    freshPendingAt = Date.now();
    const mine = checkFresh(env)
      .then((s) => (fresh = s))
      .catch((err) => {  // R2 itself failed: keep the last state (or trust nothing) and try again in a minute
        console.error(`r2 manifest: ${String(err).slice(0, 200)}`);
        fresh = fresh ? { ...fresh, at: Date.now() } : { at: Date.now(), sha: null, failed: new Set(), stale: null };
        return fresh;
      })
      .finally(() => {
        if (freshPending === mine) freshPending = null;
      });
    freshPending = mine;
  }
  if (age < FRESH_MAX_MS) {
    ctx.waitUntil(freshPending.catch(() => {}));
    return fresh;
  }
  // the check may belong to a cancelled request: wait a bounded time, then trust nothing (GitHub) for this request
  // (an older state could vouch for R2 files changed since; its sha and failed list still allow the R2 fallback in loadData)
  return within(freshPending, PENDING_WAIT_MS)
    .catch(() => ({ at: 0, sha: fresh ? fresh.sha : null, ref: fresh ? fresh.ref : undefined, failed: fresh ? fresh.failed : new Set(),
      stale: null }));
}

function r2Serves(st, path) {
  return !!(st && st.sha && st.stale && path.startsWith("data/") && !MAIN_PATHS.has(path) && !st.stale.has(path) &&
    !st.failed.has(path));
}

// One read of docs/<path>: R2 when the freshness state allows it and R2 has the object, else GitHub (readData).
async function loadData(env, ctx, enc, path, held) {
  const st = await r2State(env, ctx);
  if (r2Serves(st, path)) {
    try {
      const fromR2 = held && held.src === "r2";
      const obj = await env.DATA_R2.get(R2_PREFIX + path, fromR2 ? { onlyIf: { etagDoesNotMatch: held.r2etag } } : undefined);
      if (obj !== null) {
        if (typeof obj.arrayBuffer !== "function") {  // precondition failed: the copy held is current
          held.at = Date.now();
          return held;
        }
        const body = new Uint8Array(await obj.arrayBuffer());
        const e = { body, etag: await contentEtag(body), r2etag: obj.etag, at: Date.now(), src: "r2" };
        dataMemSet(enc, e);
        return e;
      }
    } catch (err) {
      console.error(`r2 ${path}: ${String(err).slice(0, 200)}`);  // R2 failed: GitHub as before
    }
  }
  let got, err = null;
  try {
    got = await readData(env, enc, held && held.src !== "r2" ? held : null, refFor(env, st, path));
  } catch (e) {
    err = e;
  }
  // GitHub failed (5xx / network) while the freshness state could not vouch for R2: R2's copy beats nothing
  if ((err || (got && got.status >= 500)) && st && st.sha && path.startsWith("data/") && !st.failed.has(path)) {
    try {
      const obj = await env.DATA_R2.get(R2_PREFIX + path);
      if (obj !== null && typeof obj.arrayBuffer === "function") {
        const body = new Uint8Array(await obj.arrayBuffer());
        const e = { body, etag: await contentEtag(body), r2etag: obj.etag, at: Date.now(), src: "r2" };
        dataMemSet(enc, e);
        return e;
      }
    } catch (e2) {
      console.error(`r2 fallback ${path}: ${String(e2).slice(0, 200)}`);
    }
  }
  if (err) throw err;
  return got;
}

// ---------------------------------------------------------------- /data/_version (app auto refresh)
// Owner, 30 Nov 2026: "app auto refresh ... I need the latest data all the time". The app asks this once a minute while it is
// open (usually a 304) and reloads only the files whose version moved. A file's version names what GET /data/<path> serves
// now: the R2 manifest's blob id for a file R2 serves (r2Serves), the same blob id for a MAIN_PATHS file unchanged on main
// since the manifest commit, else "@<tip sha>" of the branch GitHub serves it from (it moves with every commit there, so a
// change is never missed; the app's re-read is then a 304 when the bytes did not change).
const VERSION_EXTRA_MAX = 24;      // ?f= paths beyond the top-level data/*.json files (the stocks open in the app)
const TIP_TTL_MS = 60 * 1000;      // a branch tip read for /data/_version is held this long (one call, 304 when unchanged)
const tipMem = new Map();          // ref -> { at, sha, etag }
const BLOB = /^[0-9a-f]{40}$/;

// Tip sha of `ref` on GitHub (held TIP_TTL_MS per isolate), or the last one known when GitHub cannot be read. Only used when
// the freshness state has no tip for that branch: the data branch is live (MAIN_PATHS need main's tip) or there is no R2.
async function branchTip(env, ref) {
  const held = tipMem.get(ref);
  if (held && Date.now() - held.at < TIP_TTL_MS) return held.sha;
  if (held) held.at = Date.now();  // concurrent requests use the held sha while this one asks
  try {
    const h = { accept: "application/vnd.github.sha" };
    if (held && held.etag) h["if-none-match"] = held.etag;
    const r = await gh(env, `/commits/${ref}`, { headers: h });
    if (r.status === 304 && held) return held.sha;
    if (r.ok) {
      const sha = (await r.text()).trim();
      if (BLOB.test(sha)) {
        tipMem.set(ref, { at: Date.now(), sha, etag: r.headers.get("etag") });
        return sha;
      }
    } else if (r.body) r.body.cancel().catch(() => {});
  } catch {
    // network: the last tip known
  }
  return held ? held.sha : null;
}

/** Version of one /data path (see above), or null when nothing can be said. `m`: the R2 manifest; `st`: the freshness state
 *  (null without R2); `tip`: tip of the branch generated files come from; `mainTip`: tip of main. Pure: tested. */
export function fileVersion(path, m, st, tip, mainTip) {
  const ok = (b) => (typeof b === "string" && BLOB.test(b) ? b : null);
  const at = (sha) => (sha ? `@${sha}` : null);
  if (!path.startsWith("data/") || MAIN_PATHS.has(path)) {
    // read from main: the manifest commit's blob while main has not changed the file since (data branch: never known)
    if (st && st.ref === "main" && st.sha && st.stale && !st.stale.has(path) && !st.failed.has(path) && st.blobs) {
      const b = ok(st.blobs[path]);
      if (b) return b;
    }
    return at(mainTip);
  }
  const mb = m && m.blobs ? ok(m.blobs[path]) : null;
  if (r2Serves(st, path) && m && m.blobs && path in m.blobs) {
    // R2's copy: the newest manifest's blob ("?" while an upload of it is under way: the freshness state's, then the tip)
    return mb || (st.blobs ? ok(st.blobs[path]) : null) || at(tip);
  }
  return at(tip) || mb;  // GitHub at the tip; when GitHub cannot be read loadData falls back to R2's copy
}

/** The /data/_version answer (without "ok"): manifest commit, commit time, upload time, branch, tips, the version of every
 *  top-level data/*.json file the manifest lists plus MAIN_PATHS and `extra`, and `v`, one string that changes whenever
 *  anything served may have changed (the app's fallback for a path missing from `files`). Pure apart from hashing. */
export async function versionBody(m, st, tip, mainTip, extra = []) {
  const paths = new Set(extra);
  if (m && m.blobs) for (const p of Object.keys(m.blobs)) if (/^data\/[^/]+\.json$/.test(p)) paths.add(p);
  for (const p of MAIN_PATHS) if (p.endsWith(".json")) paths.add(p);
  const files = {};
  for (const p of [...paths].sort()) {
    const v = fileVersion(p, m, st, tip, mainTip);
    if (v) files[p] = v;
  }
  const ref = (m && m.ref) || (st && st.ref) || "main";
  const v = (await sha256Hex(new TextEncoder().encode(JSON.stringify([m ? m.etag : null, tip, mainTip, files])))).slice(0, 16);
  return { v, sha: m ? m.sha : null, ct: m ? m.ct : 0, at: m ? m.at : null, ref, tip: tip || null, main: mainTip || null, files };
}

// GET /data/_version[?f=data/fin/X.json,...]: see the header. Subrequests: R2 manifest 0-1 (held MAN_TTL_MS), the freshness
// check 0-2 (at most once a minute, shared with /data), branch tips 0-2 (held TIP_TTL_MS; only with the data branch or no R2).
async function dataVersion(env, ctx, req, url) {
  const extra = [];
  for (const raw of (url.searchParams.get("f") || "").split(",")) {
    const p = raw.trim();
    if (!p) continue;
    if (!/^data\/[\w\-./&]+\.json$/.test(p) || p.split("/").some((seg) => seg === "" || seg === "." || seg === "..")) return bad(400, "path");
    if (!extra.includes(p)) extra.push(p);
    if (extra.length > VERSION_EXTRA_MAX) return bad(400, "too many paths");
  }
  let m = null, st = null;
  if (env.DATA_R2) {
    try {
      m = await manifest(env);
    } catch (e) {
      console.error(`r2 manifest: ${String(e).slice(0, 200)}`);
      m = man ? man.m : null;
    }
    st = await r2State(env, ctx);
  }
  const ref = (m && m.ref) || (st && st.ref) || defaultRef(env);
  // the tip the /data route works from (the freshness state's), so a version always names what /data serves
  const tip = st && st.sha && st.ref === ref ? st.main : await branchTip(env, ref);
  const mainTip = ref === "main" ? tip : await branchTip(env, "main");
  const body = JSON.stringify({ ok: true, ...(await versionBody(m, st, tip, mainTip, extra)) });
  const etag = `"v${await sha256Hex(new TextEncoder().encode(body))}"`;
  const hdr = { ...JSON_HDR, "cache-control": "no-store", etag };
  if (etagMatches(req.headers.get("if-none-match"), etag)) return new Response(null, { status: 304, headers: hdr });
  return new Response(body, { headers: hdr });
}

// If-None-Match against our ETag; weak and strong forms compare equal (Cloudflare may weaken an ETag when it compresses).
function etagMatches(header, etag) {
  if (!header || !etag) return false;
  const norm = (t) => t.trim().replace(/^W\//, "");
  return header.split(",").some((t) => t.trim() === "*" || norm(t) === norm(etag));
}

function bad(status, msg) {
  return new Response(JSON.stringify({ ok: false, error: msg }), { status, headers: JSON_HDR });
}

async function gh(env, path, init = {}, repo = env.REPO) {
  return fetch(`https://api.github.com/repos/${repo}${path}`, {
    ...init,
    headers: {
      authorization: `Bearer ${env.GH_TOKEN}`,
      "user-agent": "narrativ-worker",
      "x-github-api-version": "2022-11-28",
      ...(init.headers || {}),
    },
  });
}

async function issue(env, title, body, labels) {
  const r = await gh(env, "/issues", {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/vnd.github+json" },
    body: JSON.stringify({ title: title.slice(0, 120), body, labels }),
  });
  if (!r.ok) return bad(502, `github ${r.status}`);
  const j = await r.json();
  return new Response(JSON.stringify({ ok: true, number: j.number }), { headers: JSON_HDR });
}

function clean(s, n) {
  return String(s ?? "").replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, "").slice(0, n);
}

// User text goes into a GitHub issue: defuse @mentions so a submission cannot notify arbitrary accounts.
function safe(s) {
  return s.replace(/@/g, "@​");
}

// Constant-time string compare for the app key (no early exit on the first differing character).
function sameKey(a, b) {
  const x = new TextEncoder().encode(String(a ?? "")), y = new TextEncoder().encode(String(b ?? ""));
  let d = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i++) d |= (x[i] ?? 0) ^ (y[i] ?? 0);
  return d === 0;
}

// Request body as text, or null when over `max` bytes (Content-Length is advisory, so the stream is counted too).
async function readCapped(req, max) {
  if (Number(req.headers.get("content-length") || 0) > max) return null;
  if (!req.body) return "";
  const reader = req.body.getReader();
  const chunks = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > max) {
      reader.cancel().catch(() => {});
      return null;
    }
    chunks.push(value);
  }
  const all = new Uint8Array(n);
  let o = 0;
  for (const c of chunks) {
    all.set(c, o);
    o += c.byteLength;
  }
  return new TextDecoder().decode(all);
}

// Best-effort per-IP daily counter in isolate memory (see header comment).
function ipLimited(req, hits = ipHits, cap = IP_DAILY_CAP) {
  const ip = req.headers.get("cf-connecting-ip") || "unknown";
  const day = new Date().toISOString().slice(0, 10);
  if (hits.size > 5000) for (const [k, v] of hits) if (v.day !== day) hits.delete(k);
  const h = hits.get(ip);
  if (!h || h.day !== day) {
    hits.set(ip, { day, n: 1 });
    return false;
  }
  return ++h.n > cap;
}

// Feedback / scan issues created in the last 24 h (up to 300 rows read) against GLOBAL_DAILY_CAP. Fails open.
async function globalCapReached(env) {
  const since = new Date(Date.now() - 864e5).toISOString();
  let n = 0;
  for (let page = 1; page <= 3; page++) {
    const r = await gh(env, `/issues?state=all&since=${since}&per_page=100&page=${page}`);
    if (!r.ok) return false;
    const rows = await r.json();
    for (const x of rows) {
      if (x.pull_request || (x.created_at || "") < since) continue;
      if ((x.labels || []).some((l) => l.name === "feedback" || l.name === "scan")) n++;
    }
    if (rows.length < 100) break;
  }
  return n >= GLOBAL_DAILY_CAP;
}

// Number of an existing "scan: SYMBOL" issue (open or closed) created in the last SCAN_DEDUPE_DAYS days, else null.
// The .NS / .BO suffix is ignored. Fails open.
async function recentScan(env, sym) {
  const since = new Date(Date.now() - SCAN_DEDUPE_DAYS * 864e5).toISOString();
  const base = (s) => s.toUpperCase().replace(/\.(NS|BO)$/, "");
  const want = base(sym);
  for (let page = 1; page <= 3; page++) {
    const r = await gh(env, `/issues?labels=scan&state=all&since=${since}&per_page=100&page=${page}`);
    if (!r.ok) return null;
    const rows = await r.json();
    for (const x of rows) {
      const m = !x.pull_request && (x.created_at || "") >= since && /^scan:\s*(\S+)\s*$/i.exec(x.title || "");
      if (m && base(m[1]) === want) return x.number;
    }
    if (rows.length < 100) break;
  }
  return null;
}

export default {
  async scheduled(event, env) {
    // one trigger every 10 minutes (wrangler.toml): start the jobs due in this slot, once a day the watchdog, then the watch
    // (missed jobs, the research queue, reruns); every GitHub and R2 call counts against the tick's budget (see `tick`)
    const ms = event.scheduledTime || Date.now();
    const T = tick(ms);
    const failed = [];
    for (const { wf, inputs } of dueRuns(ms)) {
      try {
        console.log(`tick ${new Date(ms).toISOString()}: ${wf} ${await startJob(env, T, wf, inputs)}`);
      } catch (e) {
        T.err(e);
        failed.push(wf);
      }
    }
    if (dueJobs(ms, [{ wf: "watchdog", at: [WATCHDOG_AT] }]).length) {
      T.issueCap += WATCHDOG_ISSUE_CALLS;
      try { console.log(`watchdog: ${await watchdog(env, T, ms)} issue(s) opened`); } catch (e) { T.err(e); }
    }
    await watchTick(env, T, ms);
    T.hb.calls = T.used + (env.DATA_R2 ? (T.stateRead ? 2 : 1) : 0);  // with the two writes below
    try {
      if (T.stateRead) await r2Write(env, T, WATCH_STATE, T.state);
      await r2Write(env, T, HEARTBEAT, T.hb);
    } catch (e) {
      console.error(`heartbeat: ${String(e).slice(0, 200)}`);
    }
    // Throwing marks this invocation failed in the Cloudflare dashboard (Workers > narrativ > Observability / Cron Events);
    // GitHub's backup schedules still start the jobs later.
    if (failed.length) throw new Error(`dispatch failed: ${failed.join(", ")}`);
  },

  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    if (url.pathname === "/health") return health(env);  // the only route without the key: nothing sensitive in it
    if (!env.APP_KEY || !sameKey(req.headers.get("x-app-key"), env.APP_KEY)) return bad(401, "app key");

    if (req.method === "GET" && url.pathname === "/feedback/stats") {
      // open / closed counts of in-app feedback issues (feedback #29)
      let open = 0, closed = 0;
      const items = [];
      for (let page = 1; page <= 5; page++) {
        const r = await gh(env, `/issues?labels=feedback&state=all&per_page=100&page=${page}`);
        if (!r.ok) return bad(502, `github ${r.status}`);
        const rows = (await r.json()).filter((x) => !x.pull_request);
        for (const x of rows) {
          x.state === "open" ? open++ : closed++;
          const m = (x.body || "").match(/^\[([^\]]+)\]\s*([^\n]*)/);
          const scr = (x.body || "").match(/screen `([^`]+)`/);
          items.push({ n: x.number, state: x.state, type: m ? m[1] : "Other", text: (m ? m[2] : x.title).slice(0, 200),
                       screen: scr ? scr[1] : "", date: (x.created_at || "").slice(0, 10) });
        }
        if (rows.length < 100) break;
      }
      return new Response(JSON.stringify({ ok: true, open, closed, items }), { headers: JSON_HDR });
    }

    // Delayed quotes for the app (owner's choice A, 20 Nov 2026): up to 40 symbols, from Yahoo's public chart endpoint
    // (unofficial, may be delayed). Only symbols are sent; nothing about the owner. A bare symbol is NSE (.NS); a symbol sent
    // with .BO / .NS keeps it (BSE-only holdings). Held 60 s in isolate memory: the per-symbol Cache API match + put cost two
    // extra subrequests a symbol and do nothing on workers.dev, so 40 symbols needed 120 of the Free plan's 50 (audit 26 Nov
    // 2026); now one Yahoo call a symbol, at most 40.
    if (req.method === "GET" && url.pathname === "/quotes") {
      const syms = (url.searchParams.get("s") || "").split(",").map((x) => x.trim().toUpperCase())
        .filter((x) => /^[A-Z0-9&\-]{1,20}(\.(NS|BO))?$/.test(x)).slice(0, 40);
      if (!syms.length) return bad(400, "symbols");
      const out = {};
      await Promise.all(syms.map(async (s) => {
        const ys = /\.(NS|BO)$/.test(s) ? s : `${s}.NS`;
        const m0 = quoteMem.get(ys);
        if (m0 && Date.now() - m0.at < QUOTE_TTL_MS) {
          out[s] = m0.v;
          return;
        }
        const v = await yahooQuote(ys).catch(() => null);
        if (!v) return;
        quoteMem.set(ys, { v, at: Date.now() });
        if (quoteMem.size > 2000) quoteMem.delete(quoteMem.keys().next().value);
        out[s] = v;
      }));
      return new Response(JSON.stringify({ ok: true, src: "Yahoo chart (delayed)", quotes: out }), { headers: JSON_HDR });
    }

    // Home strip (feedback #145): Nifty 50 and Sensex (Yahoo chart, delayed), Gift Nifty near-month future (NSE IX website
    // data, unofficial) and gold 22K per 10 g (Abharan's daily rate, unofficial). Each source is cached on its own; one that
    // fails is left out and the app keeps its last value.
    if (req.method === "GET" && url.pathname === "/ticker") {
      const items = (await Promise.all([
        tickYahoo(ctx, "nifty", "NIFTY 50", "^NSEI"),
        tickYahoo(ctx, "sensex", "SENSEX", "^BSESN"),
        tickGift(ctx),
        tickGold(env, ctx),
      ])).filter(Boolean);
      return new Response(JSON.stringify({ ok: true, items }), { headers: { ...JSON_HDR, "cache-control": "no-store" } });
    }

    if (req.method === "GET" && url.pathname === "/data/_version") return dataVersion(env, ctx, req, url);

    if (req.method === "GET" && url.pathname.startsWith("/data/")) {
      // Decode once, then validate the DECODED path: %26 -> & works (M&M.NS, J&KBANK.NS), %2e%2e%2f is seen as ../ and refused.
      // The path is only ever appended under docs/; a second layer of encoding (%25..) leaves a % and fails the whitelist.
      let path;
      try {
        path = decodeURIComponent(url.pathname.slice(6));
      } catch {
        return bad(400, "path");
      }
      if (!/^[\w\-./&]+\.json$/.test(path) || path.startsWith("/")) return bad(400, "path");  // whitelist has no backslash or %
      if (path.split("/").some((seg) => seg === "" || seg === "." || seg === "..")) return bad(400, "path");
      const enc = path.split("/").map(encodeURIComponent).join("/");  // & -> %26 for GitHub and the cache key
      const held = dataMem.get(enc);
      if (held) {  // mark as recently used
        dataMem.delete(enc);
        dataMem.set(enc, held);
      }
      let e = held && Date.now() - held.at < DATA_TTL_MS ? held : null;
      if (!e) {
        // edge cache: works only on a custom domain (on workers.dev match() always misses and put() is dropped)
        const cache = caches.default;
        const key = new Request(`https://cache.narrativ/${enc}`);
        const hit = await cache.match(key);
        if (hit) {
          const body = new Uint8Array(await hit.arrayBuffer());
          e = { body, etag: hit.headers.get("etag") || (await contentEtag(body)), at: Date.now() };
        } else {
          const nf = notFound.get(enc);
          if (nf && Date.now() - nf < NOT_FOUND_TTL_MS) return bad(404, "github 404");
          let pe = dataPending.get(enc);
          if (!pe || Date.now() - pe.at > PENDING_MAX_MS) {
            const entry = { at: Date.now(), p: null };
            entry.p = loadData(env, ctx, enc, path, held).finally(() => {
              if (dataPending.get(enc) === entry) dataPending.delete(enc);
            });
            dataPending.set(enc, entry);
            pe = entry;
          }
          let got;
          try {
            got = await within(pe.p, PENDING_WAIT_MS);
          } catch {
            got = held || { status: 502 };  // GitHub unreachable or the shared read never settled: the last copy held, if any
          }
          if (got.status === 404) {
            notFound.set(enc, Date.now());
            if (notFound.size > 2000) notFound.delete(notFound.keys().next().value);
          }
          if (got.status) return bad(got.status === 404 ? 404 : 502, `github ${got.status}`);
          notFound.delete(enc);
          e = got;
          const put = new Response(e.body.slice(), { headers: { ...JSON_HDR, "cache-control": "public, max-age=300", etag: e.etag } });
          ctx.waitUntil(cache.put(key, put).catch(() => {}));
        }
      }
      const hdr = { ...JSON_HDR, "cache-control": "public, max-age=300", etag: e.etag };
      if (etagMatches(req.headers.get("if-none-match"), e.etag)) return new Response(null, { status: 304, headers: hdr });
      return new Response(e.body.slice(), { headers: hdr });
    }

    if (req.method === "POST" && url.pathname === "/ask") {
      if (ipLimited(req, askIpHits, ASK_IP_DAILY_CAP)) return bad(429, "rate limit");
      const raw = await readCapped(req, MAX_BODY);
      if (raw === null) return bad(413, "too large");
      return askRoute(env, raw);
    }
    if (req.method === "POST" && (url.pathname === "/feedback" || url.pathname === "/scan")) {
      if (ipLimited(req)) return bad(429, "rate limit");
      const raw = await readCapped(req, MAX_BODY);
      if (raw === null) return bad(413, "too large");
      let b;
      try {
        b = JSON.parse(raw);
      } catch {
        return bad(400, "json");
      }
      if (!b || typeof b !== "object" || Array.isArray(b)) return bad(400, "json");
      for (const k of ["version", "screen", "dataDate", "text", "stock", "symbol", "note"]) {
        if (b[k] != null && typeof b[k] !== "string" && typeof b[k] !== "number") return bad(400, `field ${k}`);
      }
      const meta = `\n\n---\nApp ${safe(clean(b.version, 20))} · screen \`${safe(clean(b.screen, 60).replace(/`/g, "'"))}\` · data ${safe(clean(b.dataDate, 20))}`;
      if (url.pathname === "/feedback") {
        const text = safe(clean(b.text, 4000).trim());
        if (text.length < 2) return bad(400, "empty");
        const stock = clean(b.stock, 30).replace(/[^\w&.\- ]/g, "");
        const title = `feedback${stock ? ` (${stock})` : ""}: ${text.split("\n")[0].slice(0, 70)}`;
        if (await globalCapReached(env)) return bad(429, "daily limit");
        return issue(env, title, text + meta, ["feedback"]);
      }
      const sym = clean(b.symbol, 30).toUpperCase().trim();
      if (!/^[A-Z0-9&\-]+(\.(NS|BO))?$/.test(sym)) return bad(400, "symbol");
      const dup = await recentScan(env, sym);
      if (dup) return new Response(JSON.stringify({ ok: true, duplicate: true, number: dup }), { headers: JSON_HDR });
      if (await globalCapReached(env)) return bad(429, "daily limit");
      const note = safe(clean(b.note, 1000).trim());
      return issue(env, `scan: ${sym}`, (note || "Requested from the app.") + meta, ["scan"]);
    }
    return bad(404, "not found");
  },
};

// ---------------------------------------------------------------- Home strip (/ticker)
// In isolate memory first (the Cache API is a no-op on workers.dev, so every /ticker call made 4 fetches and an R2 read),
// then the edge cache (custom domain), then the source. Same TTLs as before: 30 s for prices, 1,800 s for gold.
const tickMem = new Map();     // key -> { v, at }
async function cached(ctx, key, ttl, make) {
  const m = tickMem.get(key);
  if (m && Date.now() - m.at < ttl * 1000) return m.v;
  const cache = caches.default;
  const k = new Request(`https://cache.narrativ/t/${key}`);
  const hit = await cache.match(k);
  if (hit) {
    const v = await hit.json();
    tickMem.set(key, { v, at: Date.now() });
    return v;
  }
  const v = await make().catch(() => null);
  if (v) {
    tickMem.set(key, { v, at: Date.now() });
    ctx.waitUntil(cache.put(k, new Response(JSON.stringify(v), { headers: { ...JSON_HDR, "cache-control": `public, max-age=${ttl}` } })));
  }
  return v;
}

// Previous close for a Yahoo chart: the last daily close dated before the latest price's day (IST) from a 5-day series, else
// Yahoo's own previous-close fields. chartPreviousClose is the close before the chart's range: after a holiday it was two
// sessions back (audit 26 Nov 2026: Nifty showed +2.11% for a +0.25% day), so it is the last resort only.
function prevClose(res) {
  const m = res.meta || {};
  const ist = (t) => new Date((t + 5.5 * 3600) * 1000).toISOString().slice(0, 10);
  const ts = Array.isArray(res.timestamp) ? res.timestamp : [];
  const cl = (((res.indicators || {}).quote || [])[0] || {}).close || [];
  if (m.regularMarketTime != null && ts.length) {
    const today = ist(m.regularMarketTime);
    for (let i = ts.length - 1; i >= 0; i--) {
      if (ist(ts[i]) < today && cl[i] != null && isFinite(cl[i]) && cl[i] > 0) return cl[i];
    }
  }
  for (const k of ["regularMarketPreviousClose", "previousClose", "chartPreviousClose"]) {
    if (m[k] != null && isFinite(m[k]) && m[k] > 0) return m[k];
  }
  return null;
}

// { p, prev, t } for one Yahoo symbol, or null.
async function yahooQuote(sym) {
  const y = await fetch(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(sym)}?interval=1d&range=5d`,
    { headers: { "user-agent": "Mozilla/5.0" } });
  if (!y.ok) return null;
  const res = (((await y.json().catch(() => ({}))).chart || {}).result || [])[0];
  const m = res && res.meta;
  if (!m || m.regularMarketPrice == null || !(m.regularMarketPrice > 0)) return null;
  return { p: m.regularMarketPrice, prev: prevClose(res), t: m.regularMarketTime ?? null };
}

function tickYahoo(ctx, k, name, sym) {
  return cached(ctx, k, 30, async () => {
    const q = await yahooQuote(sym);
    return q ? { k, name, ...q } : null;
  });
}

// "29-Dec-2026" -> epoch ms (UTC), or NaN.
function nseDate(s) {
  const m = /^(\d{1,2})[-\s]([A-Za-z]{3})[-\s](\d{4})/.exec(String(s || "").trim());
  const mon = m && "JANFEBMARAPRMAYJUNJULAUGSEPOCTNOVDEC".indexOf(m[2].toUpperCase());
  return m && mon >= 0 && mon % 3 === 0 ? Date.UTC(+m[3], mon / 3, +m[1]) : NaN;
}

const num = (x) => parseFloat(String(x ?? "").replace(/,/g, ""));

// The Gift Nifty row to show: the nearest expiry not yet past that has traded today; else the most traded; else the nearest.
// The feed lists far months too (audit 26 Nov 2026: row 0 was Jan 2027, 2 contracts, last trade hours old, change 0).
function giftRow(rows, now = Date.now()) {
  const today = Date.UTC(new Date(now).getUTCFullYear(), new Date(now).getUTCMonth(), new Date(now).getUTCDate());
  const fut = rows.filter((x) => x && x.SYMBOL === "NIFTY" && x.INSTRUMENTTYPE === "FUTIDX" && num(x.LASTPRICE) > 0)
    .map((x) => ({ x, exp: nseDate(x.EXPIRYDATE), n: num(x.CONTRACTSTRADED) || 0 }));
  if (!fut.length) return null;
  const live = fut.filter((f) => !(f.exp < today));
  const traded = live.filter((f) => f.n > 0).sort((a, b) => (a.exp || Infinity) - (b.exp || Infinity));
  if (traded.length) return traded[0].x;
  return (live.length ? live : fut).sort((a, b) => b.n - a.n || (a.exp || Infinity) - (b.exp || Infinity))[0].x;
}

function tickGift(ctx) {
  return cached(ctx, "gift", 30, async () => {
    const r = await fetch("https://www.nseix.com/api/market-rate?type=derivatives",
      { headers: { "user-agent": "Mozilla/5.0", referer: "https://www.nseix.com/" } });
    if (!r.ok) return null;
    const data = (await r.json()).data;
    const row = giftRow(Array.isArray(data) ? data : []);
    const p = row ? num(row.LASTPRICE) : NaN;
    if (!isFinite(p) || p <= 0) return null;
    const ch = num(row.DAYCHANGE_1 ?? row.DAYCHANGE);
    return { k: "gift", name: "GIFT NIFTY", p, prev: isFinite(ch) && p - ch > 0 ? p - ch : null, at: row.TIMESTMP || null,
             exp: row.EXPIRYDATE || null };
  });
}

// Abharan publishes one rate a day (per gram); the previous different rate is kept in R2 so the app can show the change.
function tickGold(env, ctx) {
  return cached(ctx, "gold22", 1800, async () => {
    const r = await fetch("https://services.abharan.com/api/v1/website/dailyrate", { headers: { "user-agent": "Mozilla/5.0" } });
    if (!r.ok) return null;
    const g = parseFloat(((await r.json()).data || {}).gold22);
    if (!isFinite(g) || g <= 0) return null;
    const p = g * 10;
    const today = new Date(Date.now() + 5.5 * 3600 * 1000).toISOString().slice(0, 10);
    let prev = null, date = today;
    if (env.DATA_R2) {
      // a failed or unreadable history read must not overwrite the stored history (audit 26 Nov 2026)
      const key = "ticker/gold22.json";
      let o, ok = true;
      try {
        o = await env.DATA_R2.get(key);
      } catch {
        ok = false;
      }
      let h = null; // { p, date, prev, prevDate }
      if (ok && o) {
        h = await o.json().catch(() => undefined);
        if (h === undefined || !h || typeof h !== "object") ok = false;
      }
      if (ok && h && h.p === p) {
        prev = h.prev ?? null;
        date = h.date || today;  // the day this rate was first seen (the API carries no date)
      } else if (ok) {
        prev = h ? h.p : null;
        ctx.waitUntil(env.DATA_R2.put(key, JSON.stringify({ p, date: today, prev, prevDate: h ? h.date : null })).catch(() => null));
      }
    }
    return { k: "gold22", name: "GOLD 22K · 10G", p, prev, date };
  });
}
