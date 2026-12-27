"""พยากรณ์จากโมเดล AI ที่ NOAA/CIRA รันทุกวัน (AI Weather Prediction reforecasts, AWS Open Data) → ตาราง forecast_point

คลัง s3://noaa-oar-mlwp-data (ฟรี ไม่ต้องลงทะเบียน): Pangu-Weather, GraphCast, FourCastNet v2, Aurora
แต่ละโมเดลรัน 2 ชุด คือเริ่มจากข้อมูลตั้งต้นของ NOAA GFS และของ ECMWF IFS · กริด 0.25° ทุก 6 ชม. ถึง 240 ชม.
ไฟล์ netCDF ทั้งโลกรอบละ 3–6 GB จึงอ่านเฉพาะก้อนข้อมูล (chunk) ที่ต้องใช้ด้วย HTTP range ไม่โหลดทั้งไฟล์

เก็บ: รอบ 00 UTC · ล่วงหน้า 6–168 ชม. · อุณหภูมิ 2 ม. ทุกโมเดล และฝนสะสม 6 ชม. ของ GraphCast
(Pangu-Weather, FourCastNet v2 และ Aurora ไม่พยากรณ์ฝน) · ณ จุดกริดที่ใกล้สถานีกรมอุตุฯ ที่สุด
ฝน: value = ฝนสะสมใน 6 ชม. ที่สิ้นสุด valid_time (ต่างจากแหล่งอื่นที่เป็นรายชั่วโมง)
งานหนึ่งชิ้น = (แบบจำลอง, เดือน) · ไฟล์: release "db-mlwp" → forecast_point__mlwp_<model>_<YYYY-MM>.parquet
"""
import io
import re
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests

from . import prevruns

RELEASE = "db-mlwp"
BUCKET = "https://noaa-oar-mlwp-data.s3.amazonaws.com"
START = prevruns.START
STEPS = range(1, 29)                                    # ดัชนีเวลาในไฟล์: 6, 12, …, 168 ชม.
VARS = {"t2": ("t2m", lambda x: x - 273.15), "apcp": ("precip", lambda x: np.maximum(x * 1000, 0))}   # ฝนติดลบเล็กน้อยจากโมเดล → 0
# model_id → (โฟลเดอร์ในคลัง, ตัวแปร)
MODELS = {f"{m}_{init}": (f"{code}_{init.upper()}", ["t2", "apcp"] if m == "graphcast" else ["t2"])
          for m, code in [("pangu", "PANG_v100"), ("graphcast", "GRAP_v100"), ("fourcastnet2", "FOUR_v200"), ("aurora", "AURO_v100")]
          for init in ("gfs", "ifs")}
NAMES = {"pangu": "Pangu-Weather", "graphcast": "GraphCast", "fourcastnet2": "FourCastNet v2", "aurora": "Aurora"}
S = requests.Session()


def _get(url, headers=None, tries=4):
    for i in range(tries):
        try:
            r = S.get(url, headers=headers, timeout=120)
            r.raise_for_status()
            return r
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
            if i == tries - 1 or (isinstance(e, requests.HTTPError) and e.response.status_code < 500):
                raise
            time.sleep(10 * (i + 1))


class _Remote(io.RawIOBase):
    """ไฟล์บน S3 แบบอ่านทีละบล็อกด้วย HTTP range (ให้ h5py อ่าน metadata ได้โดยไม่โหลดทั้งไฟล์)"""
    def __init__(self, url, size, block=1 << 20):
        self.url, self.size, self.block, self.pos, self.cache = url, size, block, 0, {}

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos

    def seek(self, off, whence=0):
        self.pos = {0: off, 1: self.pos + off, 2: self.size + off}[whence]
        return self.pos

    def readinto(self, buf):
        n, out = min(len(buf), self.size - self.pos), bytearray()
        while len(out) < n:
            b, o = divmod(self.pos + len(out), self.block)
            if b not in self.cache:
                end = min(self.size, (b + 1) * self.block) - 1
                self.cache[b] = _get(self.url, {"Range": f"bytes={b * self.block}-{end}"}).content
            out += self.cache[b][o:o + n - len(out)]
        buf[:n] = out
        self.pos += n
        return n


