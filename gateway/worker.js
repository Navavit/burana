// BURANA API gateway (Cloudflare Worker) — ข้อมูลทั้งหมดอยู่ใน release ของ repository ข้อมูลแบบ private
//
//   GET  /<release>/<file>        ส่งไฟล์จาก release (รองรับ Range ให้ DuckDB อ่านบางส่วนได้) — ต้องมี token
//                                 ส่วนกลางของ path ถูกข้าม: /api-v1/points/x.json = /api-v1/x.json
//   GET  /v2/...                  API v2 กรองได้: /v2/sites /v2/obs /v2/prevruns /v2/points/<name> — ต้องมี token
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

// URL ที่เซ็นแล้วของไฟล์ใน release → {url} หรือ {status}
async function resolve(env, release, name) {
  let id = await assetId(env, release, name), url = id && await signedUrl(env, id);
  if (!url) {   // ไฟล์ถูกแทนที่ (เช่น manifest.json) → id ในแคชเก่า: ล้างแคชรายการไฟล์แล้วหาใหม่ 1 ครั้ง
    await caches.default.delete(new Request("https://cache.burana/assets/" + release));
    id = await assetId(env, release, name);
    if (!id) return {status: 404};
    url = await signedUrl(env, id);
  }
  return url ? {url} : {status: 502};
}

async function file(req, env, release, name) {
  const a = await authorize(req, env, release);
  if (a.error) return json(a.status, {error: a.error});
  if (await limited(env, "app:" + a.app, env.RATE_DATA || env.RATE)) return json(429, {error: "เรียกถี่เกินไป"});
  console.log(JSON.stringify({app: a.app, release, name, range: req.headers.get("range")}));   // บันทึกการใช้งาน
  const {url, status} = await resolve(env, release, name);
  if (!url) return json(status, {error: status === 404 ? "ไม่พบ" : "อ่านที่เก็บข้อมูลไม่ได้"});
  const h = {};
  for (const k of ["range", "if-none-match"]) if (req.headers.get(k)) h[k] = req.headers.get(k);
  const r = await fetch(url, {method: req.method, headers: h});          // ไม่ส่ง token ของเราไปยัง URL ที่เซ็นแล้ว
  const out = new Response(r.body, r);
  out.headers.set("cache-control", "private, no-store");
  out.headers.delete("set-cookie");
  return out;
}

// ---------------------------------------------------------------- API v2 (/v2/...) — กรองได้
// ไฟล์รายปีเรียงตาม (site_id, เวลา) + ดัชนีไบต์เริ่มของแต่ละเดือนต่อจุด (wxdb/api2.py) → อ่านเฉพาะช่วงไบต์ที่ขอ
// ตัดเฉพาะเดือนหัว/ท้ายทีละบรรทัด (ส่วนกลางส่งต่อตรง ๆ) — CPU ของแบบฟรีมีจำกัด
const V2 = "api-v2";
const DATASETS = {hourly: "obs-hourly", daily: "obs-daily"};
const MAX_SUB = 45;                                              // subrequest ต่อคำขอของแบบฟรีมี 50
const mem = new Map();                                           // แคช JSON ที่ parse แล้วในหน่วยความจำของ isolate

async function assetJSON(env, release, name, ttl = 300) {
  const k = release + "/" + name, hit = mem.get(k);
  if (hit && hit.t > Date.now()) return hit.v;
  const {url} = await resolve(env, release, name);
  const v = url ? await (await fetch(url)).json() : null;
  mem.set(k, {v, t: Date.now() + ttl * 1000});
  return v;
}

const lower = s => (s ?? "").toString().toLowerCase();
const list = v => (v ? v.split(",").map(x => x.trim()).filter(Boolean) : null);

