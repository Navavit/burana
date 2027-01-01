"""API v1 ของชุดสถานี (stationset) — ไฟล์คงที่ให้แอปอื่นอ่าน แทนการต่อฐานข้อมูล wxdb โดยตรง

python -m wxdb api                    ปีปัจจุบัน (และปีก่อนในเดือน ม.ค.) + พยากรณ์ย้อนหลังเดือนที่ยังขาด/เดือนปัจจุบัน
python -m wxdb api --all              ทุกปีตั้งแต่ YEAR0 (ครั้งแรก)

ไฟล์ข้อมูลและดัชนีอยู่ใน release "api-v1" ของ repository ข้อมูล · อ่านผ่าน gateway ด้วย token (wxdb/remote.py)
  sites_tmd.json                         สถานีกรมอุตุนิยมวิทยาทั้งหมด (wmo, name, province, lat, lon)
  stations_<set>.json                    ดัชนีชุดสถานี: สถานี คอลัมน์ และ URL ของไฟล์รายปี/รายเดือน
  stations_<set>_hourly_<YYYY>.csv.gz    ค่าตรวจวัดรายชั่วโมง (observation_best) เวลา UTC
  stations_<set>_daily_<YYYY>.csv.gz     ค่ารายวัน (observation_best ช่วง 24 ชม.) date = วันที่ของค่า (เวลาไทยโดยประมาณ)
  stations_<set>_prevruns_<YYYY-MM>.csv.gz  Open-Meteo Previous Runs ณ สถานี (T 2 ม. + RH 2 ม. ล่วงหน้า 1–7 วัน) เวลา UTC
ข้อตกลง: คอลัมน์ของ v1 ไม่เปลี่ยนแบบไม่เข้ากัน — ถ้าต้องเปลี่ยนให้สร้าง api-v2
"""
import gzip
import json
import math
import tempfile
import time
from pathlib import Path

import pandas as pd
import weather_core as core

from . import store

TAG = "api-v1"
YEAR0 = 2000
PREV0 = "2024-01"
STATIONSETS = {
    "bkk": {"description": "สถานีตรวจอากาศหลักในกรุงเทพมหานครและรอบเขตไม่เกิน ~10 กม. (synop กรมอุตุนิยมวิทยา + METAR สนามบิน)",
            "sites": {"tmd:48419": None, "tmd:48429": None, "tmd:48453": None, "tmd:48454": None, "tmd:48455": None,
                      "tmd:48456": None, "tmd:48459": None,
                      "metar:VTBD": "สนามบินดอนเมือง (METAR)", "metar:VTBS": "สนามบินสุวรรณภูมิ (METAR)"}},
}
HOURLY = {"t2m": "t2m", "td2m": "td2m", "rh2m": "rh2m", "wind_speed": "ws", "wind_dir": "wd"}
DAILY = {"t2m": "t2m", "td2m": "td2m", "tmax": "tmax", "tmin": "tmin", "precip": "precip"}
PREV_LEADS = range(1, 8)
PREV_VARS = {"temperature_2m": "t2m", "relative_humidity_2m": "rh2m"}
PREV_MODELS = ["ecmwf_ifs025", "ecmwf_aifs025_single", "gfs_global", "icon_global", "gem_global", "jma_gsm",
               "meteofrance_arpege_world", "ukmo_global_deterministic_10km", "cma_grapes_global"]


def _gz(df, path):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        df.to_csv(fh, index=False)
    return path


def _obs(con, sites, year, period_h, vars_):
    ids = "', '".join(sites)
    v = "', '".join(vars_)
    d = con.sql(f"""SELECT site_id, time, var_id, value, source_id FROM observation_best
                    WHERE site_id IN ('{ids}') AND period_h = {period_h} AND var_id IN ('{v}')
                      AND time > TIMESTAMP '{year}-01-01' AND time <= TIMESTAMP '{year + 1}-01-01'""").df()
    if d.empty:
        return None
    w = d.pivot_table(index=["site_id", "time"], columns="var_id", values="value").reindex(columns=list(vars_)).rename(columns=vars_)
    rank = {v: i for i, v in enumerate(vars_)}                       # แหล่งของตัวแปรแรกที่มีค่า ตามลำดับใน vars_
    src = (d.assign(_r=d.var_id.map(rank)).sort_values("_r").drop_duplicates(["site_id", "time"])
           .set_index(["site_id", "time"]).source_id.rename("source"))
    return w.join(src).reset_index().sort_values(["site_id", "time"])