def decode(raw, shape, filter_mask=0):
    """ก้อนข้อมูล HDF5 ที่บีบด้วย shuffle + gzip (ตามที่ไฟล์ในคลังใช้) → float32"""
    assert filter_mask == 0, "ก้อนข้อมูลนี้ข้ามตัวกรอง ไม่ตรงกับที่รองรับ"
    b = np.frombuffer(zlib.decompress(raw), np.uint8)
    return b.reshape(4, -1).T.copy().view("<f4").reshape(shape)


def runs(code, month):
    """ไฟล์รอบ 00 UTC ของเดือนหนึ่ง → {วันที่: (url, ขนาด)}"""
    p, out = pd.Period(month, "M"), {}
    token = ""
    while True:
        r = _get(f"{BUCKET}/?list-type=2&prefix={code}/{p.year}/{p.month:02d}"
                 + (f"&continuation-token={requests.utils.quote(token)}" if token else "")).text
        for k, s in re.findall(r"<Key>([^<]+)</Key>.*?<Size>(\d+)</Size>", r, flags=re.S):
            m = re.search(r"_(\d{8})00_f000_f240_06\.nc$", k)
            if m:
                out[m.group(1)] = (f"{BUCKET}/{k}", int(s))
        token = (re.findall(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", r) or [""])[0]
        if not token:
            return out


def one_run(url, size, variables, ij):
    """รอบเดียว → DataFrame(valid_time, lead_h, var, จุดละคอลัมน์)"""
    import h5py
    f = _Remote(url, size)
    with h5py.File(f, "r") as h:
        t0 = pd.to_datetime(int(h["time"][0]), unit="s")
        lead = (h["time"][:] - h["time"][0]) // 3600
        jobs = [(v, s, h[v].id.get_chunk_info(s)) for v in variables for s in STEPS]
        shape = h["t2"].shape[1:]
    with ThreadPoolExecutor(8) as ex:
        raws = list(ex.map(lambda j: _get(url, {"Range": f"bytes={j[2].byte_offset}-{j[2].byte_offset + j[2].size - 1}"}).content, jobs))
    rows = []
    for (v, s, ci), raw in zip(jobs, raws):
        x = decode(raw, shape, ci.filter_mask)[ij[0], ij[1]]
        rows.append({"init_time": t0, "valid_time": t0 + pd.Timedelta(hours=int(lead[s])), "lead_h": int(lead[s]),
                     "var_id": VARS[v][0], "values": VARS[v][1](x.astype("float64"))})
    return rows


def model_month(model, month, st):
    """ทุกสถานีของแบบจำลองหนึ่งในเดือนหนึ่ง → DataFrame แบบยาวตามโครงสร้าง forecast_point (ว่าง = ไม่มีข้อมูล)"""
    code, variables = MODELS[model]
    files = runs(code, month)
    if not files:
        return pd.DataFrame()
    lat, lon = st.lat.to_numpy(), st.lon.to_numpy() % 360
    ij = (np.round((90 - lat) / 0.25).astype(int), np.round(lon / 0.25).astype(int) % 1440)   # กริด 90→−90, 0→359.75
    out, now = [], pd.Timestamp.now(tz="UTC").tz_localize(None).floor("s")
    for day in sorted(files):
        url, size = files[day]
        try:
            rows = one_run(url, size, variables, ij)
        except (OSError, KeyError, ValueError, requests.RequestException) as e:   # ไฟล์เสีย (รวม chunk index เกินช่วง) หรือขาดตัวแปร: ข้ามวันนั้น
            print(f"⚠️ {model} {day}: {type(e).__name__}: {e}", flush=True)
            continue
        for r in rows:
            out.append(pd.DataFrame({"model_id": model, "init_time": r["init_time"], "fetched_at": now, "site_id": st.site_id.to_numpy(),
                                     "valid_time": r["valid_time"], "lead_h": r["lead_h"], "var_id": r["var_id"], "value": r["values"]}))
    return pd.concat(out, ignore_index=True).dropna(subset=["value"]) if out else pd.DataFrame()


def todo(man):
    """งาน (model, month) ที่ยังไม่มีไฟล์ใน manifest: ชุดที่เริ่มจาก GFS ก่อน แล้วเรียงจากเดือนล่าสุด"""
    have = {f["name"] for f in man.get("files", []) if f["release"] == RELEASE}
    skip = set(man.get("mlwp_unavailable", []))
    jobs = [(m, mo) for mo in prevruns.months()[::-1] for m in MODELS
            if f"forecast_point__mlwp_{m}_{mo}.parquet" not in have and f"{m}_{mo}" not in skip]
    return sorted(jobs, key=lambda j: not j[0].endswith("_gfs"))
