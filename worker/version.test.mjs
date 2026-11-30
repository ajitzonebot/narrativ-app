// node --test worker/version.test.mjs : GET /data/_version, the app's once-a-minute "did anything change" check
import test from "node:test";
import assert from "node:assert/strict";

const S1 = "1".repeat(40), S2 = "2".repeat(40), S9 = "9".repeat(40);
const B = (n) => String(n).repeat(40);
const realNow = Date.now;
let skew = 0;
Date.now = () => realNow() + skew;
globalThis.caches = { default: { match: async () => undefined, put: async () => {} } };

// A fresh copy of the Worker per test: its isolate memory (manifest, freshness state, tips) starts empty.
let n = 0;
const fresh = async () => (await import(`./worker.js?case=${n++}`)).default;

const manifest = (extra = {}) => ({ v: 1, sha: S1, ct: 1764500000, at: "2026-11-30T14:31:00Z", failed: [], blobs: {
  "data/picks.json": B(3), "data/research.json": B(4), "data/feed.json": B(5), "data/theses.json": B(6),
  "data/stocks/TCS.NS.json": B(7), "data/fin/M&M.NS.json": B(8), "data/charts/TCS.NS.json": B("a") }, ...extra });

/** Fake R2 (conditional reads like R2's: a precondition miss returns the object without a body) and fake GitHub. */
function fakeEnv({ man = manifest(), tips = { main: S1 }, changed = [], r2 = true } = {}) {
  const calls = [];
  const store = new Map([["app/_manifest.json", JSON.stringify(man)], ["app/data/picks.json", '{"v":2}']]);
  const etagOf = (k) => `"e${[...store.get(k)].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) >>> 0, 7)}"`;
  globalThis.fetch = async (url, init = {}) => {
    const u = new URL(url), p = u.pathname;
    const inm = (init.headers || {})["if-none-match"];
    calls.push(`GET ${p}${inm ? " (cond)" : ""}`);
    const c = /\/commits\/(\w+)$/.exec(p);
    if (c) {
      const sha = tips[c[1]];
      if (!sha) return new Response("no", { status: 404 });
      if (inm === `"t${sha}"`) return new Response(null, { status: 304 });
      return new Response(sha, { headers: { etag: `"t${sha}"` } });
    }
    if (p.includes("/compare/")) {
      return new Response(JSON.stringify({ status: "ahead", files: changed.map((f) => ({ filename: `docs/${f}` })) }));
    }
    return new Response("{}", { status: 404 });
  };
  const env = { REPO: "o/private", GH_TOKEN: "t", APP_KEY: "k" };
  if (r2) env.DATA_R2 = {
    async get(k, opts) {
      calls.push(`R2 ${k}${opts ? " (cond)" : ""}`);
      if (!store.has(k)) return null;
      const etag = etagOf(k), v = store.get(k);
      if (opts && opts.onlyIf && opts.onlyIf.etagDoesNotMatch === etag) return { etag };
      return { etag, text: async () => v, arrayBuffer: async () => new TextEncoder().encode(v).buffer };
    },
  };
  return { env, calls, store, tips };
}

const ctx = { waitUntil() {} };
const ask = (w, env, q = "", etag) => w.fetch(new Request(`https://w/data/_version${q}`, { headers: {
  "x-app-key": "k", ...(etag ? { "if-none-match": etag } : {}) } }), env, ctx);

test("R2 current: blob ids of the top-level files, a 304 on the next ask, two subrequests", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv();
  const r = await ask(w, f.env);
  assert.equal(r.status, 200);
  const j = await r.json();
  assert.equal(j.ok, true);
  assert.equal(j.sha, S1);
  assert.equal(j.ct, 1764500000);
  assert.equal(j.at, "2026-11-30T14:31:00Z");
  assert.equal(j.ref, "main");
  assert.equal(j.tip, S1);
  assert.equal(j.files["data/picks.json"], B(3));
  assert.equal(j.files["data/research.json"], B(4));
  assert.equal(j.files["data/theses.json"], B(6), "research on main unchanged since the manifest commit: its blob");
  assert.equal(j.files["data/schedule.json"], `@${S1}`, "a main file R2 does not list: main's tip");
  assert.equal(j.files["data/stocks/TCS.NS.json"], undefined, "files in folders only when asked for");
  assert.match(j.v, /^[0-9a-f]{16}$/);
  assert.deepEqual(f.calls, ["R2 app/_manifest.json", "GET /repos/o/private/commits/main"]);
  // nothing changed: 304, nothing read again inside 30 seconds
  const again = await ask(w, f.env, "", r.headers.get("etag"));
  assert.equal(again.status, 304);
  assert.equal(f.calls.length, 2);
  // /data still serves from R2 with the shared manifest read
  const d = await w.fetch(new Request("https://w/data/data/picks.json", { headers: { "x-app-key": "k" } }), f.env, ctx);
  assert.equal(await d.text(), '{"v":2}');
  assert.ok(f.calls.at(-1).startsWith("R2 app/data/picks.json"), f.calls.join("\n"));
});

