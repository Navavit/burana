"""API v2 — กรองตามสถานี จังหวัด เจ้าของข้อมูล และช่วงเวลาได้ (gateway/worker.js เส้นทาง /v2/...)

python -m wxdb api2                   ปีปัจจุบัน (และปีก่อนในเดือน ม.ค.) + Previous Runs เดือนที่ขาด/เดือนปัจจุบัน
python -m wxdb api2 --all             ทุกปีตั้งแต่ YEAR0 (ครั้งแรก)

ไฟล์อยู่ใน release ของ repository ข้อมูล (private) — ผู้ใช้ไม่ต้องรู้ชื่อไฟล์ gateway เลือกให้จากพารามิเตอร์
  api-v2           sites.json                      ทะเบียนจุดตรวจวัด (จังหวัดคำนวณจากพิกัด) — /v2/sites
                   points_<name>.json              พยากรณ์ ณ ชุดจุด (เขียนโดย weather_heat.py) — /v2/points/<name>
                   cache_prevruns_<YYYY-MM>.csv.gz แคช Previous Runs รายเดือน (ไม่ดึงซ้ำจาก Open-Meteo)
  api-v2-<YYYY>    <dataset>_<part>_<YYYY>.csv     ข้อมูลของปี เรียงตาม (site_id, เวลา)
                   <dataset>_<part>_<YYYY>.idx.json ไบต์เริ่มของแต่ละเดือนต่อจุด → gateway อ่านเฉพาะช่วงไบต์ที่ขอ
  dataset: obs-hourly · obs-daily · prevruns (part = all: ไฟล์เดียวต่อปี — ~6 ไฟล์/ปี ไม่ชนเพดาน GitHub API 5,000 ครั้ง/ชม.)
ข้อตกลง: คอลัมน์ไม่เปลี่ยนแบบไม่เข้ากัน — ถ้าต้องเปลี่ยนให้สร้าง v3
"""
import gzip
import json
import math
import time
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import weather_core as core

from . import store

TAG = "api-v2"
YEAR0 = 2000
HOURLY = {"t2m": "t2m", "td2m": "td2m", "rh2m": "rh2m", "wind_speed": "ws", "wind_dir": "wd"}   # ค่า ณ เวลา (period_h = 0)
PREV0 = "2024-01"                                                                            # คลัง Previous Runs เริ่ม
BKK = ["tmd:48419", "tmd:48429", "tmd:48453", "tmd:48454", "tmd:48455", "tmd:48456", "tmd:48459",
       "metar:VTBD", "metar:VTBS"]                                                           # จุดที่เก็บ Previous Runs (กทม. และรอบเขต)
DAILY = {"t2m": "t2m", "td2m": "td2m", "tmax": "tmax", "tmin": "tmin", "precip": "precip"}    # ค่ารายวัน (period_h = 24)
PREV_LEADS = range(1, 8)
PREV_VARS = {"temperature_2m": "t2m", "relative_humidity_2m": "rh2m"}
PREV_MODELS = ["ecmwf_ifs025", "ecmwf_aifs025_single", "gfs_global", "icon_global", "gem_global", "jma_gsm",
               "meteofrance_arpege_world", "ukmo_global_deterministic_10km", "cma_grapes_global"]
COLUMNS = {"obs-hourly": ["site_id", "time_utc", *HOURLY.values(), "precip", "source"],
           "obs-daily": ["site_id", "date", *DAILY.values(), "source"],
           "prevruns": ["site_id", "time_utc", "model", "lead_day", *PREV_VARS.values()]}
SITE_COLS = ["site_id", "network", "native_id", "name", "province", "province_th", "agency", "source", "lat", "lon",
             "first_seen", "last_seen"]


def year_tag(y):
    return f"{TAG}-{y}"


