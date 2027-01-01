// node --test gateway/worker.test.mjs — ตรวจสิทธิ์และคำขอใช้ API โดยไม่ต้องต่อ GitHub/Cloudflare
import test from "node:test";
import assert from "node:assert/strict";
import worker, {authorize, checkRequest, sha256} from "./worker.js";

const kv = () => {
  const m = new Map();
  return {m, get: async (k, t) => (m.has(k) ? (t === "json" ? JSON.parse(m.get(k)) : m.get(k)) : null),
          put: async (k, v) => { m.set(k, v); }};
};
const req = (t, init = {}) => new Request("https://gw/db-catalog/manifest.json",
  {...init, headers: {...(init.headers || {}), ...(t ? {authorization: "Bearer " + t} : {})}});

test("authorize", async () => {
  const env = {KV: kv()};
  await env.KV.put("tok:" + await sha256("good"), JSON.stringify({app: "heatsafe", scopes: ["api-"], expires: "2999-01-01"}));
  await env.KV.put("tok:" + await sha256("old"), JSON.stringify({app: "x", scopes: ["api-", "db-"], expires: "2000-01-01"}));
  assert.equal((await authorize(req(), env, "api-v1")).status, 401);
  assert.equal((await authorize(req("bad"), env, "api-v1")).status, 401);
  assert.equal((await authorize(req("old"), env, "api-v1")).status, 401);
  assert.equal((await authorize(req("good"), env, "db-catalog")).status, 403);
  assert.deepEqual(await authorize(req("good"), env, "api-v1"), {app: "heatsafe"});
});

test("checkRequest", () => {
  const ok = {name: "ก", org: "มก.", email: "a@b.co", purpose: "วิจัย", data: "api"};
  assert.equal(checkRequest(ok), null);
  assert.equal(checkRequest({...ok, email: "x"}), "อีเมลไม่ถูกต้อง");
  assert.equal(checkRequest({...ok, data: "all"}), "เลือกชุดข้อมูล");
  assert.equal(checkRequest({...ok, purpose: "x".repeat(3000)}), "ช่อง purpose ยาวเกินไป");
  assert.equal(checkRequest({...ok, website: "spam"}), "spam");
  assert.equal(checkRequest({...ok, name: " "}), "กรอกชื่อ หน่วยงาน และวัตถุประสงค์");
});

test("routes", async () => {
  const env = {KV: kv(), ORIGIN: "https://navavit.github.io", REQUESTS_OPEN: "1"};
  const post = b => worker.fetch(new Request("https://gw/request", {method: "POST", body: JSON.stringify(b)}), env);
  assert.equal((await post({name: "ก", org: "มก.", email: "a@b.co", purpose: "วิจัย", data: "db"})).status, 200);
  assert.equal([...env.KV.m.keys()].filter(k => k.startsWith("req:")).length, 1);
  assert.equal((await post({name: "", org: "", email: "", purpose: "", data: "db"})).status, 400);
  assert.equal((await worker.fetch(new Request("https://gw/request", {method: "POST", body: "{}"}), {...env, REQUESTS_OPEN: "0"})).status, 503);
  assert.equal((await worker.fetch(req(), env)).status, 401);                       // ไม่มี token → ไม่ไปถึง GitHub
  assert.equal((await worker.fetch(new Request("https://gw/../x"), env)).status, 404);
  assert.equal((await worker.fetch(new Request("https://gw/a", {method: "DELETE"}), env)).status, 405);
});

