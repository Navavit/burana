"""ค่าตรวจวัดย้อนหลังจากคลังข้อมูลน้ำแห่งชาติ ThaiWater (สสน.) → ตาราง observation

บริการสาธารณะของ api-v3.thaiwater.net (ไม่ต้องลงทะเบียน) ที่รับช่วงเวลาย้อนหลังได้:
  rain_monthly_graph  ฝนรายวันของเครื่องวัดทุกหน่วยงาน (~4,800 เครื่อง) · ค่าของวันที่ D = ฝน 07:00 น. วันที่ D → 07:00 น. วันถัดไป
                      (ตรงกับไฟล์ obs/twday ทุกค่า) จึงเก็บ time = 07:00 น. วันถัดไป (= 00 UTC) period_h 24
  temperature_graph / humid_graph / pressure_graph  อุณหภูมิ ความชื้นสัมพัทธ์ ความกดอากาศ รายชั่วโมง (เวลาไทย → UTC)
                      มีเฉพาะโทรมาตรของ สสน., ฝนหลวง (พพภ) และกรมอุตุฯ (อต.; ราย 3 ชม.) · เริ่ม ~ก.ค. 2555
จุด: tw:<id> (ชุดเดียวกับโทรมาตร ThaiWater ที่ระบบเก็บรายวัน) · รายชื่อจากเครื่องที่ยังรายงานอยู่ (เครื่องที่เลิกใช้แล้วไม่ถูกดึง)
source_id = thaiwater (แหล่งเดียวกับที่เก็บรายวัน) · ค่าจากคลังเป็นค่าสุดท้าย: เมื่อเดือนใดมีไฟล์นี้แล้ว ฝนรายวันชั่วคราว
(ที่เก็บรายวันใน db-<YYYY-MM>) ของเดือนนั้นถูกตัดออก (ดู _tw_final ใน __main__) · ฝนรายชั่วโมงชั่วคราวคงไว้เพราะคลังไม่มี
งานหนึ่งชิ้น = เดือน · ไฟล์: release "db-history" → observation__thaiwater_<YYYY-MM>.parquet
"""
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

import weather_now

RELEASE = "db-history"
START = "2012-07"
BASE = "https://api-v3.thaiwater.net/api/v1/thaiwater30/public"
MET = {"temperature": "t2m", "humid": "rh2m", "pressure": "pres"}
MET_AGENCIES = {"สสน.", "พพภ", "อต."}                    # หน่วยงานที่มีค่าอุณหภูมิ (สุ่มตรวจ ธ.ค. 2569: หน่วยงานอื่นไม่มี)
TZ = pd.Timedelta(hours=7)
WORKERS = 4                                             # ไม่ยิงถี่เกินไปกับบริการของรัฐ
MISSING = 999999                         # ค่าที่ ThaiWater ใช้แทน "ไม่มีข้อมูล"
MAX_FAIL = 0.05                                         # คำขอล้มเกินสัดส่วนนี้ = ไม่บันทึกเดือนนั้น (รอบหน้าทำใหม่)
S = requests.Session()
S.headers["User-Agent"] = "burana"


def months(now=None):
    """START ถึงเดือนล่าสุดที่ครบ"""
    now = now or pd.Timestamp.now(tz="UTC").tz_localize(None)
    return [str(p) for p in pd.period_range(START, now.to_period("M") - 1, freq="M")]


def name(month):
    return f"observation__thaiwater_{month}.parquet"


def qc_name(month):
    return f"observation_qc__thaiwater_{month}.parquet"


def todo(man):
    """เดือนที่ยังไม่มีไฟล์ใน manifest เรียงจากล่าสุด"""
    have = {f["name"] for f in man.get("files", []) if f["release"] == RELEASE}
    skip = set(man.get("twhist_unavailable", []))
    return [m for m in months()[::-1] if name(m) not in have and m not in skip]


def stations():
    """เครื่องวัดที่ยังรายงานอยู่ทั้งประเทศ → DataFrame(id, name, area, agency, province, lat, lon)"""
    return pd.DataFrame(weather_now.fetch_thaiwater_rain24()).drop(columns=["time", "rain_24h"]).drop_duplicates("id")