# ------------------------------------------------------------------ ทะเบียนจุด
def provinces(lat, lon):
    """พิกัด → รหัสจังหวัด (TH-xx) จากขอบเขตใน web/th_provinces.geojson · นอกขอบเขต ≤ ~11 กม. ใช้จังหวัดที่ใกล้สุด · ไกลกว่านั้น = XX"""
    from shapely import STRtree, points
    from shapely.geometry import shape
    g = json.loads((core.ROOT / "web" / "th_provinces.geojson").read_text(encoding="utf-8"))["features"]
    polys, codes = [shape(f["geometry"]) for f in g], np.array([f["properties"]["pcode"] for f in g])
    tree = STRtree(polys)
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    out = np.full(len(lat), "XX", dtype=object)
    ok = np.isfinite(lat) & np.isfinite(lon)
    pts = points(lon[ok], lat[ok])
    idx, dist = tree.query_nearest(pts, return_distance=True, all_matches=False)
    hit = dist <= 0.1
    sel = np.flatnonzero(ok)[idx[0][hit]]
    out[sel] = codes[idx[1][hit]]
    return out


def sites_table(site):
    pv = pd.read_csv(core.ROOT / "resources" / "th_provinces.csv")
    s = site.copy()
    s["province"] = provinces(s.lat, s.lon)
    s["province_th"] = s.province.map(dict(zip(pv.pcode, pv.province_th)))
    s["source"] = s.source_id
    for c in ("first_seen", "last_seen"):
        s[c] = pd.to_datetime(s[c]).dt.strftime("%Y-%m-%d")
    s[["lat", "lon"]] = s[["lat", "lon"]].round(5)
    return s.reindex(columns=SITE_COLS).sort_values("site_id").reset_index(drop=True)


def sites_json(s, now):
    rows = s.astype(object).where(s.notna(), None).values.tolist()
    return {"api": "burana-sites", "version": 2, "generated": now.isoformat(timespec="minutes"),
            "columns": SITE_COLS, "rows": rows,
            "note": "province = จังหวัดจากพิกัด (XX = นอกประเทศ) · source = source_id ของ BURANA · agency = หน่วยงานเจ้าของข้อมูล · first_seen/last_seen = วันแรก/วันล่าสุดที่มีค่าตรวจวัด (UTC)"}



def _gz(df, path):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        df.to_csv(fh, index=False)
    return path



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


# ------------------------------------------------------------------ ไฟล์รายปี + ดัชนีรายเดือน
def write_part(df, tcol, path):
    """df เรียง (site_id, tcol) แล้ว → CSV + ดัชนี {sites: {site: [ไบต์เริ่มเดือน 1..12, ไบต์จบ]}} (ไบต์นับรวมบรรทัดหัว)"""
    head = (",".join(df.columns) + "\n").encode()
    body = df.to_csv(index=False, header=False, lineterminator="\n").encode()
    lens = np.fromiter((len(x) + 1 for x in body.split(b"\n")[:-1]), dtype=np.int64, count=len(df))
    start = len(head) + np.concatenate([[0], np.cumsum(lens)[:-1]])
    end = start + lens
    month = pd.to_datetime(df[tcol].str[:10]).dt.month.to_numpy()
    sites = {}
    for sid, ix in df.groupby("site_id", sort=False).indices.items():
        m, st = month[ix], start[ix]
        offs = [int(st[np.searchsorted(m, k)]) if np.searchsorted(m, k) < len(m) else int(end[ix[-1]]) for k in range(1, 13)]
        sites[sid] = offs + [int(end[ix[-1]])]
    Path(path).write_bytes(head + body)
    idx = Path(str(path).replace(".csv", ".idx.json"))
    idx.write_text(json.dumps({"header": len(head), "columns": list(df.columns), "time": tcol, "sites": sites},
                              separators=(",", ":")), encoding="utf-8")
    return [Path(path), idx]