test("stale asset id after a file is replaced → refetch list, not 502", async () => {
  const store = new Map();
  globalThis.caches = {default: {match: async k => store.has(k.url) ? new Response(store.get(k.url)) : undefined,
    put: async (k, r) => { store.set(k.url, await r.text()); }, delete: async k => store.delete(k.url)}};
  let assets = [{name: "manifest.json", id: 1}];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (u) => {
    u = String(u);
    if (u.includes("/releases/tags/")) return Response.json({id: 9});
    if (u.includes("/releases/9/assets")) return Response.json(assets);
    if (u.includes("/releases/assets/")) return u.endsWith("/2") ? new Response(null, {status: 302, headers: {location: "https://s3/new"}})
                                                                 : new Response(null, {status: 404});
    if (u === "https://s3/new") return new Response("ok");
    throw new Error("unexpected " + u);
  };
  try {
    const env = {KV: kv(), DATA_REPO: "o/r"};
    await env.KV.put("tok:" + await sha256("db"), JSON.stringify({app: "w", scopes: ["api-", "db-"], expires: "2999-01-01"}));
    const get = () => worker.fetch(req("db"), env);
    assets = [{name: "manifest.json", id: 1}];
    await get();                                   // แคช id = 1
    assets = [{name: "manifest.json", id: 2}];     // อัปโหลดแทนที่ → id ใหม่
    const r = await get();
    assert.equal(r.status, 200);
    assert.equal(await r.text(), "ok");
  } finally { globalThis.fetch = realFetch; delete globalThis.caches; }
});

// ---------------------------------------------------------------- API v2
// สร้าง CSV + ดัชนีรูปแบบเดียวกับ wxdb/api2.py write_part (ตรวจเทียบกับ Python แล้ว)
export function part(columns, rows, tcol) {
  const head = columns.join(",") + "\n", ti = columns.indexOf(tcol), sites = {};
  let body = "", off = head.length;
  const by = new Map();
  for (const r of rows) { if (!by.has(r[0])) by.set(r[0], []); by.get(r[0]).push(r); }
  for (const [sid, rs] of by) {
    const starts = [], months = [];
    for (const r of rs) { const l = r.join(",") + "\n"; starts.push(off); months.push(+String(r[ti]).slice(5, 7)); body += l; off += l.length; }
    const o = [];
    for (let k = 1; k <= 12; k++) { const i = months.findIndex(m => m >= k); o.push(i < 0 ? off : starts[i]); }
    sites[sid] = [...o, off];
  }
  return {csv: head + body, idx: {header: head.length, columns, time: tcol, sites}};
}

function fakeGitHub(files) {                       // files: {"release/name": string}
  const ids = Object.keys(files);
  return async (u, init = {}) => {
    u = String(u);
    let m;
    if ((m = u.match(/releases\/tags\/(.+)$/))) return ids.some(k => k.startsWith(m[1] + "/")) ? Response.json({id: m[1]}) : new Response("", {status: 404});
    if ((m = u.match(/releases\/([^/]+)\/assets\?/))) return Response.json(ids.map((k, i) => [k, i]).filter(([k]) => k.startsWith(m[1] + "/")).map(([k, i]) => ({name: k.split("/")[1], id: i + 1})));
    if ((m = u.match(/releases\/assets\/(\d+)$/))) return new Response(null, {status: 302, headers: {location: "https://s3/" + m[1]}});
    if ((m = u.match(/^https:\/\/s3\/(\d+)$/))) {
      const body = files[ids[+m[1] - 1]], rg = (init.headers || {}).range;
      if (!rg) return new Response(body);
      const [a, b] = rg.slice(6).split("-").map(Number);
      return new Response(new TextEncoder().encode(body).slice(a, b + 1), {status: 206});
    }
    throw new Error("unexpected " + u);
  };
}

