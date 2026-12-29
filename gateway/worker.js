// BURANA restricted API gateway (Cloudflare Worker) — ตรวจ token แล้วส่งไฟล์จาก repository ข้อมูลแบบ private
// env: TOKENS (secret, JSON {"<sha256 ของ token>": {"app": "...", "scopes": ["v2/<dataset>/"], "expires": "YYYY-MM-DD"}})
//      GH_TOKEN (secret, fine-grained token: Contents read-only ของ repo ข้อมูลเท่านั้น)
//      DATA_REPO ("owner/repo"), DATA_REF (branch, ค่าเริ่มต้น "data") · RATE (Rate Limiting binding, ถ้ามี)

const json = (status, body) => new Response(JSON.stringify(body), {status, headers: {"content-type": "application/json"}});

async function sha256(s) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

export async function authorize(req, env, path) {
  const m = (req.headers.get("authorization") || "").match(/^Bearer\s+(\S+)$/i);
  if (!m) return {status: 401, error: "ต้องส่ง Authorization: Bearer <token>"};
  const t = JSON.parse(env.TOKENS || "{}")[await sha256(m[1])];
  if (!t) return {status: 401, error: "token ไม่ถูกต้อง"};
  if (t.expires && new Date().toISOString().slice(0, 10) > t.expires) return {status: 401, error: "token หมดอายุ"};
  if (!(t.scopes || []).some(s => path.startsWith(s))) return {status: 403, error: "token นี้ไม่มีสิทธิ์ชุดข้อมูลนี้"};
  return {app: t.app};
}

export default {
  async fetch(req, env, ctx) {
    if (req.method !== "GET") return json(405, {error: "GET เท่านั้น"});
    const path = new URL(req.url).pathname.replace(/^\/+/, "");
    if (!/^v2\/[\w.\-\/]+$/.test(path) || path.includes("..")) return json(404, {error: "ไม่พบ"});
    const a = await authorize(req, env, path);
    if (a.error) return json(a.status, {error: a.error});
    if (env.RATE && !(await env.RATE.limit({key: a.app})).success) return json(429, {error: "เรียกถี่เกินไป"});
    console.log(JSON.stringify({app: a.app, path}));  // audit log (Workers Logs)

    // cache ตาม path หลังผ่านการตรวจสิทธิ์แล้วเท่านั้น — ลดการเรียก GitHub API (5,000 ครั้ง/ชม.)
    const key = new Request("https://cache.burana/" + path);
    let res = await caches.default.match(key);
    if (!res) {
      const r = await fetch(`https://api.github.com/repos/${env.DATA_REPO}/contents/${path}?ref=${env.DATA_REF || "data"}`,
        {headers: {authorization: `Bearer ${env.GH_TOKEN}`, accept: "application/vnd.github.raw", "user-agent": "burana-gateway"}});
      if (r.status === 404) return json(404, {error: "ไม่พบ"});
      if (!r.ok) return json(502, {error: "อ่านที่เก็บข้อมูลไม่ได้"});
      res = new Response(r.body, {headers: {"content-type": r.headers.get("content-type") || "application/octet-stream",
                                            "cache-control": "public, max-age=600"}});
      ctx.waitUntil(caches.default.put(key, res.clone()));
    }
    const out = new Response(res.body, res);
    out.headers.set("cache-control", "private, no-store");  // ไม่ให้ proxy ระหว่างทางเก็บไว้
    return out;
  },
};
