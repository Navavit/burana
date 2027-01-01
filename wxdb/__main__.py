"""คำสั่งของฐานข้อมูล

  python -m wxdb catalog                       เผยแพร่ตารางมิติคงที่ (source, model, variable, grid_cell)
  python -m wxdb etl --archive archive [--day YYYY-MM-DD | --from D1 --to D2]
                                               แปลงคลังรายชั่วโมงของวัน (ค่าเริ่มต้น: 2 วันก่อน) เข้าฐานข้อมูล
  python -m wxdb grid [--days 3]               ดึงพยากรณ์กริดรอบที่ยังขาดในช่วง N วันล่าสุด
  python -m wxdb points                        พยากรณ์ ณ สถานีอุตุนิยมวิทยาทุกแห่งจากทุกแบบจำลองใน Open-Meteo
  python -m wxdb history [--years 2000-2025]    ค่าตรวจวัดรายชั่วโมงย้อนหลังจาก NOAA GHCNh (ค่าเริ่มต้น: ปีปัจจุบัน)
  python -m wxdb history --source gsod --years 2000-2025   ค่ารายวันจาก NOAA GSOD (รวมกับสถานีของกรมอุตุนิยมวิทยา)
  python -m wxdb prevruns [--budget 4000]       พยากรณ์ย้อนหลัง (Open-Meteo Previous Runs) ณ สถานีกรมอุตุฯ ทำต่อจากที่ค้าง
  python -m wxdb mlwp [--minutes 40]            โมเดล AI ที่ NOAA/CIRA รัน (Pangu-Weather, GraphCast, FourCastNet v2, Aurora) ทำต่อจากที่ค้าง
  python -m wxdb api [--all] [--budget 1500]    API v1 ของชุดสถานี (ค่าตรวจวัดรายชั่วโมง/รายวัน + Previous Runs) → release api-v1
  python -m wxdb inventory                       สรุปค่าตรวจวัดรายแหล่ง × ตัวแปร → db-catalog/inventory.json (หน้าแหล่งข้อมูล)
  python -m wxdb twqc [--minutes 40]             QC ค่าตรวจวัด ThaiWater ย้อนหลัง (ฝน อุณหภูมิ ความชื้น ความกดอากาศ)
  python -m wxdb qc [--days 10]                 ควบคุมคุณภาพฝนรายวันของโทรมาตร (เทียบสถานีข้างเคียง)
  python -m wxdb reanalysis [--source gee --years 2000-2026]
                                               ERA5-Land และ CHIRPS รายวัน ณ เซลล์ th025 (ค่าเริ่มต้น: ปรับปรุง 3 เดือนล่าสุด)
  python -m wxdb pack [--month YYYY-MM]        รวมไฟล์รายวันของเดือน (ค่าเริ่มต้น: เดือนก่อน) เป็นไฟล์รายเดือน
  python -m wxdb prune --archive archive [--keep-days 35]
                                               ลบไฟล์ runs/ ที่เก่ากว่า N วันและอยู่ในฐานข้อมูลแล้ว ออกจากคลังรายชั่วโมง
  python -m wxdb status                        สรุปขนาดและช่วงเวลาของแต่ละตาราง
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import requests
import pyarrow.parquet as pq

from . import catalog, etl, grid, gsod, history, metar, mlwp, points, prevruns, qc, reanalysis, schema, sensor, store, twhist


def _load_dim(name, workdir, tries=6, wait=20):
    """ตารางมิติเดิม หรือ None ถ้ายังไม่เคยมี — อ่านพลาดด้วยเหตุอื่นให้หยุด ห้ามคืน None (ผู้เรียกจะสร้างตารางใหม่ทับของเดิม)"""
    fname = f"{name}.parquet"
    for i in range(tries):
        try:
            return pd.read_parquet(store.download(store.CATALOG_TAG, fname, Path(workdir) / f"old_{name}.parquet"))
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else None
            known = any(f["release"] == store.CATALOG_TAG and f["name"] == fname for f in store.load_manifest().get("files", []))
            if code == 404 and not known:
                return None                             # รอบแรก: ยังไม่มีตาราง
            if i == tries - 1:
                raise                                   # ไฟล์ควรมี (อยู่ใน manifest) แต่อ่านไม่ได้: หยุด
            time.sleep(wait)                            # เพิ่งถูกแทนที่ (รายการไฟล์ของ GitHub ยังไม่อัปเดต) หรือ 502/429 ชั่วคราว


def _merge_runs(old, new):
    if new is None or not len(new):
        return old
    df = pd.concat([x for x in (old, new) if x is not None and len(x)], ignore_index=True)
    df["init_time"] = pd.to_datetime(df.init_time)
    df["first_fetched"] = pd.to_datetime(df.first_fetched)
    df = df.sort_values("first_fetched").drop_duplicates(["model_id", "init_time", "source_id"], keep="first")
    return df


def cmd_catalog(a):
    with tempfile.TemporaryDirectory() as d:
        man = store.publish_dims({"source": catalog.sources(), "model": catalog.models(), "variable": catalog.variables(),
                                  "grid_cell": catalog.grid_cells()}, d)
    print("db-catalog:", ", ".join(f"{f['name']} ({f['rows']})" for f in man["files"] if f["release"] == store.CATALOG_TAG))


def cmd_etl(a):
    if a.day:
        days = [pd.Timestamp(a.day)]
    elif a.start:
        days = list(pd.date_range(a.start, a.end or a.start))
    else:
        last = pd.Timestamp.now(tz="Asia/Bangkok").tz_localize(None).normalize() - pd.Timedelta(days=2)
        done = set(store.load_manifest().get("etl_days", []))
        days = [d for d in pd.date_range(last - pd.Timedelta(days=6), last) if f"{d:%Y-%m-%d}" not in done]
    with tempfile.TemporaryDirectory() as d:
        sites = _load_dim("site", d)
        runs = _load_dim("run", d)
        site_parts = etl.static_sites(a.archive)
        man = store.load_manifest()
        for day in days:
            try:
                facts, sp, rn = etl.run_day(a.archive, day)
            except Exception as e:                      # noqa: BLE001 — วันที่ไฟล์เสีย: ข้ามและไม่บันทึกใน etl_days
                print(f"{day:%Y-%m-%d}: ผิดพลาด {type(e).__name__}: {e}")
                continue
            parts = []
            for table, df in facts.items():
                for month, path in store.write_fact(df, table, Path(d) / f"{day:%Y%m%d}", suffix=f"etl{day:%Y%m%d}"):
                    parts.append((table, month, path))
            man["etl_days"] = sorted(set(man.get("etl_days", [])) | {f"{day:%Y-%m-%d}"})
            man = store.publish_facts(parts, man) if parts else (store.save_manifest(man) or man)
            site_parts += sp
            runs = _merge_runs(runs, rn)
            print(f"{day:%Y-%m-%d}: " + " · ".join(f"{t} {len(v):,}" for t, v in facts.items()))
        sites = etl.merge_sites(sites, site_parts)
        dims = {"site": sites}
        if runs is not None and len(runs):
            dims["run"] = runs
        store.publish_dims(dims, d, man)
        print(f"site {len(sites):,} จุด · run {0 if runs is None else len(runs):,} รอบ")


def cmd_grid(a):
    with tempfile.TemporaryDirectory() as d:
        runs = _load_dim("run", d)
        have = set()
        if runs is not None and len(runs):
            g = runs[runs.source_id.isin(["ecmwf_opendata", "noaa_nomads"])]
            have = set(zip(g.model_id, pd.to_datetime(g.init_time)))
        todo = grid.due_cycles(have, days=a.days)
        if a.models:
            todo = [t for t in todo if t[0] in a.models]
        todo = todo[:a.max_cycles]                      # จำกัดต่อรอบ ไม่ให้เกินเวลาของ GitHub Actions (รอบที่เหลือดึงในรอบถัดไป)
        if not todo:
            print("พยากรณ์กริดครบทุกรอบแล้ว")
            return
        man, new_runs, failed = store.load_manifest(), [], []
        for model, init in todo:
            try:
                df = grid.fetch_cycle(model, init)
            except Exception as e:                      # noqa: BLE001 — รอบที่ยังไม่เผยแพร่/ขัดข้อง: ลองใหม่รอบหน้า
                failed.append(f"{model} {init:%Y-%m-%d %H}z: {str(e)[:120]}")
                continue
            if df is None or not len(df):
                failed.append(f"{model} {init:%Y-%m-%d %H}z: ไม่มีข้อมูล")
                continue
            parts = [("forecast_grid", m, p) for m, p in
                     store.write_fact(df, "forecast_grid", Path(d) / "grid", suffix=f"{init:%H}z_{model}")]
            man = store.publish_facts(parts, man)
            new_runs.append({"model_id": model, "init_time": init, "first_fetched": pd.Timestamp.now("UTC").tz_localize(None).floor("s"),
                             "source_id": catalog.GRIB_MODELS[model]})
            print(f"{model} {init:%Y-%m-%d %H}z: {len(df):,} แถว")
        if new_runs:
            store.publish_dims({"run": _merge_runs(runs, pd.DataFrame(new_runs))}, d, man)
        for f in failed:
            print("ข้าม:", f)


def cmd_points(a):
    """พยากรณ์ ณ สถานีอุตุนิยมวิทยาทุกแห่ง (ทุกแบบจำลองใน Open-Meteo)"""
    with tempfile.TemporaryDirectory() as d:
        sites = _load_dim("site", d)
        st = sites[(sites.network == "tmd") & sites.lat.notna()]
        st = st[pd.to_datetime(st.last_seen) >= pd.Timestamp.now(tz="UTC").tz_localize(None) - pd.Timedelta(days=14)]
        fp = points.fetch(st[["site_id", "lat", "lon"]])
        tag = pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H")
        parts = [("forecast_point", m, p) for m, p in store.write_fact(fp, "forecast_point", Path(d) / "pts", suffix=f"stations{tag}")]
        store.publish_facts(parts)
        print(f"พยากรณ์ ณ สถานี: {st.site_id.nunique()} สถานี · {fp.model_id.nunique()} แบบจำลอง · {len(fp):,} แถว")


def cmd_history(a):
    """ค่าตรวจวัดรายชั่วโมงย้อนหลังจาก NOAA GHCNh → release db-history (แทนที่ไฟล์ของปีเดิม)"""
    now = pd.Timestamp.now(tz="UTC")
    if a.years:
        y0, _, y1 = a.years.partition("-")
        years = list(range(int(y0), int(y1 or y0) + 1))
    else:                                               # ค่าเริ่มต้น (รายเดือน): ปีปัจจุบัน และปีก่อนหน้าในเดือนมกราคม
        years = [now.year - 1, now.year] if now.month == 1 else [now.year]
    if a.source == "gsod":
        years = [y for y in years if y <= gsod.LAST_YEAR]
    st = history.stations() if a.source == "ghcnh" else metar.stations() if a.source == "metar" else None
    store.ensure_release(history.RELEASE, "ฐานข้อมูล: ค่าตรวจวัดย้อนหลัง",
                         "ค่าตรวจวัดรายชั่วโมงของสถานีในประเทศไทยจาก NOAA GHCNh และรายวันจาก NOAA GSOD (2543–ปัจจุบัน) และชุดข้อมูลย้อนหลังอื่น "
                         "ไฟล์ของปีปัจจุบันถูกแทนที่ทุกเดือน — โครงสร้างและวิธีใช้: docs/DATABASE.md")
    man = store.load_manifest()
    with tempfile.TemporaryDirectory() as d:
        new_sites = [history.site_rows(st) if a.source == "ghcnh" else metar.site_rows(st)] if st is not None else []
        for y in years:
            if a.source == "gsod":
                df, ss = gsod.year(y)
                new_sites.append(ss)
            elif a.source == "metar":
                df = metar.year(st, y)
            else:
                df = history.year(st, y)
            if not len(df):
                print(f"{y}: ไม่มีข้อมูล")
                continue
            path = store.write_parquet(schema.conform(df, "observation"), Path(d) / f"observation__{a.source}_{y}.parquet",
                                       sort=schema.TABLES["observation"]["pk"])
            store.upload(history.RELEASE, [path])
            store.register(man, history.RELEASE, [(path, "observation")])
            store.save_manifest(man)
            print(f"{y}: {len(df):,} แถว · {df.site_id.nunique()} สถานี · {path.stat().st_size / 1e6:.1f} MB")
        sites = _load_dim("site", d)
        new = pd.concat(new_sites, ignore_index=True).drop_duplicates("site_id", keep="last")
        store.publish_dims({"site": etl.merge_sites(sites, [new.assign(seen=pd.NaT)])}, d, man)


def _year_file(tag, name, d):
    try:
        return pd.read_parquet(store.download(tag, name, Path(d) / f"old_{name}"))
    except Exception:                                   # noqa: BLE001 — ยังไม่มีไฟล์ของปีนั้น
        return None


def cmd_reanalysis(a):
    """ERA5-Land และ CHIRPS รายวัน ณ เซลล์ th025 → release db-history (reanalysis__<dataset>_<ปี>.parquet)
    --source gee: ดึงทั้งปีผ่าน Google Earth Engine (ย้อนหลัง, ต้องมี GEE_PROJECT)
    ค่าเริ่มต้น (รายเดือน): 3 เดือนล่าสุดผ่าน Open-Meteo (ERA5-Land) และไฟล์ของ CHC (CHIRPS) แล้วรวมเข้ากับไฟล์ของปีนั้น"""
    cells = reanalysis.cells()
    store.ensure_release(reanalysis.RELEASE, "ฐานข้อมูล: ค่าตรวจวัดย้อนหลัง", "ข้อมูลย้อนหลัง — docs/DATABASE.md")
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    man = store.load_manifest()
    with tempfile.TemporaryDirectory() as d:
        jobs = {}                                       # (dataset, year) → [DataFrame ใหม่]
        if a.source == "gee":
            y0, _, y1 = (a.years or str(now.year)).partition("-")
            for y in range(int(y0), int(y1 or y0) + 1):
                for ds in a.datasets:
                    for m in range(1, 13):
                        if pd.Timestamp(y, m, 1) > now:
                            break
                        df = reanalysis.gee_month(ds, y, m, cells)
                        if len(df):
                            jobs.setdefault((ds, y), []).append(df)
                    print(f"{ds} {y}: ดึงแล้ว", flush=True)
                _write_reanalysis(jobs, man, d, replace=True)
                jobs = {}
        else:
            months = [(now - pd.DateOffset(months=k)).to_period("M") for k in (3, 2, 1, 0)]
            for pm in months:
                for ds, fn in (("era5_land", lambda y, m: reanalysis.openmeteo_month(y, m, cells)),
                               ("chirps", lambda y, m: reanalysis.chc_month(y, m, cells))):
                    try:
                        df = fn(pm.year, pm.month)
                    except Exception as e:              # noqa: BLE001 — เดือนที่ยังไม่เผยแพร่: ข้าม
                        print(f"{ds} {pm}: ข้าม ({str(e)[:100]})")
                        continue
                    if len(df):
                        jobs.setdefault((ds, pm.year), []).append(df)
            _write_reanalysis(jobs, man, d, replace=False)


def _write_reanalysis(jobs, man, d, replace):
    for (ds, y), parts in jobs.items():
        name = f"reanalysis__{ds}_{y}.parquet"
        new = pd.concat(parts, ignore_index=True)
        old = None if replace else _year_file(reanalysis.RELEASE, name, d)
        if old is not None and len(old):
            # ลำดับความสำคัญ: ค่าจาก GEE (ชุดย้อนหลัง) > ค่าใหม่ > ค่าเดิมจากช่องทางรายเดือน
            both = pd.concat([old.assign(_old=1), new.assign(_old=0)], ignore_index=True)
            both["date"] = pd.to_datetime(both["date"])
            both["_rank"] = (both.channel != "gee") * 2 + both._old
            new = both.sort_values("_rank").drop_duplicates(["cell_id", "date"], keep="first").drop(columns=["_old", "_rank"])
        path = store.write_parquet(schema.conform(new, "reanalysis_daily"), Path(d) / name, sort=schema.TABLES["reanalysis_daily"]["pk"])
        store.upload(reanalysis.RELEASE, [path])
        store.register(man, reanalysis.RELEASE, [(path, "reanalysis_daily")])
        store.save_manifest(man)
        print(f"{name}: {len(new):,} แถว · {path.stat().st_size / 1e6:.1f} MB", flush=True)


def _tw_final(df, month, man):
    """ตัดฝนรายวันชั่วคราวของ ThaiWater ในเดือนที่มีค่าจากคลัง (twhist) แล้ว — ใช้ได้กับ observation และ observation_qc"""
    if not any(f["release"] == twhist.RELEASE and f["name"] == twhist.name(month) for f in man["files"]):
        return df
    return df[~((df.source_id == "thaiwater") & (df.var_id == "precip") & (df.period_h == 24))]


def _tw_dedupe(month, man, d):
    """หลังได้ค่าจากคลังของเดือนนั้น: เขียนไฟล์รายเดือนของ db-<เดือน> ใหม่โดยตัดฝนรายวันชั่วคราวออก
    (ไฟล์รายวันที่ยังไม่รวม ถูกตัดตอน pack)"""
    tag = f"db-{month}"
    have = {f["name"] for f in man["files"] if f["release"] == tag}
    for table in ("observation", "observation_qc"):
        n = f"{table}__{month}.parquet"
        if n not in have:
            continue
        df = pd.read_parquet(store.download(tag, n, Path(d) / tag / n))
        out = _tw_final(df, month, man)
        if len(out) < len(df):
            path = store.write_parquet(schema.conform(out, table), Path(d) / tag / "out" / n, sort=schema.TABLES[table]["pk"])
            store.upload(tag, [path])
            store.register(man, tag, [(path, table)])
            store.save_manifest(man)
            print(f"{tag}/{n}: ตัดฝนรายวันชั่วคราว {len(df) - len(out):,} แถว (ใช้ค่าจากคลังแทน)", flush=True)


def cmd_pack(a):
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    if a.current:                                       # รวมเดือนปัจจุบัน (รายวัน) — ตัดแถวซ้ำข้ามไฟล์รายวันทันที
        for m in ([(now.to_period("M") - 1).strftime("%Y-%m")] if now.day <= 3 else []) + [now.strftime("%Y-%m")]:
            a.month, a.current = m, False
            cmd_pack(a)
        return
    month = a.month or (now.to_period("M") - 1).strftime("%Y-%m")
    tag = f"db-{month}"
    assets = [x["name"] for x in store.list_assets(tag)]
    man = store.load_manifest()
    with tempfile.TemporaryDirectory() as d:
        for table in schema.PARTITION_TIME:
            daily = sorted(n for n in assets if n.startswith(f"{table}__{month}-") and n.endswith(".parquet"))
            if not daily:
                continue
            frames = [pd.read_parquet(store.download(tag, n, Path(d) / n)) for n in daily]
            packed = f"{table}__{month}.parquet"
            if packed in assets:
                frames.insert(0, pd.read_parquet(store.download(tag, packed, Path(d) / packed)))
            df = pd.concat(frames, ignore_index=True).drop_duplicates(schema.TABLES[table]["pk"], keep="first")
            if table in ("observation", "observation_qc"):
                df = _tw_final(df, month, man)
            path = store.write_parquet(schema.conform(df, table), Path(d) / "out" / packed, sort=schema.TABLES[table]["pk"])
            store.upload(tag, [path])
            store.register(man, tag, [(path, table)], drop_names=daily)
            store.save_manifest(man)                    # บันทึกก่อนลบไฟล์รายวัน
            for n in daily:
                store.delete_asset(tag, n)
                Path(d, n).unlink(missing_ok=True)
            print(f"{packed}: {len(df):,} แถว จาก {len(daily)} ไฟล์ · {path.stat().st_size / 1e6:.1f} MB")


def cmd_prune(a):
    """ลบ runs/YYYY/MM/DD ที่เก่ากว่า keep_days และแปลงเข้าฐานข้อมูลแล้ว (อยู่ใน manifest.etl_days)"""
    done = set(store.load_manifest().get("etl_days", []))
    cutoff = pd.Timestamp.now(tz="Asia/Bangkok").tz_localize(None).normalize() - pd.Timedelta(days=a.keep_days)
    removed = 0
    for d in sorted(Path(a.archive, "runs").glob("*/*/*")):
        day = pd.Timestamp("-".join(d.parts[-3:]))
        if day < cutoff and f"{day:%Y-%m-%d}" in done:
            shutil.rmtree(d)
            removed += 1
    print(f"ลบ runs รายวัน {removed} โฟลเดอร์ (เก่ากว่า {cutoff:%Y-%m-%d} และอยู่ในฐานข้อมูลแล้ว)")


def cmd_prevruns(a):
    """พยากรณ์ย้อนหลังจาก Open-Meteo Previous Runs ณ สถานีของกรมอุตุนิยมวิทยา → release db-prevruns
    ทำงานทีละ (แบบจำลอง, เดือน) จนใช้โควตาครบ --budget หน่วย แล้วหยุด (รอบถัดไปทำต่อจากที่ค้าง)"""
    store.ensure_release(prevruns.RELEASE, "ฐานข้อมูล: พยากรณ์ย้อนหลัง (Previous Runs)",
                         "พยากรณ์ย้อนหลังรายชั่วโมง ณ สถานีของกรมอุตุนิยมวิทยา จาก Open-Meteo Previous Runs "
                         f"(ตั้งแต่ {prevruns.START} ถึงเดือนล่าสุดที่ครบ) — โครงสร้างและวิธีใช้: docs/DATABASE.md")
    man = store.load_manifest()
    jobs = prevruns.todo(man)
    if not jobs:
        print("Previous Runs: ครบทุกแบบจำลองและเดือนแล้ว")
        return
    with tempfile.TemporaryDirectory() as d:
        site = _load_dim("site", d)
        st = site[site.site_id.str.startswith("tmd:") & site.lat.notna()].drop_duplicates("site_id").reset_index(drop=True)
        used, done, failed = 0, 0, 0
        for model, month in jobs:
            days = pd.Period(month, "M").days_in_month
            need = prevruns.cost(len(st), days) + prevruns.PROBE_COST
            if used + need > a.budget:
                break
            used += prevruns.PROBE_COST
            # งานที่ค้างจะกลับมาในรอบถัดไปเอง จึงไม่ให้งานเดียวทำให้ขั้นตอนหลังจากนี้ (รวมไฟล์ ซ่อม manifest) ไม่ได้ทำ
            try:
                if not prevruns.available(model, month):
                    man.setdefault("prevrun_unavailable", []).append(f"{model}_{month}")
                    store.save_manifest(man)
                    print(f"{model} {month}: ไม่มีข้อมูลใน Previous Runs")
                    continue
                df = prevruns.model_month(model, month, st)
            except Exception as e:                      # noqa: BLE001
                failed += 1
                print(f"⚠️ {model} {month}: {type(e).__name__}: {e} · ข้ามไปรอบถัดไป", flush=True)
                if failed >= 3:
                    print("⚠️ Previous Runs: ล้มเหลว 3 งาน หยุดรอบนี้", flush=True)
                    break
                continue
            used += need - prevruns.PROBE_COST
            if not len(df):
                continue
            path = store.write_parquet(schema.conform(df, "forecast_prevrun"), Path(d) / f"forecast_prevrun__{model}_{month}.parquet",
                                       sort=schema.TABLES["forecast_prevrun"]["pk"])
            store.upload(prevruns.RELEASE, [path])
            store.register(man, prevruns.RELEASE, [(path, "forecast_prevrun")])
            store.save_manifest(man)
            done += 1
            print(f"{model} {month}: {len(df):,} แถว · {df.site_id.nunique()} สถานี · {path.stat().st_size / 1e6:.1f} MB", flush=True)
        print(f"Previous Runs: เสร็จ {done} งาน · ล้มเหลว {failed} งาน · ใช้โควตา ~{used:,} หน่วย · ค้าง {len(prevruns.todo(man)):,} งาน")


def cmd_mlwp(a):
    """พยากรณ์จากโมเดล AI ที่ NOAA/CIRA รัน (Pangu-Weather, GraphCast, FourCastNet v2, Aurora) ณ สถานีกรมอุตุฯ → release db-mlwp
    ทำทีละ (แบบจำลอง, เดือน) จนครบ --minutes นาที แล้วหยุด (รอบถัดไปทำต่อจากที่ค้าง)"""
    store.ensure_release(mlwp.RELEASE, "ฐานข้อมูล: พยากรณ์จากโมเดล AI ของ NOAA/CIRA",
                         "Pangu-Weather, GraphCast, FourCastNet v2 และ Aurora ที่ NOAA/CIRA รัน (AWS Open Data: noaa-oar-mlwp-data) "
                         f"ณ สถานีของกรมอุตุนิยมวิทยา รอบ 00 UTC ล่วงหน้า 6–168 ชม. (ตั้งแต่ {mlwp.START}) — โครงสร้างและวิธีใช้: docs/DATABASE.md")
    man = store.load_manifest()
    jobs = mlwp.todo(man)
    if not jobs:
        print("โมเดล AI ของ NOAA/CIRA: ครบทุกแบบจำลองและเดือนแล้ว")
        return
    t_end, done = time.time() + 60 * a.minutes, 0
    with tempfile.TemporaryDirectory() as d:
        site = _load_dim("site", d)
        st = site[site.site_id.str.startswith("tmd:") & site.lat.notna()].drop_duplicates("site_id").reset_index(drop=True)
        for model, month in jobs:
            if time.time() > t_end:
                break
            t0 = time.time()
            try:
                df = mlwp.model_month(model, month, st)
            except Exception as e:                      # noqa: BLE001 — งานที่ค้างกลับมาในรอบถัดไปเอง
                print(f"⚠️ {model} {month}: {type(e).__name__}: {e} · ข้ามไปรอบถัดไป", flush=True)
                continue
            if not len(df):
                man.setdefault("mlwp_unavailable", []).append(f"{model}_{month}")
                store.save_manifest(man)
                print(f"{model} {month}: ไม่มีข้อมูลในคลัง", flush=True)
                continue
            path = store.write_parquet(schema.conform(df, "forecast_point"), Path(d) / f"forecast_point__mlwp_{model}_{month}.parquet",
                                       sort=schema.TABLES["forecast_point"]["pk"])
            store.upload(mlwp.RELEASE, [path])
            store.register(man, mlwp.RELEASE, [(path, "forecast_point")])
            store.save_manifest(man)
            done += 1
            print(f"{model} {month}: {len(df):,} แถว · {df.init_time.nunique()} รอบ · {time.time() - t0:.0f} วินาที", flush=True)
    print(f"โมเดล AI ของ NOAA/CIRA: เสร็จ {done} งาน · ค้าง {len(mlwp.todo(man)):,} งาน")


def cmd_twhist(a):
    """ค่าตรวจวัดย้อนหลังจาก ThaiWater (ฝนรายวันทุกเครื่อง + อุณหภูมิ/ความชื้น/ความกดอากาศรายชั่วโมง) → release db-history
    ทำทีละเดือนจากล่าสุดย้อนหลังจนครบ --minutes นาที แล้วหยุด (รอบถัดไปทำต่อจากที่ค้าง)"""
    man = store.load_manifest()
    jobs = twhist.todo(man)[::-1] if a.oldest else twhist.todo(man)
    if not jobs:
        print("ThaiWater ย้อนหลัง: ครบทุกเดือนแล้ว")
        return
    st = twhist.stations()
    t_end, done = time.time() + 60 * a.minutes, 0
    with tempfile.TemporaryDirectory() as d:
        for month in jobs:
            if time.time() > t_end:
                break
            if month not in twhist.todo(man):           # อีกงาน (เช่น GitHub กับเครื่องในเครื่อง) ทำเดือนนี้ไปแล้ว
                continue
            t0 = time.time()
            try:
                df = twhist.month(month, st)
            except Exception as e:                      # noqa: BLE001 — เดือนที่ค้างกลับมาในรอบถัดไปเอง
                print(f"⚠️ {month}: {type(e).__name__}: {e} · ข้ามไปรอบถัดไป", flush=True)
                continue
            if not len(df):
                man.setdefault("twhist_unavailable", []).append(month)
                store.save_manifest(man)
                print(f"{month}: ไม่มีข้อมูลในคลัง", flush=True)
                continue
            path = store.write_parquet(schema.conform(df, "observation"), Path(d) / twhist.name(month), sort=schema.TABLES["observation"]["pk"])
            loc = st.assign(site_id="tw:" + st.id.astype(str))[["site_id", "lat", "lon"]]
            qpath = _twqc_file(df, loc, month, d)
            store.upload(twhist.RELEASE, [path, qpath])
            store.register(man, twhist.RELEASE, [(path, "observation"), (qpath, "observation_qc")])
            store.save_manifest(man)
            _tw_dedupe(month, man, d)
            done += 1
            print(f"{month}: {len(df):,} แถว · {df.site_id.nunique():,} เครื่อง · "
                  + " ".join(f"{k} {v:,}" for k, v in df.var_id.value_counts().items()) + f" · {time.time() - t0:.0f} วินาที", flush=True)
        if done:
            store.publish_dims({"site": etl.merge_sites(_load_dim("site", d), [twhist.site_rows(st).assign(seen=pd.NaT)])}, d, man)
    print(f"ThaiWater ย้อนหลัง: เสร็จ {done} เดือน · ค้าง {len(twhist.todo(man)):,} เดือน")
    if os.environ.get("GITHUB_OUTPUT"):                 # workflow สั่งรอบต่อเฉพาะเมื่อรอบนี้คืบหน้า (กันวนไม่จบ)
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"done={done}\nleft={len(twhist.todo(man))}\n")


def _twqc_file(df, loc, month, d):
    """ธง QC ของค่าตรวจวัด ThaiWater ย้อนหลังหนึ่งเดือน → ไฟล์ observation_qc (เขียนเสมอ แม้ไม่มีธง เพื่อบอกว่าตรวจแล้ว)"""
    obs = df.merge(loc, on="site_id").dropna(subset=["lat", "lon"])
    # shortcut: เกณฑ์ stuck ของฝนในวันที่ 1–2 ของเดือนไม่เห็นวันท้ายเดือนก่อน, ถ้าต้องการให้ครบค่อยโหลดเดือนก่อนมาต่อ
    flags = qc.month_flags(obs, pd.Timestamp(f"{month}-01"))
    flags = flags.assign(source_id="thaiwater") if len(flags) else pd.DataFrame(columns=[c for c, _, _ in schema.TABLES["observation_qc"]["cols"]])
    return store.write_parquet(schema.conform(flags, "observation_qc"), Path(d) / twhist.qc_name(month), sort=schema.TABLES["observation_qc"]["pk"])


def cmd_twqc(a):
    """QC ค่าตรวจวัด ThaiWater ย้อนหลังของเดือนที่ยังไม่มีไฟล์ธง (ข้อมูลที่ดึงก่อนมี QC)"""
    man = store.load_manifest()
    have = {f["name"] for f in man["files"] if f["release"] == twhist.RELEASE}
    jobs = [m for m in twhist.months() if twhist.name(m) in have and twhist.qc_name(m) not in have]
    if a.month:
        jobs = [m for m in jobs if m in a.month]
    t_end, done = time.time() + 60 * a.minutes, 0
    with tempfile.TemporaryDirectory() as d:
        site = _load_dim("site", d)
        loc = site[site.site_id.str.startswith("tw:")][["site_id", "lat", "lon"]]
        for month in jobs:
            if time.time() > t_end:
                break
            t0 = time.time()
            path = store.download(twhist.RELEASE, twhist.name(month), Path(d) / twhist.name(month))
            df = pd.read_parquet(path)
            bad = df.value >= twhist.MISSING                # ไฟล์ที่ดึงก่อนแก้ยังมีค่า "ไม่มีข้อมูล" ปนอยู่: เขียนไฟล์ใหม่โดยตัดออก
            if bad.any():
                df = df[~bad]
                store.write_parquet(schema.conform(df, "observation"), path, sort=schema.TABLES["observation"]["pk"])
            qpath = _twqc_file(df, loc, month, d)
            n = pq.read_metadata(qpath).num_rows
            flags = pd.read_parquet(qpath, columns=["var_id", "flag"])
            print(f"{month}: ตัดค่าไม่มีข้อมูล {bad.sum():,} · ตั้งธง {n:,} จาก {len(df):,} ค่า ({n / len(df):.2%}) · "
                  + " ".join(f"{v}/{f} {c:,}" for (v, f), c in flags.value_counts().items()) + f" · {time.time() - t0:.0f} วินาที", flush=True)
            if a.dry_run:
                continue
            files = [(path, "observation")] * bool(bad.any()) + [(qpath, "observation_qc")]
            store.upload(twhist.RELEASE, [p for p, _ in files])
            store.register(man, twhist.RELEASE, files)
            store.save_manifest(man)
            Path(d, twhist.name(month)).unlink()
            done += 1
    print(f"QC ThaiWater ย้อนหลัง: เสร็จ {done} เดือน · ค้าง {len(jobs) - done} เดือน")


def cmd_api(a):
    """API v1 ของชุดสถานีให้แอปอื่นอ่าน (แทนการต่อฐานข้อมูลโดยตรง) — ดู wxdb/api.py"""
    from . import api
    api.run(all_years=a.all, budget=a.budget, dry_run=a.dry_run)


def cmd_api2(a):
    """API v2 (กรองตามจุด จังหวัด เจ้าของข้อมูล ช่วงเวลา ผ่าน gateway /v2/...) — ดู wxdb/api2.py"""
    from . import api2
    years = None
    if a.years:
        y0, _, y1 = a.years.partition("-")
        years = list(range(int(y0), int(y1 or y0) + 1))
    api2.run(all_years=a.all, budget=a.budget, dry_run=a.dry_run, years=years)


def cmd_inventory(a):
    """สรุปค่าตรวจวัดในฐานข้อมูลรายแหล่ง × ตัวแปร (จำนวนจุด ช่วงเวลา จำนวนค่า ค่าที่ติดธง QC) → db-catalog/inventory.json ให้หน้าเว็บ"""
    from . import connect
    with tempfile.TemporaryDirectory() as d:
        con = connect(tables=["observation", "observation_qc"], cache_dir=d)   # ดาวน์โหลดก่อน: อ่านทั้งตารางจาก URL ช้าและสะดุดเมื่อไฟล์ถูกแทนที่
        inv = con.sql("""
            WITH o AS (SELECT source_id, var_id, period_h, count(DISTINCT site_id) AS sites, min(time) AS t0, max(time) AS t1, count(*) AS n
                       FROM observation GROUP BY ALL),
                 q AS (SELECT source_id, var_id, period_h, count(DISTINCT (site_id, time)) AS flagged FROM observation_qc GROUP BY ALL)
            SELECT o.*, coalesce(q.flagged, 0) AS flagged FROM o LEFT JOIN q USING (source_id, var_id, period_h)
            ORDER BY source_id, var_id, period_h""").df()
        src = {r[0]: r[1:3] for r in catalog.SOURCES}
        var = {r[0]: r[1:4] for r in catalog.VARIABLES}
        rows = [{"source_id": r.source_id, "source": src.get(r.source_id, (r.source_id, ""))[0], "agency": src.get(r.source_id, ("", ""))[1],
                 "var_id": r.var_id, "var_th": var.get(r.var_id, (r.var_id,) * 3)[0], "var_en": var.get(r.var_id, (r.var_id,) * 3)[1],
                 "unit": var.get(r.var_id, ("", "", ""))[2], "period_h": int(r.period_h), "sites": int(r.sites),
                 "from": f"{r.t0:%Y-%m-%d}", "to": f"{r.t1:%Y-%m-%d}", "values": int(r.n), "flagged": int(r.flagged)} for r in inv.itertuples()]
        p = Path(d) / "inventory.json"
        p.write_text(json.dumps({"generated": pd.Timestamp.now("UTC").strftime("%Y-%m-%dT%H:%MZ"), "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
        for r in rows:
            print(f"{r['source_id']:16} {r['var_id']:8} {r['period_h']:>3}h {r['sites']:>6,} จุด {r['from']} – {r['to']} {r['values']:>13,} ค่า · ธง {r['flagged']:,}")
        if not a.dry_run:
            store.upload(store.CATALOG_TAG, [p])


def cmd_qc(a):
    """ควบคุมคุณภาพฝนรายวันของโทรมาตร ThaiWater (เทียบสถานีข้างเคียง) → ตาราง observation_qc"""
    now = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    days = pd.date_range(a.start or now - pd.Timedelta(days=a.days), a.end or now - pd.Timedelta(days=1), freq="D")
    from . import connect
    con = connect(tables=["observation", "site"], months=sorted({f"{x:%Y-%m}" for x in days} | {f"{days[0] - pd.Timedelta(days=7):%Y-%m}"}))
    flags = qc.rain_daily(con, days[0], days[-1] + pd.Timedelta(days=1))
    print(f"QC ฝนรายวัน {days[0]:%Y-%m-%d} – {days[-1]:%Y-%m-%d}: ตั้งธง {len(flags):,} ค่า "
          + " · ".join(f"{k} {v:,}" for k, v in flags.flag.value_counts().items()) if len(flags) else "")
    if len(flags) and not a.dry_run:
        with tempfile.TemporaryDirectory() as d:
            parts = [("observation_qc", m, p) for m, p in store.write_fact(flags, "observation_qc", d, suffix="qc")]
            store.publish_facts(parts)


def cmd_sensor(a):
    """ค่าตรวจวัดจากเซนเซอร์ของผู้ใช้ (ThingsBoard) → observation ในไฟล์รายวันของเดือนนั้น (pack ตัดแถวซ้ำภายหลัง)"""
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    with tempfile.TemporaryDirectory() as d:
        parts, sites = [], []
        for sid, s in sensor.SENSORS.items():
            start = pd.Timestamp(a.start or s["since"] if a.start or a.all else now.normalize() - pd.Timedelta(days=a.days))
            try:
                df = sensor.fetch(sid, start, now)
            except Exception as e:                      # noqa: BLE001  เซิร์ฟเวอร์ของเซนเซอร์อยู่นอกระบบ ล่มได้ (เช่น 503) · รอบถัดไปดึงย้อนหลังให้เอง
                print(f"⚠️ {sid}: {type(e).__name__}: {e} · ข้ามรอบนี้", flush=True)
                continue
            if df is None or not len(df):
                continue
            print(f"{sid}: {len(df):,} ค่า · {df.time.min():%Y-%m-%d %H:%M} – {df.time.max():%Y-%m-%d %H:%M} UTC")
            parts += [("observation", m, p) for m, p in store.write_fact(df, "observation", d, suffix=sid)]
            sites.append(sensor.site_rows().assign(seen=df.time.max()))
        if not parts:
            return
        man = store.publish_facts(parts)
        old = _load_dim("site", d)
        store.publish_dims({"site": etl.merge_sites(old, sites)}, d, man)


def cmd_reconcile(a):
    """ซ่อม manifest: ลงทะเบียนไฟล์ใน release ที่ไม่อยู่ใน manifest"""
    added = store.reconcile()
    print(f"reconcile: เพิ่ม {len(added)} ไฟล์" + ("".join(f"\n  {x}" for x in added) if added else ""))


def cmd_status(a):
    man = store.load_manifest()
    print(f"ปรับปรุง {man.get('generated', '–')}")
    for t, v in sorted(man.get("totals", {}).items()):
        fs = [f for f in man["files"] if f["table"] == t and f.get("tmin")]
        span = f"{min(f['tmin'] for f in fs)[:10]} → {max(f['tmax'] for f in fs)[:10]}" if fs else ""
        print(f"  {t:18s} {v['files']:4d} ไฟล์ {v['rows']:>13,} แถว {v['bytes'] / 1e6:9.1f} MB  {span}")


def cmd_sites(a):
    """ซ่อมตาราง site: ของเดิม + สำเนาสำรองใน db-catalog (ถ้าระบุ) + รายชื่อสถานีของแหล่งย้อนหลัง (ไม่ดาวน์โหลดค่าตรวจวัด)
    แถวของตารางปัจจุบันชนะเสมอ — เติมเฉพาะจุดที่หายไป"""
    man = store.load_manifest()
    with tempfile.TemporaryDirectory() as d:
        old = _load_dim("site", d)
        if old is None:
            raise SystemExit("ไม่พบตาราง site เดิม — ไม่ซ่อม")
        parts = []
        if a.backup:
            b = pd.read_parquet(store.download(store.CATALOG_TAG, a.backup, Path(d) / "backup.parquet"))
            b = b.drop(columns=["cell_id"], errors="ignore")
            parts += [b.drop(columns=["first_seen", "last_seen"], errors="ignore").assign(seen=b.get(c)) for c in ("first_seen", "last_seen")]
        parts += [x.assign(seen=pd.NaT) for x in etl.static_sites("archive")]   # โทรมาตร เขต/แขวง กทม. จังหวัด จุดตรวจสอบ
        parts.append(history.site_rows(history.stations()).assign(seen=pd.NaT))
        parts.append(metar.site_rows(metar.stations()).assign(seen=pd.NaT))
        parts.append(twhist.site_rows(twhist.stations()).assign(seen=pd.NaT))
        if a.gsod_year:
            parts.append(gsod.year(a.gsod_year)[1].assign(seen=pd.NaT))
        new = etl.merge_sites(old, parts)
        assert set(old.site_id) <= set(new.site_id), "ห้ามทำให้จุดเดิมหาย"
        cnt = pd.DataFrame({"เดิม": old.network.value_counts(), "ใหม่": new.network.value_counts()}).fillna(0).astype(int)
        print(cnt.to_string(), f"\nรวม {len(old):,} → {len(new):,} จุด")
        if a.dry_run:
            return
        store.publish_dims({"site": new}, d, man)

def main(argv=None):
    p = argparse.ArgumentParser(prog="wxdb", description="ฐานข้อมูลอุตุนิยมวิทยาและแบบจำลองพยากรณ์อากาศของประเทศไทย")
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("catalog").set_defaults(fn=cmd_catalog)
    e = s.add_parser("etl")
    e.add_argument("--archive", default="archive")
    e.add_argument("--day")
    e.add_argument("--from", dest="start")
    e.add_argument("--to", dest="end")
    e.set_defaults(fn=cmd_etl)
    g = s.add_parser("grid")
    g.add_argument("--days", type=int, default=3)
    g.add_argument("--models", nargs="*")
    g.add_argument("--max-cycles", type=int, default=9)
    g.set_defaults(fn=cmd_grid)
    s.add_parser("points").set_defaults(fn=cmd_points)
    hp = s.add_parser("history")
    hp.add_argument("--years", help="เช่น 2000-2025 หรือ 2026 (ค่าเริ่มต้น: ปีปัจจุบัน)")
    hp.add_argument("--source", choices=["ghcnh", "gsod", "metar"], default="ghcnh",
                    help="gsod: ค่ารายวัน 2543–2568 (หยุดปรับปรุง ส.ค. 2568) · metar: รายงานรายชั่วโมงของสนามบินจาก IEM")
    hp.set_defaults(fn=cmd_history)
    rp = s.add_parser("reanalysis")
    rp.add_argument("--source", choices=["gee", "monthly"], default="monthly")
    rp.add_argument("--years", help="สำหรับ --source gee เช่น 2000-2026")
    rp.add_argument("--datasets", nargs="+", default=["era5_land", "chirps"], choices=["era5_land", "chirps", "imerg", "gsmap"],
                    help="สำหรับ --source gee (imerg, gsmap ดึงได้เฉพาะผ่าน GEE)")
    rp.set_defaults(fn=cmd_reanalysis)
    k = s.add_parser("pack")
    k.add_argument("--month")
    k.add_argument("--current", action="store_true", help="รวมไฟล์รายวันของเดือนปัจจุบัน (และเดือนก่อนใน 3 วันแรก)")
    k.set_defaults(fn=cmd_pack)
    r = s.add_parser("prune")
    r.add_argument("--archive", default="archive")
    r.add_argument("--keep-days", type=int, default=35)
    r.set_defaults(fn=cmd_prune)
    pr = s.add_parser("prevruns")
    pr.add_argument("--budget", type=int, default=4000, help="โควตา Open-Meteo สูงสุดที่ใช้ในรอบนี้ (หน่วย)")
    pr.set_defaults(fn=cmd_prevruns)
    ml = s.add_parser("mlwp")
    ml.add_argument("--minutes", type=float, default=40, help="ไม่เริ่มงานใหม่หลังจากนี้ (นาที)")
    ml.set_defaults(fn=cmd_mlwp)
    tw = s.add_parser("twhist")
    tw.add_argument("--minutes", type=float, default=40, help="ไม่เริ่มเดือนใหม่หลังจากนี้ (นาที)")
    tw.add_argument("--oldest", action="store_true", help="เริ่มจากเดือนเก่าสุด (ใช้รันในเครื่องคู่กับ GitHub ที่ทำจากเดือนล่าสุด)")
    tw.set_defaults(fn=cmd_twhist)
    ap_ = s.add_parser("api")
    ap_.add_argument("--all", action="store_true", help="ทุกปีตั้งแต่ 2000 (ค่าเริ่มต้น: ปีปัจจุบัน)")
    ap_.add_argument("--budget", type=int, default=1500, help="โควตา Open-Meteo สูงสุดสำหรับ Previous Runs ในรอบนี้")
    ap_.add_argument("--dry-run", action="store_true")
    ap_.set_defaults(fn=cmd_api)
    a2 = s.add_parser("api2")
    a2.add_argument("--all", action="store_true", help="ทุกปีตั้งแต่ 2000 (ค่าเริ่มต้น: ปีปัจจุบัน และปีก่อนในเดือน ม.ค.)")
    a2.add_argument("--years", default="", help="ช่วงปี เช่น 2020-2025")
    a2.add_argument("--budget", type=int, default=1500, help="โควตา Open-Meteo สูงสุดสำหรับ Previous Runs ในรอบนี้")
    a2.add_argument("--dry-run", action="store_true")
    a2.set_defaults(fn=cmd_api2)
    iv = s.add_parser("inventory")
    iv.add_argument("--dry-run", action="store_true")
    iv.set_defaults(fn=cmd_inventory)
    tq = s.add_parser("twqc")
    tq.add_argument("--minutes", type=float, default=40, help="ไม่เริ่มเดือนใหม่หลังจากนี้ (นาที)")
    tq.add_argument("--month", nargs="*", help="เฉพาะเดือนเหล่านี้ เช่น 2024-04")
    tq.add_argument("--dry-run", action="store_true")
    tq.set_defaults(fn=cmd_twqc)
    q = s.add_parser("qc")
    q.add_argument("--days", type=int, default=10)
    q.add_argument("--from", dest="start")
    q.add_argument("--to", dest="end")
    q.add_argument("--dry-run", action="store_true")
    q.set_defaults(fn=cmd_qc)
    sn = s.add_parser("sensor")
    sn.add_argument("--days", type=int, default=7, help="ดึงย้อนหลังกี่วัน (ค่าเริ่มต้น 7 เผื่อเซิร์ฟเวอร์ของเซนเซอร์ล่มหลายวัน)")
    sn.add_argument("--from", dest="start")
    sn.add_argument("--all", action="store_true", help="ดึงตั้งแต่วันแรกของเซนเซอร์")
    sn.set_defaults(fn=cmd_sensor)
    st_ = s.add_parser("sites")
    st_.add_argument("--backup", default="", help="ชื่อไฟล์สำเนา site ใน release db-catalog เช่น site_backup_2026-12-17.parquet")
    st_.add_argument("--gsod-year", type=int, default=0, help="เติมสถานี GSOD จากไฟล์ของปีนี้ (ต้องดาวน์โหลดไฟล์ทั้งปี)")
    st_.add_argument("--dry-run", action="store_true")
    st_.set_defaults(fn=cmd_sites)
    s.add_parser("reconcile").set_defaults(fn=cmd_reconcile)
    s.add_parser("status").set_defaults(fn=cmd_status)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
