"""ดัชนีความร้อน และพยากรณ์รายวันต่อแบบจำลอง ณ ชุดจุด (point set) — เปิดให้ระบบอื่นอ่านเป็น API

ส่วนกลาง (ใช้ร่วมกับ weather_national.py และ wxdb/points.py)
  heat_index_c   ดัชนีความร้อน (Heat Index) ตามสมการของ NWS (Rothfusz 1990; Steadman 1979)
  level, LEVELS  ระดับตามเกณฑ์เตือนภัยความร้อนของกรุงเทพมหานคร/กรมอนามัย
  fetch          พยากรณ์รายชั่วโมงหลายจุด × หลายแบบจำลองจาก Open-Meteo

ชุดจุด (POINTSETS): bkk_subdistrict = จุดตัวแทน 180 แขวง กรุงเทพมหานคร (resources/bkk_subdistricts.csv, ขอบเขต BMA GIS)
  ทุก RUN_EVERY_MIN นาที: ทุกแบบจำลองที่ใช้งาน (weather_core.active_models) ล่วงหน้า 7 วัน
  → ค่ารายวันต่อจุดต่อแบบจำลอง: tmax, tmin, rh_min, hi_max_raw (HI สูงสุด ไม่ปรับแก้), rain
  archive/points/<ชุดจุด>/latest.json            ผลรอบล่าสุด → site/data/api/v1/points/<ชุดจุด>.json
  archive/points/<ชุดจุด>/daily/<วันที่>.csv.gz   รอบแรกหลัง 07:00 น. ของแต่ละวัน (เข้าฐานข้อมูล forecast_district)
การปรับแก้ความเอนเอียงและการเตือนภัยเป็นหน้าที่ของแอปที่นำไปใช้ ไม่ทำที่นี่
"""
import gzip
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

import weather_core as core

RES = core.ROOT / "resources"
RUN_EVERY_MIN = 350                          # แบบจำลองโลกออกรอบใหม่ทุก 6–12 ชม. · ประหยัดโควตา Open-Meteo
BATCH = 10                                   # จำนวนจุดต่อคำขอ
POINTSETS = {"bkk_subdistrict": ("bkk_subdistricts.csv", "scode", "จุดตัวแทน 180 แขวง กรุงเทพมหานคร")}
COLUMNS = ["code", "model", "date", "lead_day", "tmax", "tmin", "rh_min", "hi_max_raw", "rain"]
DAYS = 7
LEVELS = [(27.0, "เขียว", "เฝ้าระวัง"), (33.0, "เหลือง", "เตือนภัย"), (42.0, "ส้ม", "อันตราย"), (52.0, "แดง", "อันตรายมาก")]


def heat_index_c(t_c, rh):
    """Heat Index (°C) ตามสมการ NWS — ใช้สมการอย่างง่ายเมื่อ HI < 80 °F และปรับแก้ช่วงความชื้นต่ำ/สูง"""
    t = np.asarray(t_c, dtype=float) * 9 / 5 + 32
    rh = np.asarray(rh, dtype=float)
    hi = 0.5 * (t + 61 + (t - 68) * 1.2 + rh * 0.094)
    full = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh - 6.83783e-3 * t ** 2
            - 5.481717e-2 * rh ** 2 + 1.22874e-3 * t ** 2 * rh + 8.5282e-4 * t * rh ** 2 - 1.99e-6 * t ** 2 * rh ** 2)
    adj1 = ((13 - rh) / 4) * np.sqrt(np.clip((17 - np.abs(t - 95)) / 17, 0, None))
    full = np.where((rh < 13) & (t >= 80) & (t <= 112), full - adj1, full)
    full = np.where((rh > 85) & (t >= 80) & (t <= 87), full + ((rh - 85) / 10) * ((87 - t) / 5), full)
    return (np.where((hi + t) / 2 >= 80, full, hi) - 32) * 5 / 9