def build_obs(con, name, sites, years, out):
    files = []
    for y in years:
        h = _obs(con, sites, y, 0, HOURLY)
        if h is not None:
            h = h.rename(columns={"time": "time_utc"})
            h["time_utc"] = h.time_utc.dt.strftime("%Y-%m-%d %H:%M")
            h = h.round(2)
            files.append(_gz(h, out / f"stations_{name}_hourly_{y}.csv.gz"))
        d = _obs(con, sites, y, 24, DAILY)
        if d is not None:
            d = d.dropna(subset=["t2m", "tmax", "tmin"], how="all")              # ตัดแถวฝนสะสม 24 ชม. แบบเลื่อน (GHCNh) ที่ไม่ใช่ค่ารายวัน
            d = d.copy()
            d["date"] = (d.time - pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")     # wxdb: เวลาปลายช่วง (00 UTC วันถัดไป)
            files.append(_gz(d[["site_id", "date", *DAILY.values(), "source"]].round(2), out / f"stations_{name}_daily_{y}.csv.gz"))
        print(f"{name} {y}: รายชั่วโมง {0 if h is None else len(h):,} · รายวัน {0 if d is None else len(d):,}")
    return files


def _prev_month(st, month):
    """Previous Runs ทุกสถานีของชุด 1 เดือน → DataFrame(site_id, time_utc, model, lead_day, t2m, rh2m)"""
    t0 = pd.Period(month).start_time
    t1 = min(pd.Period(month).end_time.normalize(), pd.Timestamp.now(tz="UTC").tz_localize(None).normalize() - pd.Timedelta(days=1))
    if t1 < t0:                                         # วันที่ 1 ของเดือน (UTC): เดือนนี้ยังไม่มีวันที่ครบ
        return pd.DataFrame(columns=["site_id", "time_utc", "model", "lead_day", *PREV_VARS.values()])
    hv = [f"{v}_previous_day{d}" for v in PREV_VARS for d in PREV_LEADS]
    for attempt in range(6):
        r = core.SESSION.get(core.PREVIOUS_RUNS_URL, params={
            "latitude": ",".join(f"{x:.4f}" for x in st.lat), "longitude": ",".join(f"{x:.4f}" for x in st.lon),
            "hourly": ",".join(hv), "models": ",".join(PREV_MODELS), "timezone": "GMT",
            "start_date": f"{t0:%Y-%m-%d}", "end_date": f"{t1:%Y-%m-%d}"}, timeout=600)
        if r.status_code == 429 or (r.status_code == 400 and "limit" in r.text.lower()):
            time.sleep(70)
            continue
        r.raise_for_status()
        js = r.json()
        break
    else:
        raise RuntimeError(f"Previous Runs ไม่ตอบ: {month}")
    rows = []
    for sid, j in zip(st.site_id, js if isinstance(js, list) else [js]):
        h = j["hourly"]
        t = pd.to_datetime(h["time"])
        for m in PREV_MODELS:
            for d in PREV_LEADS:
                cols = {k: pd.to_numeric(pd.Series(h.get(f"{v}_previous_day{d}_{m}") or [None] * len(t)), errors="coerce")
                        for v, k in PREV_VARS.items()}
                x = pd.DataFrame({"site_id": sid, "time_utc": t, "model": m, "lead_day": d, **cols}).dropna(subset=["t2m"])
                if len(x):
                    rows.append(x)
    df = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["site_id", "time_utc", "model", "lead_day", *PREV_VARS.values()])
    df["time_utc"] = pd.to_datetime(df.time_utc).dt.strftime("%Y-%m-%d %H:%M")
    return df.round(2)


def cost(n_sites, days):
    """หน่วยโควตา Open-Meteo ≈ จุด × ⌈ตัวแปร × โมเดล / 10⌉ × ⌈วัน / 14⌉"""
    return n_sites * math.ceil(len(PREV_VARS) * len(PREV_LEADS) * len(PREV_MODELS) / 10) * math.ceil(days / 14)


def build_prev(name, st, have, out, budget):
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    months = [str(p) for p in pd.period_range(PREV0, now.to_period("M"), freq="M")]
    done_full = {m for m in months[:-1] if f"stations_{name}_prevruns_{m}.csv.gz" in have}
    # เดือนปัจจุบันและเดือนก่อน (ช่วง 3 วันแรก ต้นทางยังเติมไม่ครบ) ทำใหม่ทุกครั้ง
    redo = {months[-1]} | ({months[-2]} if now.day <= 3 and len(months) > 1 else set())
    todo = [m for m in months[::-1] if m not in done_full or m in redo]
    files, used = [], 0
    for m in todo:
        c = cost(len(st), 31)
        if used + c > budget:
            print(f"⏸️ Previous Runs: ครบโควตารอบนี้ ({used:,} หน่วย) · ค้าง {len(todo) - len(files)} เดือน")
            break
        df = _prev_month(st, m)
        used += c
        files.append(_gz(df, out / f"stations_{name}_prevruns_{m}.csv.gz"))
        print(f"{name} prevruns {m}: {len(df):,} แถว")
    return files