def _pivot(con, year, prov):
    """observation_best ของปี → (รายชั่วโมง, รายวัน) แบบกว้าง + province"""
    from . import BEST
    con.register("prov", prov)
    y0, y1 = f"{year}-01-01", f"{year + 1}-01-01"
    con.sql(f"""CREATE OR REPLACE TEMP TABLE oy AS {BEST.format(src=f"(SELECT * FROM observation WHERE time >= TIMESTAMP '{y0}' AND time <= TIMESTAMP '{y1}')")}""")
    rank = " ".join(f"WHEN '{v}' THEN {i}" for i, v in enumerate([*HOURLY, "precip"]))
    hv = ", ".join(f"max(value) FILTER (WHERE var_id = '{v}' AND period_h = 0) AS {c}" for v, c in HOURLY.items())
    h = con.sql(f"""
        SELECT o.site_id, strftime(o.time, '%Y-%m-%d %H:%M') AS time_utc, {hv},
               max(value) FILTER (WHERE var_id = 'precip' AND period_h = 1) AS precip,
               arg_min(source_id, CASE var_id {rank} END) AS source, coalesce(p.province, 'XX') AS province
        FROM oy o LEFT JOIN prov p USING (site_id)
        WHERE o.time < TIMESTAMP '{y1}'
          AND ((o.period_h = 0 AND var_id IN ({", ".join(f"'{v}'" for v in HOURLY)})) OR (o.period_h = 1 AND var_id = 'precip'))
        GROUP BY ALL ORDER BY province, o.site_id, time_utc""").df()
    rank = " ".join(f"WHEN '{v}' THEN {i}" for i, v in enumerate(DAILY))
    dv = ", ".join(f"max(value) FILTER (WHERE var_id = '{v}') AS {c}" for v, c in DAILY.items())
    d = con.sql(f"""
        SELECT o.site_id, strftime(o.time - INTERVAL 1 DAY, '%Y-%m-%d') AS date, {dv},
               arg_min(source_id, CASE var_id {rank} END) AS source, coalesce(p.province, 'XX') AS province
        FROM oy o LEFT JOIN prov p USING (site_id)
        WHERE o.period_h = 24 AND var_id IN ({", ".join(f"'{v}'" for v in DAILY)})
          AND o.time > TIMESTAMP '{y0}' AND o.time <= TIMESTAMP '{y1}'
        GROUP BY ALL ORDER BY province, o.site_id, date""").df()
    d = d.dropna(subset=["t2m", "tmax", "tmin"], how="all")      # ตัดฝนสะสม 24 ชม. แบบเลื่อน (GHCNh) ที่ไม่ใช่ค่ารายวัน (เหมือน v1)
    return h, d


def build_obs(con, prov, year, out):
    files = []
    h, d = _pivot(con, year, prov)
    for ds, df, tcol in (("obs-hourly", h, "time_utc"), ("obs-daily", d, "date")):
        g = df.drop(columns="province").round(2)[COLUMNS[ds]]       # ไฟล์เดียวต่อปี: gateway อ่านเฉพาะช่วงไบต์ของจุดที่ขอ
        files += write_part(g.reset_index(drop=True), tcol, out / f"{ds}_all_{year}.csv")
        print(f"{ds} {year}: {len(df):,} แถว · {df.site_id.nunique():,} จุด · {df.province.nunique()} จังหวัด")
    return files


def build_prev(st, years, have, out, budget):
    """Previous Runs ณ สถานีชุด bkk: ดึงเดือนที่ยังไม่มีแคช (และเดือนล่าสุด) → แคชรายเดือน + ไฟล์รายปี"""
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    months = [str(p) for p in pd.period_range(PREV0, now.to_period("M"), freq="M")]
    redo = {months[-1]} | ({months[-2]} if now.day <= 3 and len(months) > 1 else set())
    todo = [m for m in months[::-1] if f"cache_prevruns_{m}.csv.gz" not in have or m in redo]
    cache, used = [], 0
    with tempfile.TemporaryDirectory() as d:
        for m in todo:
            if used + cost(len(st), 31) > budget:
                print(f"⏸️ Previous Runs: ครบโควตารอบนี้ ({used:,} หน่วย) · ค้าง {len(todo) - len(cache)} เดือน")
                break
            used += cost(len(st), 31)
            cache.append(_gz(_prev_month(st, m), out / f"cache_prevruns_{m}.csv.gz"))
        files = list(cache)
        for y in years:
            parts = []
            for m in [x for x in months if x.startswith(str(y))]:
                p = out / f"cache_prevruns_{m}.csv.gz"
                if not p.exists() and f"cache_prevruns_{m}.csv.gz" in have:
                    p = store.download(TAG, p.name, Path(d) / p.name)
                if p.exists():
                    parts.append(pd.read_csv(p))
            parts = [x for x in parts if len(x)]
            if parts:
                df = pd.concat(parts, ignore_index=True).sort_values(["site_id", "time_utc", "model", "lead_day"])
                files += write_part(df[COLUMNS["prevruns"]].reset_index(drop=True), "time_utc", out / f"prevruns_all_{y}.csv")
                print(f"prevruns {y}: {len(df):,} แถว")
    return files