def level(v):
    """0 = ต่ำกว่าเฝ้าระวัง, 1 เขียว, 2 เหลือง, 3 ส้ม, 4 แดง"""
    return None if v is None or np.isnan(v) else int(np.digitize(v, [lv[0] for lv in LEVELS]))


def _due(d):
    f = Path(d) / "last_run.txt"
    return not f.exists() or time.time() - float(f.read_text() or 0) > RUN_EVERY_MIN * 60


def fetch(districts, models):
    """พยากรณ์รายชั่วโมง (เวลาท้องถิ่น) ของทุกเขต → DataFrame ยาว: dcode, time, model, t, rh, rain"""
    rows = []
    for i in range(0, len(districts), BATCH):
        part = districts.iloc[i:i + BATCH]
        r = core.SESSION.get(core.FORECAST_URL, params={
            "latitude": ",".join(f"{x:.4f}" for x in part.lat), "longitude": ",".join(f"{x:.4f}" for x in part.lon),
            "hourly": "temperature_2m,relative_humidity_2m,precipitation", "models": ",".join(models),
            "forecast_days": DAYS, "timezone": "Asia/Bangkok"}, timeout=120)
        r.raise_for_status()
        js = r.json()
        js = js if isinstance(js, list) else [js]
        for dcode, j in zip(part.dcode, js):
            h = j["hourly"]
            t = pd.to_datetime(h["time"])
            for key, name in models.items():
                tt = h.get(f"temperature_2m_{key}")
                if tt is None or all(v is None for v in tt):
                    continue
                rows.append(pd.DataFrame({"dcode": dcode, "time": t, "model": name, "t": pd.to_numeric(pd.Series(tt), errors="coerce"),
                                          "rh": pd.to_numeric(pd.Series(h.get(f"relative_humidity_2m_{key}")), errors="coerce"),
                                          "rain": pd.to_numeric(pd.Series(h.get(f"precipitation_{key}")), errors="coerce")}))
    return pd.concat(rows, ignore_index=True)


def daily(df, today):
    """รายชั่วโมง (fetch) → ค่ารายวันต่อจุดต่อแบบจำลอง (เฉพาะวันที่มีค่า ≥ 20 ชม.) · lead_day นับจากวันที่ออก"""
    df = df.assign(hi=heat_index_c(df.t, df.rh), date=df.time.dt.normalize())
    d = df.groupby(["dcode", "model", "date"]).agg(n=("t", "size"), tmax=("t", "max"), tmin=("t", "min"), rh_min=("rh", "min"),
                                                   hi_max_raw=("hi", "max"), rain=("rain", "sum")).reset_index()
    d = d[d.n >= 20].drop(columns="n").rename(columns={"dcode": "code"})
    d["lead_day"] = (d.date - today).dt.days
    return d[d.lead_day.between(0, DAYS - 1)]


def _r(v, nd=1):
    return None if v is None or pd.isna(v) else round(float(v), nd)


def _p(mask):
    mask = pd.Series(mask)
    return None if not len(mask) else int(round(100 * mask.mean()))


