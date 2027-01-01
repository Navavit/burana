# API และฐานข้อมูลแบบต้องใช้ token

สถานะ: **เปิดใช้แล้ว 30 ธ.ค. 2569** (ขั้น 1–8 · ลบ release สาธารณะ 13 รายการแล้ว · เหลือตั้งวันหมดอายุ token) — gateway `https://burana-api.navavit-pon.workers.dev` · HEAT-SAFE และ workflow ใช้ token แล้ว 

## ภาพรวม

```
ผู้ใช้/แอป ──token──▶ gateway (Cloudflare Worker) ──▶ release ของ repository ข้อมูลแบบ private
หน้าเว็บ api.html ──ฟอร์มขอใช้──▶ gateway /request ──▶ KV (ผู้ดูแลอนุมัติด้วย scripts/api_admin.py)
workflow ของ BURANA ──gh (DATA_TOKEN)──▶ เขียน release ของ repository ข้อมูล
```

- ข้อมูลทั้งหมด (ฐานข้อมูล wxdb `db-*` และไฟล์ API `api-v2`, `api-v2-<ปี>`) อยู่ใน release ของ repository ข้อมูลแบบ private
- gateway: `GET /<release>/<ไฟล์>` ตรวจ token แล้วส่งไฟล์ (รองรับ Range ให้ DuckDB อ่านบางส่วน) · `POST /request` รับคำขอใช้ — `gateway/worker.js`
- token เก็บเฉพาะ hash ใน KV พร้อมชื่อแอป สิทธิ์ (`api` = release `api-*`, `db` = `api-*` + `db-*`) และวันหมดอายุ · เพิกถอนมีผลทันที
- API v2 (`<gateway>/v2/sites|obs|prevruns|points/<ชื่อ>`, 1 ม.ค. 2570): กรองตามจุด จังหวัด เจ้าของข้อมูล ช่วงเวลา — ไฟล์รายปีเรียงตาม (site_id, เวลา) + ดัชนีไบต์รายเดือน gateway อ่านเฉพาะช่วงไบต์ที่ขอ (`wxdb/api2.py`, `v2()` ใน `gateway/worker.js`) · คำขอที่ต้องอ่านเกิน ~45 ช่วงได้ 400 · API v1 (`api-v1`) เลิกใช้ 1 ม.ค. 2570
- ผู้อ่าน: `wxdb` และ `weather_catalog` อ่านผ่าน gateway เมื่อมี `BURANA_TOKEN` (`wxdb/remote.py`) · ไม่มี token = URL สาธารณะเดิม (ใช้ได้จนปิด)
- หน้าเว็บ BURANA ยังเปิดสาธารณะ (แผนที่ กราฟ ไฟล์แสดงผลใน `data/`) แต่ไม่ใช่ API

ทดสอบ gateway: `node --test gateway/worker.test.mjs`

## ค่าใช้จ่าย (ไม่มี ในระดับการใช้งานที่คาดไว้)

| ส่วน | บริการ | เพดานของแบบไม่มีค่าใช้จ่าย |
|---|---|---|
| ที่เก็บข้อมูล | release ของ GitHub private repository | ไฟล์ละ < 2 GB (ปัจจุบันรวม ~1.6 GB) |
| workflow ดึงข้อมูล | ยังรันใน repository สาธารณะนี้ | ไม่จำกัดนาที |
| gateway + KV | Cloudflare Workers | 100,000 คำขอ/วัน · KV อ่าน 100,000/เขียน 1,000 ครั้ง/วัน |
| GitHub API ของ gateway | — | 5,000 ครั้ง/ชม. (ลดด้วย cache รายชื่อไฟล์ 5 นาที และ URL ที่เซ็นแล้ว 4 นาที) |

## ขั้นเปิดใช้

ส่วนที่ต้องทำเอง (บัญชีและ token) ระบุว่า **ผู้ดูแล**

1. **ผู้ดูแล** สร้าง repository ข้อมูลแบบ private เช่น `Navavit/burana-data` (มี README 1 ไฟล์ เพื่อให้มี branch main สำหรับ lock ของ manifest)
2. **ผู้ดูแล** สร้าง fine-grained token 2 ชุด (Settings → Developer settings → Fine-grained tokens)
   - `DATA_TOKEN`: repository `burana-data` → Contents: Read and write · repository `burana` → Actions: Read and write (ให้ twhist สั่งรอบต่อไปได้)
   - `GATEWAY_GH_TOKEN`: repository `burana-data` เท่านั้น → Contents: Read-only
