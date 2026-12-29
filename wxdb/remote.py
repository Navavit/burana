"""ที่อยู่และการยืนยันตัวตนของคลังข้อมูล (ไม่มี dependency หนัก — ใช้ได้ใน collect.yml ที่ไม่มี pyarrow)

ข้อมูลอยู่ใน release ของ repository ข้อมูลแบบ private · ผู้ใช้อ่านผ่าน gateway ด้วย token
  BURANA_TOKEN    token ที่ได้รับ (ขอที่ https://navavit.github.io/burana/api.html)
  BURANA_GATEWAY  URL ของ gateway (ค่าเริ่มต้นด้านล่าง)
ไม่มี BURANA_TOKEN = gateway ตอบ 401 (ปิด release สาธารณะแล้ว 30 ธ.ค. 2569)
"""
import os

GATEWAY = os.environ.get("BURANA_GATEWAY", "https://burana-api.navavit-pon.workers.dev").rstrip("/")


def token():
    return os.environ.get("BURANA_TOKEN", "").strip()


def base_url():
    """URL ฐานของไฟล์ใน release: <base>/<release>/<ชื่อไฟล์>"""
    return GATEWAY


def headers():
    return {"Authorization": f"Bearer {token()}"} if token() else {}


def get(release, name, **kw):
    import requests
    r = requests.get(f"{base_url()}/{release}/{name}", headers=headers(), timeout=kw.pop("timeout", 300), **kw)
    return r