def update(archive, site_dir=None, cfg=None):
    """เรียกจาก collector.py ทุกรอบ: ดึงใหม่ถ้าถึงรอบ แล้วคัดลอกผลล่าสุดขึ้นหน้าเว็บ (API)"""
    cfg = cfg or core.CFG
    for name, (fname, key, desc) in POINTSETS.items():
        pdir = Path(archive) / "points" / name
        pdir.mkdir(parents=True, exist_ok=True)
        if _due(pdir):
            pts = pd.read_csv(RES / fname, dtype={key: str})
            act = core.active_models(cfg)
            df = fetch(pts[[key, "lat", "lon"]].rename(columns={key: "dcode"}), {k: m["name"] for k, m in act.items()})
            now = pd.Timestamp.now(tz="Asia/Bangkok")
            d = daily(df, now.tz_localize(None).normalize())
            d["date"] = d.date.dt.strftime("%Y-%m-%d")
            payload = {
                "pointset": name, "description": desc, "generated": now.isoformat(timespec="minutes"),
                "source": "BURANA · Open-Meteo Forecast API (CC BY 4.0)",
                "note": "ค่ารายวันต่อแบบจำลอง ไม่ปรับแก้ · hi_max_raw = ดัชนีความร้อนสูงสุดรายวัน (NWS) · lead_day นับจากวันที่ออก (เวลาไทย)",
                "models": [{"name": m["name"], "key": k, "type": m["type"], "grid_km": m["grid_km"]} for k, m in act.items()
                           if m["name"] in set(d.model)],
                "points": [{"code": c, "lat": la, "lon": lo} for c, la, lo in zip(pts[key], pts.lat, pts.lon)],
                "columns": COLUMNS,
                "rows": d[COLUMNS].round(2).astype(object).where(d[COLUMNS].notna(), None).values.tolist(),
            }
            (pdir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
                                              encoding="utf-8")
            dfile = pdir / "daily" / f"{now:%Y-%m-%d}.csv.gz"
            if now.hour >= 7 and not dfile.exists():
                dfile.parent.mkdir(exist_ok=True)
                with gzip.open(dfile, "wt", encoding="utf-8") as fh:
                    d.assign(issued=now.strftime("%Y-%m-%d %H:%M"))[COLUMNS + ["issued"]].round(2).to_csv(fh, index=False)
            (pdir / "last_run.txt").write_text(str(time.time()))
            print(f"จุด {name}: {len(pts)} จุด · {d.model.nunique()} แบบจำลอง · {now:%Y-%m-%d %H:%M}")
        if site_dir and (pdir / "latest.json").exists():
            api = Path(site_dir) / "data" / "api" / "v1" / "points"
            api.mkdir(parents=True, exist_ok=True)
            (api / f"{name}.json").write_bytes((pdir / "latest.json").read_bytes())
        publish_api(pdir / "latest.json", f"{name}.json")
    if site_dir:
        mirror_api(site_dir)


def publish_api(path, name):
    """ส่งไฟล์ API ขึ้น release api-v1 ของ repository ข้อมูลแบบ private (อ่านผ่าน gateway ด้วย token)
    ทำเฉพาะเมื่อตั้ง WXDB_REPO แล้ว — ก่อนย้ายข้อมูลยังใช้หน้าเว็บ data/api/v1/ ตามเดิม"""
    repo = os.environ.get("WXDB_REPO")
    if not repo or not Path(path).exists():
        return
    import shutil
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        f = Path(shutil.copy(path, Path(d) / name))
        r = subprocess.run(["gh", "release", "upload", "api-v1", str(f), "-R", repo, "--clobber"], capture_output=True, text=True)
    print(f"API {name}: {'ส่งขึ้น release แล้ว' if r.returncode == 0 else '⚠️ ' + r.stderr.strip()[:200]}")


API_RELEASE = "https://github.com/Navavit/burana/releases/download/api-v1"
API_INDEXES = ("sites_tmd.json", "stations_bkk.json")         # สร้างโดย python -m wxdb api (database.yml)


def mirror_api(site_dir):
    """คัดลอกดัชนี API สถานี (ไฟล์ข้อมูลอยู่ใน release api-v1) ขึ้นหน้าเว็บ data/api/v1/ — ไม่ต้องใช้ duckdb"""
    api = Path(site_dir) / "data" / "api" / "v1"
    api.mkdir(parents=True, exist_ok=True)
    for n in API_INDEXES:
        try:
            r = core.SESSION.get(f"{API_RELEASE}/{n}", timeout=60)
            r.raise_for_status()
            (api / n).write_bytes(r.content)
        except Exception as e:                              # noqa: BLE001 — ยังไม่มีไฟล์: ข้าม
            print(f"⚠️ API {n}: {e}")


if __name__ == "__main__":
    import sys
    update(sys.argv[1] if len(sys.argv) > 1 else core.ROOT / "archive", sys.argv[2] if len(sys.argv) > 2 else None)
