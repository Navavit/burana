# API แบบจำกัดสิทธิ์ (v2) — แบบที่ออกไว้รอใช้

สถานะ: **ออกแบบไว้ ยังไม่เปิดใช้** — เปิดเมื่อมีแหล่งข้อมูลที่ห้ามเผยแพร่ต่อสาธารณะ (ข้อมูลตามสัญญา/ข้อตกลง เช่นข้อมูลจากหน่วยงานที่มีเงื่อนไขการใช้)

## หลักการ

API มี 2 ชั้น แยกกันตามเงื่อนไขของข้อมูล ไม่ใช่ตามผู้ใช้

| | API เปิด (v1) | API จำกัดสิทธิ์ (v2) |
|---|---|---|
| ข้อมูล | ข้อมูลเปิดที่เผยแพร่ต่อได้ (Open-Meteo, NOAA, ECMWF Open Data, ข้อมูลเปิดของหน่วยงาน) | ข้อมูลที่สัญญา/ข้อตกลงห้ามเผยแพร่ต่อสาธารณะ |
| ที่เก็บ | GitHub Pages + Releases ของ repository นี้ (สาธารณะ) | repository ข้อมูลแบบ **private** (branch `data`) |
| การดึงข้อมูล | workflow ใน repository นี้ | workflow ใน repository private — log และ key ของแหล่งข้อมูลจึงไม่เปิดเผย |
| การเข้าถึง | ไม่ต้องใช้ key | `Authorization: Bearer <token>` ผ่าน gateway (`gateway/worker.js`, Cloudflare Worker) |
| URL | `https://navavit.github.io/burana/data/api/v1/...` | `https://<gateway>/v2/<ชุดข้อมูล>/...` |

- **v1 ไม่เปลี่ยน** — แอปที่ใช้อยู่ไม่กระทบ · ข้อมูลจำกัดสิทธิ์ไม่ปะปนเข้า v1, wxdb สาธารณะ, หน้าเว็บ หรือ commit ของ repository นี้
- ผลที่ผ่านการประมวลผลแล้ว (เช่น ค่าเฉลี่ยรายเขต) จะเผยแพร่ใน v1 ได้ก็ต่อเมื่อเงื่อนไขของแหล่งข้อมูลอนุญาต — บันทึกไว้ในช่อง `licence` ของแต่ละชุดข้อมูล

## Gateway (`gateway/worker.js`)

1. รับเฉพาะ `GET /v2/...` (ตรวจรูปแบบ path กัน `..`)
2. ตรวจ token: เก็บเฉพาะ **SHA-256 ของ token** ใน secret `TOKENS` พร้อมชื่อแอป ขอบเขต (`scopes` = คำนำหน้า path ที่อนุญาต) และวันหมดอายุ
   → 401 ถ้าไม่มี/ผิด/หมดอายุ · 403 ถ้านอกขอบเขต
3. จำกัดความถี่ต่อแอป (Rate Limiting binding `RATE`) → 429
4. บันทึก log ว่าแอปใดเรียกไฟล์ใด (Workers Logs)
5. อ่านไฟล์จาก repository private ด้วย `GH_TOKEN` (fine-grained, Contents: read-only เฉพาะ repository นั้น) แล้ว cache ที่ Cloudflare 10 นาที (cache หลังผ่านการตรวจสิทธิ์เท่านั้น) · ส่งกลับด้วย `cache-control: private, no-store`

ทดสอบ: `node --test gateway/worker.test.mjs`

### ตัวอย่างการเรียกจากแอป (เช่น workflow ของ HEAT-SAFE)

```bash
curl -H "Authorization: Bearer $BURANA_TOKEN" https://<gateway>/v2/<ชุดข้อมูล>/index.json
```

token เก็บเป็น GitHub Actions secret ของแอปเท่านั้น — **ห้ามใส่ token ในหน้าเว็บหรือ JavaScript ฝั่งผู้ใช้** (ทุกคนเห็นได้) · หน้าเว็บสาธารณะของแอปแสดงได้เฉพาะผลที่เงื่อนไขของข้อมูลอนุญาต

## การจัดการ token

- ออก token: สุ่มอย่างน้อย 32 ไบต์ (`python -c "import secrets;print(secrets.token_urlsafe(32))"`) → ส่งให้ผู้ดูแลแอปทางช่องทางส่วนตัว → เพิ่ม hash ใน `TOKENS` (`wrangler secret put TOKENS`)
- 1 token ต่อ 1 แอป ขอบเขตเฉพาะชุดข้อมูลที่ต้องใช้ มีวันหมดอายุ (แนะนำ 1 ปี)
- เพิกถอน: ลบ hash ออกจาก `TOKENS` มีผลทันที

## ค่าใช้จ่าย (ยังไม่มีค่าใช้จ่ายในระดับการใช้งานที่คาดไว้)

| ส่วน | บริการ | เพดานของแบบไม่มีค่าใช้จ่าย |
|---|---|---|
| ที่เก็บข้อมูล | GitHub private repository | ไฟล์ละ ≤ 100 MB ผ่าน Contents API (ข้อมูลใหญ่กว่านี้ให้แบ่งรายเดือน) |
| การดึงข้อมูลตามรอบ | GitHub Actions ของ repository private | **2,000 นาที/เดือน** (repository สาธารณะไม่จำกัด) → ให้ workflow ส่วนนี้ดึงเฉพาะแหล่งจำกัดสิทธิ์และสั้นที่สุด |
| Gateway | Cloudflare Workers | 100,000 คำขอ/วัน |
| GitHub API ของ gateway | — | 5,000 ครั้ง/ชม. ต่อ token (ลดด้วย cache) |

ค่าธรรมเนียมข้อมูลของแหล่งข้อมูลเอง (ถ้ามี) เป็นค่าใช้จ่ายของโครงการ แยกจากโครงสร้างระบบนี้

## ขั้นตอนเปิดใช้ (เมื่อได้ข้อตกลงกับแหล่งข้อมูล)

1. อ่านเงื่อนไข: เผยแพร่ผลประมวลได้หรือไม่ ระดับใด ต้องอ้างอิงอย่างไร → กรอก `licence` ของชุดข้อมูล
2. สร้าง repository ข้อมูลแบบ private + workflow ดึงข้อมูล (key ของแหล่งข้อมูลเป็น secret ของ repository นั้น)
3. สร้างบัญชี Cloudflare (ผู้ดูแล) → `wrangler deploy gateway/worker.js` → ตั้ง secret `TOKENS`, `GH_TOKEN`, ตัวแปร `DATA_REPO`
4. ออก token ให้แอป → แอปเพิ่ม secret และเรียก v2
5. เพิ่ม endpoint ในตาราง API ของ README (ระบุว่าต้องใช้ token)
