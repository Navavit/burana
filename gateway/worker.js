// BURANA API gateway (Cloudflare Worker) — ข้อมูลทั้งหมดอยู่ใน release ของ repository ข้อมูลแบบ private
//
//   GET  /<release>/<file>        ส่งไฟล์จาก release (รองรับ Range ให้ DuckDB อ่านบางส่วนได้) — ต้องมี token
//                                 ส่วนกลางของ path ถูกข้าม: /api-v1/points/x.json = /api-v1/x.json
//   POST /request                 รับคำขอใช้ API จากฟอร์มบนหน้าเว็บ (เก็บใน KV ไม่เปิดเผย) — ไม่ต้องมี token
//
// env  KV        KV namespace: tok:<sha256 ของ token> → {app, scopes:[คำนำหน้าชื่อ release], expires}
//                              req:<เวลา>-<สุ่ม>     → คำขอใช้ API (หมดอายุ 180 วัน)
//      GH_TOKEN  secret: fine-grained token อ่าน Contents ของ repository ข้อมูลเท่านั้น
//      DATA_REPO "owner/repo" ของ repository ข้อมูล
//      ORIGIN    หน้าเว็บที่ส่งฟอร์มได้ (CORS) เช่น https://navavit.github.io
//      RATE      Rate Limiting binding (ถ้ามี) จำกัดความถี่ของฟอร์มต่อ IP
//      RATE_DATA Rate Limiting binding ของการอ่านไฟล์ต่อแอป (DuckDB อ่าน Parquet เป็น range หลายร้อยครั้ง)
//      REQUESTS_OPEN "1" = เปิดรับคำขอผ่านฟอร์ม (ค่าอื่น = ปิดชั่วคราว ตอบ 503)

const J = {"content-type": "application/json; charset=utf-8"};
const json = (status, body, h = {}) => new Response(JSON.stringify(body), {status, headers: {...J, ...h}});
const GH = env => ({authorization: `Bearer ${env.GH_TOKEN}`, "user-agent": "burana-gateway", "x-github-api-version": "2022-11-28"});

export async function sha256(s) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

export async function authorize(req, env, release) {
  const m = (req.headers.get("authorization") || "").match(/^Bearer\s+(\S+)$/i);
  if (!m) return {status: 401, error: "ต้องส่ง Authorization: Bearer <token> · ขอ token ที่ https://navavit.github.io/burana/api.html"};
  const t = await env.KV.get("tok:" + await sha256(m[1]), "json");
  if (!t) return {status: 401, error: "token ไม่ถูกต้องหรือถูกเพิกถอน"};
  if (t.expires && new Date().toISOString().slice(0, 10) > t.expires) return {status: 401, error: "token หมดอายุ"};
  if (!(t.scopes || []).some(s => release.startsWith(s))) return {status: 403, error: "token นี้ไม่มีสิทธิ์ชุดข้อมูลนี้"};
  return {app: t.app};
}

async function limited(env, key, rl = env.RATE) {
  return rl ? !(await rl.limit({key})).success : false;
}

// ---------------------------------------------------------------- คำขอใช้ API
const FIELDS = {name: 120, org: 200, email: 200, purpose: 2000, data: 50};

export function checkRequest(b) {
  if (!b || typeof b !== "object") return "รูปแบบไม่ถูกต้อง";
  if (b.website) return "spam";                                       // ช่องดักบอต (ซ่อนจากผู้ใช้)
  for (const [k, n] of Object.entries(FIELDS)) {
    if (typeof (b[k] ?? "") !== "string" || (b[k] ?? "").length > n) return `ช่อง ${k} ยาวเกินไป`;
  }
  if (!b.name?.trim() || !b.org?.trim() || !b.purpose?.trim()) return "กรอกชื่อ หน่วยงาน และวัตถุประสงค์";
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(b.email || "")) return "อีเมลไม่ถูกต้อง";
  if (!["api", "db"].includes(b.data)) return "เลือกชุดข้อมูล";
  return null;
}

async function request(req, env) {
  const cors = {"access-control-allow-origin": env.ORIGIN || "*"};
  if (env.REQUESTS_OPEN !== "1") return json(503, {error: "ปิดรับคำขอชั่วคราว — โปรดติดต่อผู้ดูแลระบบ"}, cors);
  if (await limited(env, "req:" + (req.headers.get("cf-connecting-ip") || ""))) return json(429, {error: "ส่งถี่เกินไป"}, cors);
  let b;
  try { b = await req.json(); } catch { return json(400, {error: "รูปแบบไม่ถูกต้อง"}, cors); }
  const err = checkRequest(b);
  if (err === "spam") return json(200, {ok: true}, cors);
  if (err) return json(400, {error: err}, cors);
  const rec = Object.fromEntries(Object.keys(FIELDS).map(k => [k, b[k].trim()]));
  rec.time = new Date().toISOString();
  await env.KV.put(`req:${rec.time}-${crypto.randomUUID().slice(0, 8)}`, JSON.stringify(rec), {expirationTtl: 180 * 86400});
  return json(200, {ok: true}, cors);
}