def run(all_years=False, budget=1500, dry_run=False, years=None):
    from . import connect
    now = pd.Timestamp.now(tz="Asia/Bangkok")
    if years is None:
        years = range(YEAR0, now.year + 1) if all_years else sorted({now.year} | ({now.year - 1} if now.month == 1 else set()))
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "out"
        out.mkdir()
        site = connect(tables=["site"]).sql("SELECT * FROM site").df()
        con = connect(tables=["observation"], cache_dir=Path(d) / "cache")   # ดาวน์โหลดครั้งเดียวแล้วอ่านในเครื่อง
        span = con.sql("SELECT site_id, min(time) AS t0, max(time) AS t1 FROM observation GROUP BY 1").df()
        site = site.merge(span, on="site_id", how="left")                    # ช่วงที่มีค่าตรวจวัดจริง (แทน first/last_seen ของ ETL)
        site["first_seen"], site["last_seen"] = site.t0.fillna(site.first_seen), site.t1.fillna(site.last_seen)
        s = sites_table(site)
        (out / "sites.json").write_text(json.dumps(sites_json(s, now), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"sites: {len(s):,} จุด · มีจังหวัด {(s.province != 'XX').mean():.0%}")
        main = [out / "sites.json"]
        prov = s[["site_id", "province"]]
        if not dry_run:
            store.ensure_release(TAG, "API v2", "ไฟล์ของ API v2 — อ่านผ่าน gateway ด้วย token (https://navavit.github.io/burana/api.html)")
        have = {a["name"] for a in store.list_assets(TAG)} if not dry_run else set()
        st = pd.DataFrame({"site_id": BKK}).merge(s[["site_id", "lat", "lon"]], on="site_id", how="left")
        miss = st.lat.isna()
        if miss.any():
            raise SystemExit(f"สถานีชุด bkk ไม่มีพิกัดในตาราง site: {list(st.site_id[miss])}")
        prev = build_prev(st, years, have, out, budget) if not dry_run else []
        main += [f for f in prev if f.name.startswith("cache_")]
        for y in years:                                  # ทีละปี: สร้าง → ส่งขึ้น → ลบในเครื่อง (ไม่กินดิสก์ของ runner)
            fs = [f for f in prev if f.name.endswith((f"_{y}.csv", f"_{y}.idx.json"))] + build_obs(con, prov, y, out)
            if dry_run:
                print(f"dry-run {y}: {len(fs)} ไฟล์ · {sum(f.stat().st_size for f in fs) / 1e6:,.1f} MB")
            elif fs:
                store.ensure_release(year_tag(y), f"API v2 · {y}", f"ข้อมูลรายปี {y} ของ API v2 — อ่านผ่าน gateway /v2/obs, /v2/prevruns")
                store.upload(year_tag(y), fs)
                print(f"อัปโหลด {len(fs)} ไฟล์ → {year_tag(y)}")
            for f in fs:
                f.unlink()
        if dry_run:
            return
        store.upload(TAG, main)
        print(f"อัปโหลด {len(main)} ไฟล์ → {TAG}")
