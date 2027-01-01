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
