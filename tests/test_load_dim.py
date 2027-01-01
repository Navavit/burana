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


def test_load_dim():
    with mock.patch.object(m.store, "download", _raise(404)):
        assert m._load_dim("site", "/tmp") is None
    for code in (401, 429, 502):
        with mock.patch.object(m.store, "download", _raise(code)):
            try:
                m._load_dim("site", "/tmp")
            except requests.HTTPError:
                continue
            raise AssertionError(f"{code} ต้องหยุด ไม่ใช่คืน None")


if __name__ == "__main__":
    test_load_dim()
    print("ok")
