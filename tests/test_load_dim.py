"""python tests/test_load_dim.py — _load_dim ต้องคืน None เฉพาะเมื่อยังไม่มีตาราง (404) ไม่ใช่เมื่ออ่านพลาด (ป้องกันตาราง site/run ถูกสร้างใหม่ทับ)"""
import sys
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wxdb.__main__ as m  # noqa: E402


def _raise(code):
    r = requests.Response()
    r.status_code = code
    def f(*a, **k):
        raise requests.HTTPError(response=r)
    return f


def _man(*names):
    return lambda *a, **k: {"files": [{"release": m.store.CATALOG_TAG, "name": n} for n in names]}


def test_load_dim():
    with mock.patch.object(m.store, "download", _raise(404)), mock.patch.object(m.store, "load_manifest", _man()):
        assert m._load_dim("site", "/tmp", wait=0) is None                 # รอบแรกจริง ๆ
    for code in (404, 401, 429, 502):                                      # มีใน manifest → ต้องหยุด ไม่ใช่ None
        with mock.patch.object(m.store, "download", _raise(code)), mock.patch.object(m.store, "load_manifest", _man("site.parquet")):
            try:
                m._load_dim("site", "/tmp", wait=0)
            except requests.HTTPError:
                continue
            raise AssertionError(f"{code} ต้องหยุด ไม่ใช่คืน None")
    calls = iter([_raise(404), lambda t, n, dest: "ok"])                   # 404 ชั่วคราวหลังแทนที่ไฟล์ → ลองใหม่แล้วได้
    with mock.patch.object(m.store, "download", lambda *a: next(calls)(*a)), mock.patch.object(m.store, "load_manifest", _man("site.parquet")), \
         mock.patch.object(m.pd, "read_parquet", lambda p: "table"):
        assert m._load_dim("site", "/tmp", wait=0) == "table"


if __name__ == "__main__":
    test_load_dim()
    print("ok")
