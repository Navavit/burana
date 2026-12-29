"""จัดการคำขอใช้ API และ token ของ gateway (ผู้ดูแลระบบ รันในเครื่อง)

ตั้งค่าใน environment (หรือ .env): CF_ACCOUNT_ID, CF_API_TOKEN (สิทธิ์ Workers KV Storage: Edit), CF_KV_ID

  python scripts/api_admin.py requests                    คำขอที่รอพิจารณา
  python scripts/api_admin.py approve <คำขอ> [--days 365]  อนุมัติ → ออก token (แสดงครั้งเดียว) + ร่างอีเมลตอบ
  python scripts/api_admin.py reject <คำขอ>
  python scripts/api_admin.py issue <ชื่อแอป> --data api|db [--days 365] [--gh-secret owner/repo]
      ออก token โดยตรง (เช่น HEAT-SAFE, workflow ของ BURANA) · --gh-secret: ใส่เป็น secret BURANA_TOKEN ของ repository นั้นเลย ไม่แสดง token
  python scripts/api_admin.py tokens                      token ที่ใช้งานอยู่ (ไม่มีตัว token — เก็บเฉพาะ hash)
  python scripts/api_admin.py revoke <hash 8 ตัวแรก>

token แสดงครั้งเดียวตอนออก ส่งให้ผู้ขอทางอีเมลส่วนตัว · เพิกถอนแล้วมีผลทันที
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

import requests

SCOPES = {"api": ["api-"], "db": ["api-", "db-"]}       # คำนำหน้าชื่อ release ที่อ่านได้


def _env():
    f = Path(__file__).resolve().parents[1] / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() and not line.lstrip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip())
    try:
        return (f"https://api.cloudflare.com/client/v4/accounts/{os.environ['CF_ACCOUNT_ID']}/storage/kv/namespaces/{os.environ['CF_KV_ID']}",
                {"Authorization": f"Bearer {os.environ['CF_API_TOKEN']}"})
    except KeyError as e:
        sys.exit(f"ยังไม่ได้ตั้ง {e.args[0]} (ดู docs/API.md)")


BASE, H = None, None


def kv(method, path, **kw):
    r = requests.request(method, f"{BASE}/{path}", headers=H, timeout=30, **kw)
    if method == "GET" and r.status_code == 404:
        return None
    r.raise_for_status()
    return r


def keys(prefix):
    return [k["name"] for k in kv("GET", "keys", params={"prefix": prefix}).json()["result"]]


def get(key):
    r = kv("GET", f"values/{key}")
    return r.json() if r is not None else None


def put(key, val):
    kv("PUT", f"values/{key}", data=json.dumps(val, ensure_ascii=False).encode())


def issue(app, data, days, extra=None, gh_secret=None):
    tok = secrets.token_urlsafe(32)
    h = hashlib.sha256(tok.encode()).hexdigest()
    exp = (dt.date.today() + dt.timedelta(days=days)).isoformat()
    put(f"tok:{h}", {"app": app, "scopes": SCOPES[data], "expires": exp, "issued": dt.date.today().isoformat(), **(extra or {})})
    if gh_secret:
        import subprocess
        subprocess.run(["gh", "secret", "set", "BURANA_TOKEN", "-R", gh_secret], input=tok, text=True, check=True)
        print(f"token ของ {app} (สิทธิ์ {data}, หมดอายุ {exp}) → secret BURANA_TOKEN ของ {gh_secret} · hash: {h[:8]}")
    else:
        print(f"token ของ {app} (สิทธิ์ {data}, หมดอายุ {exp}) — แสดงครั้งเดียว:\n\n  {tok}\n\nhash: {h[:8]}")
    return tok, exp


def main(argv=None):
    global BASE, H
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("requests")
    a = sub.add_parser("approve"); a.add_argument("key"); a.add_argument("--days", type=int, default=365)
    a = sub.add_parser("reject"); a.add_argument("key")
    a = sub.add_parser("issue"); a.add_argument("app"); a.add_argument("--data", choices=SCOPES, required=True)
    a.add_argument("--days", type=int, default=365); a.add_argument("--gh-secret")
    sub.add_parser("tokens")
    a = sub.add_parser("revoke"); a.add_argument("hash")
    args = p.parse_args(argv)
    BASE, H = _env()

    if args.cmd == "requests":
        ks = keys("req:")
        for k in ks:
            r = get(k)
            print(f"\n{k.removeprefix('req:')}\n  {r['name']} · {r['org']} · {r['email']} · ข้อมูล: {r['data']}\n  {r['purpose']}")
        print(f"\nรอพิจารณา {len(ks)} คำขอ")
    elif args.cmd in ("approve", "reject"):
        key = "req:" + args.key.removeprefix("req:")
        r = get(key) or sys.exit("ไม่พบคำขอ")
        if args.cmd == "approve":
            tok, exp = issue(f"{r['org']} · {r['name']}", r["data"], args.days, {"email": r["email"]})
            print(f"\n--- ร่างอีเมลถึง {r['email']} ---\nเรียน {r['name']}\n\nอนุมัติการใช้ API ของ BURANA แล้ว (หมดอายุ {exp})\n"
                  f"token: {tok}\n\nวิธีใช้: https://navavit.github.io/burana/api.html\nโปรดเก็บ token เป็นความลับ ไม่ใส่ในหน้าเว็บหรือ repository สาธารณะ\n")
        kv("DELETE", f"values/{key}")
        print(f"{'อนุมัติ' if args.cmd == 'approve' else 'ปฏิเสธ'}แล้ว · ลบคำขอออกจากรายการ")
    elif args.cmd == "issue":
        issue(args.app, args.data, args.days, gh_secret=args.gh_secret)
    elif args.cmd == "tokens":
        for k in keys("tok:"):
            t = get(k)
            print(f"{k[4:12]}  {t['app']}  {','.join(t['scopes'])}  หมดอายุ {t.get('expires')}  {t.get('email', '')}")
    elif args.cmd == "revoke":
        ks = [k for k in keys("tok:") if k[4:].startswith(args.hash)]
        if len(ks) != 1:
            sys.exit(f"พบ {len(ks)} token ที่ขึ้นต้นด้วย {args.hash} — ระบุให้ชัดขึ้น")
        kv("DELETE", f"values/{ks[0]}")
        print(f"เพิกถอน {ks[0][4:12]} แล้ว")


if __name__ == "__main__":
    main()
