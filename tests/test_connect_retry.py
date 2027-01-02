"""wxdb.connect: manifest เก่า (ไฟล์ถูกรวมระหว่างอ่าน → 404) ต้องอ่าน manifest ใหม่แล้วทำต่อ"""
import tempfile
import unittest
from unittest import mock

import pandas as pd
import requests

import wxdb
from wxdb import store


class ConnectRetry(unittest.TestCase):
    def test_stale_manifest(self):
        calls = {"m": 0, "d": 0}

        def man(fresh=None):
            calls["m"] += 1
            return {"files": [{"table": "site", "release": "db-catalog",
                               "name": "old.parquet" if calls["m"] == 1 else "site.parquet"}]}

        def dl(tag, name, dest):
            calls["d"] += 1
            if name == "old.parquet":
                r = requests.Response()
                r.status_code = 404
                raise requests.HTTPError(response=r)
            dest.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"a": [1]}).to_parquet(dest)

        with mock.patch.object(store, "load_manifest", man), mock.patch.object(store, "download", dl), \
                mock.patch("time.sleep"):
            con = wxdb.connect(cache_dir=tempfile.mkdtemp())
        self.assertEqual(con.sql("SELECT count(*) FROM site").fetchone()[0], 1)
        self.assertEqual(calls, {"m": 2, "d": 2})


if __name__ == "__main__":
    unittest.main()
