"""ที่อยู่และการยืนยันตัวตนของคลังข้อมูล (ไม่มี dependency หนัก — ใช้ได้ใน collect.yml ที่ไม่มี pyarrow)

ข้อมูลอยู่ใน release ของ repository ข้อมูลแบบ private · ผู้ใช้อ่านผ่าน gateway ด้วย token
  BURANA_TOKEN    token ที่ได้รับ (ขอที่ https://navavit.github.io/burana/api.html)
  BURANA_GATEWAY  URL ของ gateway (ค่าเริ่มต้นด้านล่าง)
ถ้าไม่มี BURANA_TOKEN จะอ่าน URL สาธารณะของ release เดิม (ใช้ได้จนกว่าจะปิด)
"""
import os

GATEWAY = os.environ.get("BURANA_GATEWAY", "https://burana-api.navavit-pon.workers.dev").rstrip("/")
PUBLIC = "https://github.com/Navavit/burana/releases/download"   # shortcut: ลบเมื่อปิด release สาธารณะแล้ว


def token():
    return os.environ.get("BURANA_TOKEN", "").strip()


def base_url():
    """URL ฐานของไฟล์ใน release: <base>/<release>/<ชื่อไฟล์>"""
    return GATEWAY if token() else PUBLIC


def headers():
    return {"Authorization": f"Bearer {token()}"} if token() else {}


def get(release, name, **kw):
    import requests
    r = requests.get(f"{base_url()}/{release}/{name}", headers=headers(), timeout=kw.pop("timeout", 300), **kw)
    return r