export function filterSites(S, q) {
  const C = Object.fromEntries(S.columns.map((c, i) => [c, i]));
  const ids = list(q.get("site")), prov = list(q.get("province")), net = list(q.get("network")), src = list(q.get("source"));
  const name = lower(q.get("name")), ag = lower(q.get("agency"));
  return S.rows.filter(r => (!ids || ids.includes(r[C.site_id]))
    && (!prov || prov.some(p => p === r[C.province] || p === r[C.province_th]))
    && (!net || net.includes(r[C.network])) && (!src || src.includes(r[C.source]))
    && (!name || lower(r[C.name]).includes(name) || lower(r[C.site_id]).includes(name))
    && (!ag || lower(r[C.agency]).includes(ag)));
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const lastDay = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();

// แผนการอ่าน: [{release, name, start, end, a?, b?}] — a/b = ตัดบรรทัดตามวันที่ (เฉพาะเดือนหัว/ท้ายที่ไม่เต็มเดือน)
export function plan(idx, release, name, site, from, to, y) {
  const o = idx?.sites?.[site];
  if (!o) return [];
  const a = from > `${y}-01-01` ? from : `${y}-01-01`, b = to < `${y}-12-31` ? to : `${y}-12-31`;
  if (a > b) return [];
  const ma = +a.slice(5, 7), mb = +b.slice(5, 7);
  const cutA = +a.slice(8) > 1, cutB = +b.slice(8) < lastDay(y, mb);
  const seg = (m0, m1, cut) => (o[m1] > o[m0 - 1] ? [{release, name, start: o[m0 - 1], end: o[m1], ...(cut ? {a, b} : {})}] : []);
  if (ma === mb) return seg(ma, mb, cutA || cutB);
  return [...seg(ma, ma, cutA), ...(mb - ma > 1 ? seg(ma + 1, mb - 1, false) : []), ...seg(mb, mb, cutB)];
}

function streamSegments(env, segs) {
  const enc = new TextEncoder();
  return new ReadableStream({
    async pull(ctl) {
      const s = segs.shift();
      if (!s) return ctl.close();
      if (s.text) { ctl.enqueue(enc.encode(s.text)); return; }
      const r = await fetch(s.url, {headers: {range: `bytes=${s.start}-${s.end - 1}`}});
      if (!r || !r.ok) return ctl.error(new Error("อ่านที่เก็บข้อมูลไม่ได้"));
      if (!s.a) { const rd = r.body.getReader(); for (;;) { const {done, value} = await rd.read(); if (done) break; ctl.enqueue(value); } return; }
      const keep = (await r.text()).split("\n").filter(l => { const d = l.split(",", 2)[1]?.slice(0, 10); return d && d >= s.a && d <= s.b; });
      if (keep.length) ctl.enqueue(enc.encode(keep.join("\n") + "\n"));
    },
  });
}

async function v2data(req, env, q, ds, partOf, sites) {
  const from = q.get("from"), to = q.get("to");
  if (!DATE.test(from || "") || !DATE.test(to || "") || from > to) return json(400, {error: "ต้องระบุ from และ to แบบ YYYY-MM-DD (from ≤ to)"});
  const y0 = +from.slice(0, 4), y1 = +to.slice(0, 4);
  if (!sites.length) return json(404, {error: "ไม่พบจุดตามเงื่อนไข"});
  const groups = new Map();                                      // ไฟล์ (ปี × part) → จุด
  for (let y = y0; y <= y1; y++) for (const s of sites) {
    const name = `${ds}_${partOf(s)}_${y}.csv`, k = y + "/" + name;
    if (!groups.has(k)) groups.set(k, {y, name, sites: []});
    groups.get(k).sites.push(s);
  }
  const tooWide = () => json(400, {error: `คำขอกว้างเกินไป (${sites.length} จุด × ${y1 - y0 + 1} ปี) — ลดจำนวนจุดหรือช่วงเวลา`,
    hint: "ดูรายชื่อจุดด้วย /v2/sites แล้วขอทีละจุด หรือใช้ฐานข้อมูล Parquet (wxdb) สำหรับข้อมูลจำนวนมาก"});
  if (groups.size * 6 > MAX_SUB) return tooWide();              // ดัชนี + URL ของไฟล์ (รวมการอ่านแคช) ต่อไฟล์
  const segs = [];
  let columns = null;
  for (const g of groups.values()) {
    const release = `${V2}-${g.y}`, idx = await assetJSON(env, release, g.name.replace(".csv", ".idx.json"));
    if (!idx) continue;
    const mine = g.sites.flatMap(s => plan(idx, release, g.name, s, from, to, g.y));
    if (!mine.length) continue;
    const {url} = await resolve(env, release, g.name);
    if (!url) return json(502, {error: "อ่านที่เก็บข้อมูลไม่ได้"});
    columns ||= idx.columns;
    segs.push(...mine.map(x => ({...x, url})));
  }
  if (groups.size * 6 + segs.length > MAX_SUB) return tooWide();
  if (!columns) return json(404, {error: "ไม่มีข้อมูลในช่วงที่ขอ"});
  segs.unshift({text: columns.join(",") + "\n"});
  return new Response(streamSegments(env, segs), {headers: {"content-type": "text/csv; charset=utf-8", "cache-control": "private, no-store"}});
}

async function v2(req, env, path, q) {
  const a = await authorize(req, env, V2);
  if (a.error) return json(a.status, {error: a.error});
  if (await limited(env, "app:" + a.app, env.RATE_DATA || env.RATE)) return json(429, {error: "เรียกถี่เกินไป"});
  console.log(JSON.stringify({app: a.app, v2: path, q: q.toString()}));
  if (path === "" || path === "/") return json(200, {api: "burana", version: 2, docs: "https://navavit.github.io/burana/api.html",
    endpoints: ["/v2/sites", "/v2/obs", "/v2/prevruns", "/v2/points/<name>"]});
  const pm = path.match(/^\/points\/([\w\-]+)$/);
  if (pm) {
    const {url, status} = await resolve(env, V2, `points_${pm[1]}.json`);
    if (!url) return json(status, {error: status === 404 ? "ไม่พบ" : "อ่านที่เก็บข้อมูลไม่ได้"});
    const r = await fetch(url);
    return new Response(r.body, {status: r.status, headers: {...J, "cache-control": "private, no-store"}});
  }
  if (path === "/prevruns") {
    const ids = list(q.get("site"));
    if (!ids) return json(400, {error: "ต้องระบุ site (ดูจุดที่มีด้วย /v2/sites?network=tmd,metar)"});
    return v2data(req, env, q, "prevruns", () => "all", ids);
  }
  const S = await assetJSON(env, V2, "sites.json");
  if (!S) return json(502, {error: "อ่านทะเบียนจุดไม่ได้"});
  if (path === "/sites") {
    const rows = filterSites(S, q);
    if (q.get("format") === "csv") {
      const esc = v => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
      return new Response([S.columns, ...rows].map(r => r.map(esc).join(",")).join("\n") + "\n", {headers: {"content-type": "text/csv; charset=utf-8"}});
    }
    return json(200, {generated: S.generated, columns: S.columns, count: rows.length, rows, note: S.note});
  }
  if (path === "/obs") {
    const ds = DATASETS[q.get("period") || "hourly"];
    if (!ds) return json(400, {error: "period = hourly หรือ daily"});
    if (!["site", "province", "name", "agency", "source", "network"].some(k => q.get(k))) return json(400, {error: "ระบุอย่างน้อยหนึ่งเงื่อนไข: site, province, name, agency, source, network"});
    const C = Object.fromEntries(S.columns.map((c, i) => [c, i])), rows = filterSites(S, q);
    const prov = Object.fromEntries(rows.map(r => [r[C.site_id], r[C.province] || "XX"]));
    return v2data(req, env, q, ds, s => prov[s], rows.map(r => r[C.site_id]));
  }
  return json(404, {error: "ไม่พบ"});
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
    if (u.pathname === "/v2" || u.pathname.startsWith("/v2/")) return v2(req, env, u.pathname.slice(3), u.searchParams);
    const m = u.pathname.match(/^\/([\w.\-]+)\/(?:[\w.\-]+\/)*([\w.\-]+)$/);
    if (!m) return json(404, {error: "ไม่พบ"});
    return file(req, env, m[1], m[2]);
  },
};