test("?f= adds the open stock's files (decoded names); the ETag follows the content", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv();
  const plain = await ask(w, f.env);
  const r = await ask(w, f.env, `?f=${encodeURIComponent("data/fin/M&M.NS.json,data/stocks/TCS.NS.json,data/charts/NEW.NS.json")}`,
    plain.headers.get("etag"));
  assert.equal(r.status, 200);
  const j = await r.json();
  assert.equal(j.files["data/fin/M&M.NS.json"], B(8));
  assert.equal(j.files["data/stocks/TCS.NS.json"], B(7));
  assert.equal(j.files["data/charts/NEW.NS.json"], `@${S1}`, "not in R2: read from GitHub at the tip");
});

test("main moved: the files changed since the manifest commit carry the tip, the rest keep their blob", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv({ tips: { main: S2 }, changed: ["data/picks.json", "data/theses.json"] });
  const j = await (await ask(w, f.env)).json();
  assert.equal(j.files["data/picks.json"], `@${S2}`);
  assert.equal(j.files["data/theses.json"], `@${S2}`);
  assert.equal(j.files["data/research.json"], B(4));
  assert.equal(j.tip, S2);
  assert.ok(f.calls.length <= 3, f.calls.join("\n"));  // manifest, main's sha, one compare
});

test("an upload under way: a flagged file carries the tip", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv({ man: manifest({ failed: ["data/feed.json"] }) });
  const j = await (await ask(w, f.env)).json();
  assert.equal(j.files["data/feed.json"], `@${S1}`);
  assert.equal(j.files["data/picks.json"], B(3));
});

test("the data branch: generated files from R2, research files carry main's tip; three subrequests", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv({ man: manifest({ ref: "data" }), tips: { data: S1, main: S9 } });
  const j = await (await ask(w, f.env)).json();
  assert.equal(j.ref, "data");
  assert.equal(j.main, S9);
  assert.equal(j.files["data/picks.json"], B(3));
  assert.equal(j.files["data/theses.json"], `@${S9}`);
  assert.deepEqual(f.calls.sort(), ["GET /repos/o/private/commits/data", "GET /repos/o/private/commits/main", "R2 app/_manifest.json"]);
});

test("the manifest is read again after 30 seconds (conditionally), and a new upload changes the answer", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv();
  const first = await ask(w, f.env);
  const tag = first.headers.get("etag");
  skew = 31_000;  // the manifest is re-read; the freshness state (60 s) is still current
  assert.equal((await ask(w, f.env, "", tag)).status, 304);
  assert.equal(f.calls.filter((c) => c === "R2 app/_manifest.json (cond)").length, 1);
  // a new upload: research changed, same commit for the test's sake
  f.store.set("app/_manifest.json", JSON.stringify(manifest({ at: "2026-11-30T15:01:00Z",
    blobs: { ...manifest().blobs, "data/research.json": B("b") } })));
  skew = 62_000;
  const r = await ask(w, f.env, "", tag);
  assert.equal(r.status, 200);
  const j = await r.json();
  assert.equal(j.files["data/research.json"], B("b"));
  assert.equal(j.files["data/picks.json"], B(3));
  assert.notEqual(j.v, (await first.clone().json()).v);
  skew = 0;
});

test("without R2: every version is the GitHub tip, and v moves with it", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv({ r2: false });
  const a = await (await ask(w, f.env, "?f=data/fin/TCS.NS.json")).json();
  assert.equal(a.sha, null);
  assert.equal(a.files["data/fin/TCS.NS.json"], `@${S1}`);
  assert.equal(a.files["data/theses.json"], `@${S1}`);
  assert.deepEqual(f.calls, ["GET /repos/o/private/commits/main"]);
  f.tips.main = S2;
  skew = 61_000;
  const b = await (await ask(w, f.env, "?f=data/fin/TCS.NS.json")).json();
  assert.equal(b.files["data/fin/TCS.NS.json"], `@${S2}`);
  assert.notEqual(a.v, b.v);
  assert.deepEqual(f.calls, ["GET /repos/o/private/commits/main", "GET /repos/o/private/commits/main (cond)"]);
  skew = 0;
});

test("bad paths, too many paths and a missing key are refused", async () => {
  skew = 0;
  const w = await fresh(), f = fakeEnv();
  for (const q of ["?f=../x.json", "?f=data/../x.json", "?f=data/a.txt", "?f=app/version.json",
    `?f=${Array.from({ length: 25 }, (_, i) => `data/fin/S${i}.json`).join(",")}`]) {
    assert.equal((await ask(w, f.env, q)).status, 400, q);
  }
  const r = await w.fetch(new Request("https://w/data/_version"), f.env, ctx);
  assert.equal(r.status, 401);
});