def _get(service, params, tries=3):
    for i in range(tries):
        try:
            r = S.get(f"{BASE}/{service}", params=params, timeout=120)
            r.raise_for_status()
            j = r.json()
            if j.get("result") != "OK":
                return []                               # ไม่มีข้อมูลของสถานีนี้
            d = j["data"]
            return d.get("graph_data", []) if isinstance(d, dict) else d
        except (requests.RequestException, ValueError):
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def _rain(sid, month):
    p = pd.Period(month)
    rows = _get("rain_monthly_graph", {"station_id": sid, "station_type": "tele_station", "month": p.month, "year": p.year})
    return [(sid, pd.Timestamp(x["rainfall_datetime"]) + pd.Timedelta(days=1, hours=7) - TZ, "precip", 24, x["rainfall_value"])
            for x in rows if x.get("rainfall_value") is not None and x["rainfall_value"] < MISSING]


def _met(sid, service, month):
    p = pd.Period(month)
    end = (p + 1).start_time                            # ถึง 00:00 ของวันแรกเดือนถัดไป (ตัดออกด้านล่าง)
    rows = _get(f"{service}_graph", {"station_id": sid, "start_date": f"{p.start_time:%Y-%m-%d}", "end_date": f"{end:%Y-%m-%d}"})
    out = []
    for x in rows:
        t = pd.Timestamp(x["datetime"])
        if x.get("value") is not None and x["value"] < MISSING and t < end:
            out.append((sid, t - TZ, MET[service], 0, x["value"]))
    return out


def month(month, st):
    """ทุกเครื่องในเดือนหนึ่ง → observation แบบยาว (ว่าง = ต้นทางไม่มีข้อมูล) · คำขอล้มเกิน MAX_FAIL → RuntimeError"""
    jobs = [(_rain, (i, month)) for i in st.id]
    jobs += [(_met, (i, s, month)) for i in st[st.agency.isin(MET_AGENCIES)].id for s in MET]
    fails = []

    def run(j):
        try:
            return j[0](*j[1])
        except Exception as e:                          # noqa: BLE001 — นับแล้วตัดสินทั้งเดือน
            fails.append(f"{j[1][0]}: {type(e).__name__}")
            return []

    with ThreadPoolExecutor(WORKERS) as ex:
        rows = [r for part in ex.map(run, jobs) for r in part]
    if len(fails) > MAX_FAIL * len(jobs):
        raise RuntimeError(f"คำขอล้ม {len(fails):,}/{len(jobs):,} เช่น {fails[:3]}")
    if fails:
        print(f"  ⚠️ {month}: คำขอล้ม {len(fails)}/{len(jobs):,} (ข้ามเครื่องเหล่านั้น)", flush=True)
    df = pd.DataFrame(rows, columns=["site_id", "time", "var_id", "period_h", "value"])
    df["site_id"] = "tw:" + df.site_id.astype(str)
    df["source_id"] = "thaiwater"
    return df.drop_duplicates(["site_id", "time", "var_id", "period_h"])


def site_rows(st):
    return pd.DataFrame({"site_id": "tw:" + st.id.astype(str), "network": "tw", "native_id": st.id.astype(str),
                         "name": st.name + " (" + st.area.fillna("") + ")", "province": st.province, "agency": st.agency,
                         "lat": st.lat, "lon": st.lon, "source_id": "thaiwater"})


if __name__ == "__main__":                              # ตรวจเร็ว: 3 เครื่องในกรุงเทพฯ (สสน. 1 + อื่น 2) เดือน เม.ย. 2567
    st = stations()
    sub = pd.concat([st[(st.province == "กรุงเทพมหานคร") & (st.agency == "สสน.")].head(1),
                     st[(st.province == "กรุงเทพมหานคร") & (st.agency != "สสน.")].head(2)])
    df = month("2024-04", sub)
    print(df.groupby("var_id").agg(n=("value", "size"), lo=("value", "min"), hi=("value", "max"), t0=("time", "min"), t1=("time", "max")))
    assert {"t2m", "rh2m", "pres", "precip"} <= set(df.var_id), "ควรมีครบ 4 ตัวแปร"
    assert df[df.var_id == "t2m"].value.between(15, 45).all()
    assert df.time.min() >= pd.Timestamp("2024-03-31 17:00") and df.time.max() <= pd.Timestamp("2024-05-01 00:00")
    print("ok")