// ---------------------------------------------------------------- ไฟล์จาก release
async function cached(key, ttl, make) {
  const k = new Request("https://cache.burana/" + key);
  const hit = await caches.default.match(k);
  if (hit) return hit.json();
  const v = await make();
  if (v != null) await caches.default.put(k, new Response(JSON.stringify(v), {headers: {"cache-control": `max-age=${ttl}`}}));
  return v;
}

async function assetId(env, release, name) {
  const ids = await cached(`assets/${release}`, 300, async () => {
    const r = await fetch(`https://api.github.com/repos/${env.DATA_REPO}/releases/tags/${release}`, {headers: GH(env)});
    if (!r.ok) return null;
    const rel = await r.json(), out = {};
    for (let p = 1; p <= 40; p++) {                                 // shortcut: ≤ 4,000 ไฟล์ต่อ release (subrequest ของแบบฟรีมี 50)
      const a = await (await fetch(`https://api.github.com/repos/${env.DATA_REPO}/releases/${rel.id}/assets?per_page=100&page=${p}`, {headers: GH(env)})).json();
      a.forEach(x => { out[x.name] = x.id; });
      if (a.length < 100) break;
    }
    return out;
  });
  return ids?.[name];
}

async function signedUrl(env, id) {
  // URL ที่ GitHub เซ็นไว้ใช้ได้ไม่กี่นาที — เก็บ 4 นาทีเพื่อลดการเรียก GitHub API (5,000 ครั้ง/ชม.)
  return cached(`url/${id}`, 240, async () => {
    const r = await fetch(`https://api.github.com/repos/${env.DATA_REPO}/releases/assets/${id}`,
      {headers: {...GH(env), accept: "application/octet-stream"}, redirect: "manual"});
    return r.headers.get("location");
  });
}

async function file(req, env, release, name) {
  const a = await authorize(req, env, release);
  if (a.error) return json(a.status, {error: a.error});
  if (await limited(env, "app:" + a.app, env.RATE_DATA || env.RATE)) return json(429, {error: "เรียกถี่เกินไป"});
  console.log(JSON.stringify({app: a.app, release, name, range: req.headers.get("range")}));   // บันทึกการใช้งาน
  let id = await assetId(env, release, name), url = id && await signedUrl(env, id);
  if (!url) {   // ไฟล์ถูกแทนที่ (เช่น manifest.json) → id ในแคชเก่า: ล้างแคชรายการไฟล์แล้วหาใหม่ 1 ครั้ง
    await caches.default.delete(new Request("https://cache.burana/assets/" + release));
    id = await assetId(env, release, name);
    if (!id) return json(404, {error: "ไม่พบ"});
    url = await signedUrl(env, id);
  }
  if (!url) return json(502, {error: "อ่านที่เก็บข้อมูลไม่ได้"});
  const h = {};
  for (const k of ["range", "if-none-match"]) if (req.headers.get(k)) h[k] = req.headers.get(k);
  const r = await fetch(url, {method: req.method, headers: h});          // ไม่ส่ง token ของเราไปยัง URL ที่เซ็นแล้ว
  const out = new Response(r.body, r);
  out.headers.set("cache-control", "private, no-store");
  out.headers.delete("set-cookie");
  return out;
}

export default {
  async fetch(req, env) {
    const u = new URL(req.url);
    if (u.pathname === "/request") {
      if (req.method === "OPTIONS") return new Response(null, {headers: {"access-control-allow-origin": env.ORIGIN || "*",
        "access-control-allow-methods": "POST", "access-control-allow-headers": "content-type"}});
      if (req.method === "POST") return request(req, env);
    }
    if (req.method !== "GET" && req.method !== "HEAD") return json(405, {error: "ไม่รองรับ"});
    if (u.pathname === "/") return json(200, {api: "burana", docs: "https://navavit.github.io/burana/api.html"});
    const m = u.pathname.match(/^\/([\w.\-]+)\/(?:[\w.\-]+\/)*([\w.\-]+)$/);
    if (!m) return json(404, {error: "ไม่พบ"});
    return file(req, env, m[1], m[2]);
  },
};
