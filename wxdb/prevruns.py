"""พยากรณ์ย้อนหลัง ณ สถานีของกรมอุตุนิยมวิทยา จาก Open-Meteo Previous Runs API → ตาราง forecast_prevrun

ใช้ศึกษาความถูกต้องย้อนหลังหลายฤดูกาล ต่อเนื่องถึงเดือนล่าสุดที่ครบ (รอบพยากรณ์จริงรายวันอยู่ใน forecast_point) โดยเทียบกับค่าตรวจวัดของ
NOAA GHCNh / GSOD ที่สถานีเดียวกัน (site_id = tmd:<WMO>)

previous_dayN = แต่ละชั่วโมงใช้ค่าที่แบบจำลองทายไว้ล่วงหน้า 24N–24N+23 ชม. โดยประมาณ (ต่อกันจากหลายรอบ)
ไม่ใช่ Day N จากรอบเดียวแบบ WMO — ระบุใน lead_day
ตัวแปร: ฝนรายชั่วโมง (ช่วงสิ้นสุดที่ valid_time) และอุณหภูมิ 2 ม. ระยะ N = 1, 2, 3, 5, 7 วัน (10 ตัวแปร = 1 หน่วยโควตา)

โควตา Open-Meteo (ใช้งานฟรี ≤ 10,000 หน่วย/วัน): หน่วย ≈ จำนวนจุด × ⌈ตัวแปร/10⌉ × ⌈จำนวนวัน/14⌉
งานหนึ่งชิ้น = (แบบจำลอง, เดือน) ทุกสถานี ≈ 120 × 1 × 3 = 360 หน่วย · ทำต่อจากที่ค้างไว้ได้ (ดูจาก manifest)
ไฟล์: release "db-prevruns" → forecast_prevrun__<model>_<YYYY-MM>.parquet
"""
import math
import time

import pandas as pd
import requests

import weather_core as core

from . import history

RELEASE = "db-prevruns"
START = "2024-06"                                       # ถึงเดือนล่าสุดที่ครบ (ดู months)
LEADS = [1, 2, 3, 5, 7]
VARS = {"precipitation": "precip", "temperature_2m": "t2m"}
# Open-Meteo key ใน Previous Runs (ECMWF IFS ใช้ชุด 0.25° ซึ่งมีย้อนหลังถึง 2567) — ไม่รวม KMA GDPS / BOM ACCESS-G (หยุดปรับปรุง)
# โมเดล AI ของ NOAA: GraphCast มีราว มิ.ย. 2567 – พ.ค. 2569 และ AIGFS ตั้งแต่ ม.ค. 2569 ทั้งคู่ขาดเป็นบางช่วง
MODELS = ["ecmwf_ifs025", "ecmwf_aifs025_single", "gfs_global", "icon_global", "jma_gsm", "gem_global",
          "ukmo_global_deterministic_10km", "cma_grapes_global", "meteofrance_arpege_world",
          "gfs_graphcast025", "ncep_aigfs025"]
PROBE_COST = 3                                          # หน่วยโควตาของ available()
BATCH = 10                                              # จุดต่อคำขอ


def sites():
    """สถานีของกรมอุตุนิยมวิทยาที่มีใน GHCNh (มีค่าตรวจวัดย้อนหลังให้เทียบ)"""
    st = history.stations()
    return st[st.site_id.str.startswith("tmd:")].reset_index(drop=True)


def cost(n_sites, days):
    return n_sites * math.ceil(len(VARS) * len(LEADS) / 10) * math.ceil(days / 14)


def _request(model, lat, lon, start, end, tries=4):
    hv = [f"{v}_previous_day{d}" for v in VARS for d in LEADS]
    for i in range(tries):
        try:
            r = core.SESSION.get(core.PREVIOUS_RUNS_URL, params={
                "latitude": ",".join(f"{x:.4f}" for x in lat), "longitude": ",".join(f"{x:.4f}" for x in lon),
                "hourly": ",".join(hv), "models": model, "start_date": start, "end_date": end, "timezone": "GMT"}, timeout=180)
            r.raise_for_status()
            js = r.json()                               # การเชื่อมต่อถูกตัดกลางทาง: รหัส 200 แต่ JSON ขาดท้าย → ValueError
            return js if isinstance(js, list) else [js]
        except (ValueError, requests.ConnectionError, requests.Timeout, requests.HTTPError, requests.exceptions.ChunkedEncodingError) as e:
            code = e.response.status_code if isinstance(e, requests.HTTPError) else None
            if i == tries - 1 or (code and code < 500 and code != 429):    # 4xx อื่น = คำขอผิด ลองใหม่ไม่ช่วย
                raise
            print(f"⚠️ Previous Runs {model} {start}: {type(e).__name__} ลองใหม่ครั้งที่ {i + 2}/{tries}", flush=True)
            time.sleep(60 * (i + 1))


def available(model, month):
    """มีข้อมูลของแบบจำลองในเดือนนั้นหรือไม่ (ทดสอบที่กรุงเทพมหานครทั้งเดือน ทุกตัวแปร เพราะบางโมเดลขาดเป็นช่วง)"""
    p = pd.Period(month, "M")
    h = _request(model, [13.75], [100.5], str(p.start_time.date()), str(p.end_time.date()))[0]["hourly"]
    return any(v is not None for k, x in h.items() if k != "time" for v in x)


def model_month(model, month, st):
    """ทุกสถานีของแบบจำลองหนึ่งในเดือนหนึ่ง → DataFrame แบบยาว (ตัดค่าว่าง)"""
    p = pd.Period(month, "M")
    start, end = str(p.start_time.date()), str(p.end_time.date())
    out = []
    for i in range(0, len(st), BATCH):
        part = st.iloc[i:i + BATCH]
        for (_, s), j in zip(part.iterrows(), _request(model, part.lat, part.lon, start, end)):
            h = j["hourly"]
            t = pd.to_datetime(h["time"])
            for v, var in VARS.items():
                for d in LEADS:
                    x = pd.Series(h.get(f"{v}_previous_day{d}"), index=t, dtype="float32").dropna()
                    if len(x):
                        out.append(pd.DataFrame({"model_id": model, "site_id": s.site_id, "valid_time": x.index,
                                                 "lead_day": d, "var_id": var, "value": x.values}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def months(now=None):
    """START ถึงเดือนล่าสุดที่ครบ (เผื่อ 2 วันให้ต้นทางเติมวันสุดท้ายของเดือน)"""
    now = now or pd.Timestamp.now(tz="UTC").tz_localize(None)
    return [str(p) for p in pd.period_range(START, (now - pd.Timedelta(days=2)).to_period("M") - 1, freq="M")]


def todo(man):
    """งาน (model, month) ที่ยังไม่มีไฟล์ใน manifest: โมเดล AI ของ NOAA ก่อน แล้วเรียงจากเดือนล่าสุด"""
    have = {f["name"] for f in man.get("files", []) if f["release"] == RELEASE}
    skip = set(man.get("prevrun_unavailable", []))
    jobs = [(m, mo) for mo in months()[::-1] for m in MODELS
            if f"forecast_prevrun__{m}_{mo}.parquet" not in have and f"{m}_{mo}" not in skip]
    return sorted(jobs, key=lambda j: j[0] not in ("gfs_graphcast025", "ncep_aigfs025"))