def index(name, cfg, st, assets):
    url = lambda n: f"{store.BASE_URL}/{TAG}/{n}"  # noqa: E731
    pick = lambda kind: {n.rsplit("_", 1)[1].split(".")[0]: url(n) for n in sorted(assets) if n.startswith(f"stations_{name}_{kind}_")}  # noqa: E731
    return {
        "api": "burana-stations", "version": 1, "stationset": name, "description": cfg["description"],
        "generated": pd.Timestamp.now(tz="Asia/Bangkok").isoformat(timespec="minutes"),
        "sites": st[["site_id", "name", "lat", "lon"]].round(5).to_dict("records"),
        "hourly": {"columns": ["site_id", "time_utc", *HOURLY.values(), "source"], "units": "°C, %, m/s, องศา",
                   "note": "observation_best: หน่วยงานไทยต้นทาง > NOAA GHCNh > NOAA GSOD > อื่น ๆ · source = แหล่งของ t2m (หรือตัวแปรแรกที่มีค่า)", "files": pick("hourly")},
        "daily": {"columns": ["site_id", "date", *DAILY.values(), "source"], "units": "°C, mm",
                  "note": "ค่ารายวัน 24 ชม. (NOAA GSOD ถึง ส.ค. 2568 แล้วต่อด้วยกรมอุตุนิยมวิทยา) · source = แหล่งของ t2m (หรือตัวแปรแรกที่มีค่า)", "files": pick("daily")},
        "prevruns": {"columns": ["site_id", "time_utc", "model", "lead_day", *PREV_VARS.values()],
                     "note": "Open-Meteo Previous Runs (CC BY 4.0): ค่าที่แบบจำลองทายไว้ล่วงหน้า ~lead_day วัน · model = key ของ Open-Meteo",
                     "files": pick("prevruns")},
    }


def run(all_years=False, budget=1500, dry_run=False):
    from . import connect
    now = pd.Timestamp.now(tz="UTC")
    years = range(YEAR0, now.year + 1) if all_years else sorted({now.year} | ({now.year - 1} if now.month == 1 else set()))
    store.ensure_release(TAG, "API v1 (ไฟล์ข้อมูล)", "ไฟล์ของ API v1 สำหรับแอปพลิเคชัน — อ่านผ่าน gateway ด้วย token (https://navavit.github.io/burana/api.html)")
    have = {a["name"] for a in store.list_assets(TAG)}
    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        site = connect(tables=["site"]).sql("SELECT site_id, name, network, native_id, province, lat, lon FROM site").df()
        tmd = site[(site.network == "tmd") & site.lat.notna()].drop_duplicates("native_id")
        (out / "sites_tmd.json").write_text(json.dumps({
            "api": "burana-sites", "version": 1, "network": "tmd", "generated": now.isoformat(timespec="minutes"),
            "columns": ["wmo", "name", "province", "lat", "lon"],
            "rows": tmd[["native_id", "name", "province", "lat", "lon"]].astype(object).where(tmd[["native_id", "name", "province", "lat", "lon"]].notna(), None).values.tolist()},
            ensure_ascii=False), encoding="utf-8")
        files = [out / "sites_tmd.json"]
        con = connect(tables=["observation"])
        for name, cfg in STATIONSETS.items():
            ids = list(cfg["sites"])
            st = pd.DataFrame({"site_id": ids}).merge(site[["site_id", "name", "lat", "lon"]], on="site_id", how="left")
            st["name"] = [cfg["sites"][s] or n for s, n in zip(st.site_id, st.name)]
            miss = st.lat.isna()
            if miss.any():                                  # METAR ไม่มีในตาราง site: ใช้พิกัดจากค่าตรวจวัด/ทะเบียนสนามบิน
                ap = {"metar:VTBD": (13.9125, 100.6067), "metar:VTBS": (13.6811, 100.7475),
                      "tmd:48419": (14.1, 100.61667)}   # หลุดจาก site เมื่อ 30 ธ.ค. 2569 (ETL โหลดตารางเดิมไม่ได้) และไม่ได้รายงานแล้วตั้งแต่ 15 ธ.ค.
                st.loc[miss, ["lat", "lon"]] = [ap[s] for s in st.site_id[miss]]
            files += build_obs(con, name, ids, years, out)
            files += build_prev(name, st, have, out, budget)
            assets = have | {Path(f).name for f in files}
            p = out / f"stations_{name}.json"
            p.write_text(json.dumps(index(name, cfg, st, assets), ensure_ascii=False, indent=1), encoding="utf-8")
            files.append(p)
        if dry_run:
            print("dry-run:", *[f"{Path(f).name} {Path(f).stat().st_size / 1e3:,.0f} KB" for f in files], sep="\n  ")
        else:
            store.upload(TAG, files)
            print(f"อัปโหลด {len(files)} ไฟล์ → release {TAG}")