test("v2: sites filter, obs by site/province with month trimming, limits, points", async () => {
  const store = new Map();
  globalThis.caches = {default: {match: async k => store.has(k.url) ? new Response(store.get(k.url)) : undefined,
    put: async (k, r) => { store.set(k.url, await r.text()); }, delete: async k => store.delete(k.url)}};
  const cols = ["site_id", "time_utc", "t2m"], rows = [];
  for (const s of ["tmd:48455", "tmd:48456"]) for (let d = new Date(Date.UTC(2026, 0, 1)); d < Date.UTC(2027, 0, 1); d = new Date(+d + 6 * 3600e3))
    rows.push([s, d.toISOString().slice(0, 16).replace("T", " "), 30]);
  const p26 = part(cols, rows, "time_utc");
  const S = {generated: "x", columns: ["site_id", "network", "name", "province", "province_th", "agency", "source"],
    rows: [["tmd:48455", "tmd", "กรุงเทพมหานคร", "TH-10", "กรุงเทพมหานคร", "กรมอุตุนิยมวิทยา", "tmd"],
           ["tmd:48456", "tmd", "ดอนเมือง", "TH-10", "กรุงเทพมหานคร", "กรมอุตุนิยมวิทยา", "tmd"],
           ["tw:1", "tw", "คลองเตย", "TH-10", "กรุงเทพมหานคร", "สสน.", "thaiwater"]]};
  const realFetch = globalThis.fetch;
  globalThis.fetch = fakeGitHub({"api-v2/sites.json": JSON.stringify(S), "api-v2/points_bkk_subdistrict.json": '{"pointset":"bkk_subdistrict"}',
    "api-v2-2026/obs-hourly_TH-10_2026.csv": p26.csv, "api-v2-2026/obs-hourly_TH-10_2026.idx.json": JSON.stringify(p26.idx)});
  try {
    const env = {KV: kv(), DATA_REPO: "o/r"};
    await env.KV.put("tok:" + await sha256("a"), JSON.stringify({app: "hs", scopes: ["api-"], expires: "2999-01-01"}));
    const get = path => worker.fetch(new Request("https://gw" + path, {headers: {authorization: "Bearer a"}}), env);
    let j = await (await get("/v2/sites?province=กรุงเทพมหานคร&agency=อุตุ")).json();
    assert.equal(j.count, 2);
    j = await (await get("/v2/sites?source=thaiwater")).json();
    assert.deepEqual(j.rows.map(r => r[0]), ["tw:1"]);
    assert.equal((await (await get("/v2/sites?name=ดอน")).json()).count, 1);
    // จุดเดียว ข้ามเดือน ตัดหัว/ท้าย: 15 ก.พ. – 10 มี.ค. = 24 วัน × 4 ค่า/วัน
    let t = await (await get("/v2/obs?site=tmd:48455&from=2026-02-15&to=2026-03-10")).text();
    let L = t.trim().split("\n");
    assert.equal(L[0], "site_id,time_utc,t2m");
    assert.equal(L.length - 1, 24 * 4);
    assert.ok(L[1].startsWith("tmd:48455,2026-02-15 00:00") && L.at(-1).startsWith("tmd:48455,2026-03-10 18:00"));
    // ทั้งเดือน (ไม่ต้องตัด) ตามจังหวัด + หน่วยงาน
    t = await (await get("/v2/obs?province=TH-10&agency=อุตุ&from=2026-04-01&to=2026-04-30")).text();
    L = t.trim().split("\n");
    assert.equal(L.length - 1, 2 * 30 * 4);
    assert.ok(L.slice(1).every(l => l.slice(l.indexOf(",") + 1).startsWith("2026-04")));
    assert.equal((await get("/v2/obs?site=tmd:48455&from=2026-03-10&to=2026-02-01")).status, 400);
    assert.equal((await get("/v2/obs?from=2026-01-01&to=2026-01-02")).status, 400);                     // ไม่มีเงื่อนไข
    assert.equal((await get("/v2/obs?site=tmd:48455&from=2000-01-01&to=2026-12-31")).status, 400);      // กว้างเกินไป
    assert.equal((await get("/v2/obs?site=tmd:99999&from=2026-01-01&to=2026-01-02")).status, 404);
    assert.equal((await get("/v2/prevruns?from=2026-01-01&to=2026-01-02")).status, 400);
    assert.equal((await (await get("/v2/points/bkk_subdistrict")).json()).pointset, "bkk_subdistrict");
    assert.equal((await worker.fetch(new Request("https://gw/v2/sites"), env)).status, 401);
  } finally { globalThis.fetch = realFetch; delete globalThis.caches; }
});