3. คัดลอกข้อมูล: `scripts/migrate_releases.sh Navavit/burana Navavit/burana-data` (~1.6 GB รันซ้ำได้ ข้ามไฟล์ที่ชื่อและขนาดตรงกันแล้ว) — **คัดลอกครบแล้ว 29 ธ.ค. 2569 (13 release, 1,179 ไฟล์)** · ก่อนขั้น 6 ปิด workflow `database.yml` ชั่วคราวแล้วรันซ้ำอีกรอบ เพื่อเก็บข้อมูลที่เพิ่มหลังจากนั้น
4. **ผู้ดูแล** สมัคร Cloudflare (แบบฟรี) แล้วในโฟลเดอร์ `gateway/`
   ```
   npx wrangler login
   npx wrangler kv namespace create burana        # ใส่ id ใน wrangler.toml
   npx wrangler secret put GH_TOKEN               # วาง GATEWAY_GH_TOKEN
   npx wrangler deploy                            # ได้ URL https://burana-api.<subdomain>.workers.dev
   ```
   ถ้า URL ต่างจากค่าเริ่มต้น แก้ `GATEWAY` ใน `wxdb/remote.py` และ `<meta name="gateway">` ใน `web/api.html`
5. **ผู้ดูแล** สร้าง Cloudflare API token (สิทธิ์ Workers KV Storage: Edit) ใส่ `.env`: `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `CF_KV_ID` แล้วออก token
   ```
   python scripts/api_admin.py issue "BURANA workflow" --data db --gh-secret Navavit/burana
   python scripts/api_admin.py issue "HEAT-SAFE Bangkok" --data api --gh-secret Navavit/Heat-Safe-BKK
   ```
6. ตั้งค่า repository `burana`: variable `WXDB_REPO=Navavit/burana-data` · secret `DATA_TOKEN` (`BURANA_TOKEN` ตั้งแล้วในขั้น 5) → workflow เขียน/อ่านที่ repository ข้อมูลทันที
7. ตั้งค่าแอป (เช่น HEAT-SAFE, secret ตั้งแล้วในขั้น 5): variable `HEATSAFE_API=<gateway>/api-v1/bkk_subdistrict.json` → รันแล้วตรวจผล
8. ปิดของสาธารณะ (หลังตรวจว่าแอปใช้ gateway ได้ครบ) · พร้อมกัน: Regenerate GitHub token `burana DATA_TOKEN`, `burana GATEWAY read-only`, `cron-job.org burana` ให้มีวันหมดอายุ (ตอนนี้ไม่มี) แล้ววางใหม่ใน secret `DATA_TOKEN`, `wrangler secret put GH_TOKEN` และ header ของ cron-job.org · ลบ release ฐานข้อมูลและ `api-v1` ใน repository `burana` · เลิกเขียน `data/api/v1/` บนหน้าเว็บ (`weather_heat.py`) · ลบ `remote.PUBLIC` · ปรับ README และหน้าเว็บให้ชี้ไปที่ `api.html`
9. ย้าย branch `data` (คลังดิบรายชั่วโมง) ไป repository ข้อมูล (30 ธ.ค. 2569): คัดลอก snapshot ล่าสุดเป็น commit เดียว (ประวัติเดิมถูกยุบทุกเดือนอยู่แล้ว) → workflow ใช้ `DATA_REMOTE` (token `DATA_TOKEN`) และ `persist-credentials: false` · `collector.py sync` ในเครื่องดึงจาก `WXDB_REPO` · ลบ branch `data` ใน `burana`

## เปิด/ปิดรับคำขอ

ตอนนี้**ปิดรับคำขอชั่วคราว** — หน้า `api.html` แสดงข้อความให้ติดต่อผ่าน GitHub Discussions และ gateway ตอบ `/request` ด้วย 503
เปิดรับเมื่อพร้อม: `<meta name="requests" content="open">` ใน `web/api.html` และ `REQUESTS_OPEN = "1"` ใน `gateway/wrangler.toml` แล้ว deploy ใหม่
ระหว่างปิด ผู้ดูแลออก token ให้ผู้ที่ติดต่อมาได้เองด้วย `api_admin.py issue`

## งานประจำของผู้ดูแล

```
python scripts/api_admin.py requests                 # ดูคำขอ
python scripts/api_admin.py approve <คำขอ>           # ออก token + ร่างอีเมล (ส่งเองทางอีเมลส่วนตัว)
python scripts/api_admin.py tokens | revoke <hash>
```

## ข้อมูลที่มีเงื่อนไขห้ามเผยแพร่ต่อ (เช่น ข้อมูลตามข้อตกลงกับหน่วยงาน)

ใช้ระบบเดียวกัน: เก็บใน release แยก (เช่น `lic-<แหล่ง>-*`) แล้วออก token ที่มีสิทธิ์ `lic-` เฉพาะแอปที่ข้อตกลงอนุญาต
ผลประมวลที่จะแสดงบนหน้าเว็บสาธารณะต้องเป็นไปตามเงื่อนไขของแหล่งข้อมูล
