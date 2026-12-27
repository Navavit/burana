"""การควบคุมคุณภาพค่าตรวจวัดของโทรมาตร ThaiWater — บันทึกเฉพาะค่าที่ถูกตั้งธงในตาราง observation_qc (ไม่ลบค่า)

ฝนรายวัน (07:00–07:00 น.) เทียบสถานีข้างเคียง (spatial buddy check)
  range          ค่าน้อยกว่า 0 หรือมากกว่า 400 มม./วัน
  stuck          ค่าเดิมที่ไม่ใช่ 0 ซ้ำกัน 3 วันติดต่อกัน (เครื่องค้าง)
  isolated_high  ≥ 50 มม. ขณะที่สถานีข้างเคียง (รัศมี 25 กม., ≥ 3 สถานี) มีมัธยฐาน < 2 มม. และไม่มีสถานีใดเกิน 10 มม.
  false_zero     0 มม. ขณะที่สถานีข้างเคียงทุกแห่งมีฝน ≥ 5 มม. และมัธยฐาน ≥ 20 มม. (เครื่องไม่บันทึก)
อุณหภูมิ (t2m) ความชื้นสัมพัทธ์ (rh2m) ความกดอากาศที่ระดับสถานี (pres) รายชั่วโมง
  range          นอกช่วงที่เป็นไปได้ในประเทศไทย (t2m −5–48 °C · rh2m 1–100 % · pres 700–1,100 hPa)
  spike          ต่างจากค่าก่อนและหลัง (ห่าง ≤ 3 ชม.) ไปทางเดียวกันเกิน 8 °C · 40 % · 5 hPa
  stuck          ค่าเดิมซ้ำกันนาน ≥ 6 ชม. (rh2m ไม่นับค่า ≥ 99 % ซึ่งเกิดได้จริงเมื่ออากาศอิ่มตัว)
  buddy          t2m: ค่าผิดปกติจากค่าเฉลี่ยรายชั่วโมงของสถานีเองในเดือนนั้น ต่างจากมัธยฐานของสถานีข้างเคียง (25 กม., ≥ 3 สถานี) เกิน 10 °C
                 (เทียบค่าผิดปกติแทนค่าดิบเพื่อตัดผลของความสูงที่ต่างกัน)
เกณฑ์อ้างอิงแนวทาง WMO-No. 488 / WMO-No. 1269 และ Durre et al. (2010, J. Appl. Meteor. Climatol.) ปรับให้เหมาะกับเขตร้อน
ฝนหรือพายุฝนฟ้าคะนองเฉพาะจุดอาจถูกตั้งธง isolated_high / buddy ได้ จึงเก็บเป็นธง ไม่ลบค่า — ผู้ใช้ตัดสินใจคัดออกเอง
"""
import numpy as np
import pandas as pd

R_KM = 25
MIN_REF = 3


def _neighbours(lat, lon, r_km=R_KM):
    """ดัชนีสถานีข้างเคียงในรัศมี r_km (ไม่รวมตัวเอง)"""
    la, lo = np.radians(lat), np.radians(lon)
    out = []
    for i in range(len(la)):
        d = 2 * 6371 * np.arcsin(np.sqrt(np.sin((la - la[i]) / 2) ** 2 + np.cos(la[i]) * np.cos(la) * np.sin((lo - lo[i]) / 2) ** 2))
        out.append(np.where((d <= r_km) & (d > 0))[0])
    return out


def rain_daily(con, start, end):
    """ฝน 24 ชม. ของ ThaiWater ที่สิ้นสุด 07:00 น. ในช่วง [start, end) → DataFrame ธง (schema observation_qc)"""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    obs = con.sql(f"""
        SELECT o.site_id, o.time, o.value, s.lat, s.lon FROM observation o JOIN site s USING (site_id)
        WHERE o.source_id = 'thaiwater' AND o.var_id = 'precip' AND o.period_h = 24 AND hour(o.time) = 0
          AND o.time >= TIMESTAMP '{start - pd.Timedelta(days=2):%Y-%m-%d %H:%M}' AND o.time < TIMESTAMP '{end:%Y-%m-%d %H:%M}'
          AND s.lat IS NOT NULL""").df()
    df = rain_flags(obs, start)
    if len(df):
        df["source_id"] = "thaiwater"
    return df


def rain_flags(obs, start):
    """obs: site_id, time, value, lat, lon ของฝน 24 ชม. (รวมวันก่อน start 2 วันสำหรับเกณฑ์ stuck) → ธงของวันตั้งแต่ start"""
    if obs.empty:
        return pd.DataFrame()
    obs = obs.drop_duplicates(["site_id", "time"])
    wide = obs.pivot(index="time", columns="site_id", values="value").sort_index()
    loc = obs.drop_duplicates("site_id").set_index("site_id").loc[wide.columns]
    nb = _neighbours(loc.lat.to_numpy(), loc.lon.to_numpy())
    ids = wide.columns.to_numpy()
    v = wide.to_numpy()
    rows = []
    for ti, t in enumerate(wide.index):
        if t < start:
            continue
        x = v[ti]
        for i, val in enumerate(x):
            if np.isnan(val):
                continue
            ref = x[nb[i]]
            ref = ref[~np.isnan(ref)]
            med = float(np.median(ref)) if len(ref) else np.nan
            flag = None
            if val < 0 or val > 400:
                flag = "range"
            elif val > 0 and ti >= 2 and v[ti - 1, i] == val and v[ti - 2, i] == val:
                flag = "stuck"
            elif len(ref) >= MIN_REF and val >= 50 and med < 2 and ref.max() < 10:
                flag = "isolated_high"
            elif len(ref) >= MIN_REF and val == 0 and med >= 20 and ref.min() >= 5:
                flag = "false_zero"
            if flag:
                rows.append((ids[i], t, flag, val, med, len(ref)))
    df = pd.DataFrame(rows, columns=["site_id", "time", "flag", "value", "ref", "n_ref"])
    df["var_id"], df["period_h"] = "precip", 24
    return df


MET = {"t2m": (-5, 48, 8), "rh2m": (1, 100, 40), "pres": (700, 1100, 5)}   # ต่ำสุด สูงสุด เกณฑ์ spike
STUCK_H, GAP_H, BUDDY_C = 6, 3, 10


def met_flags(obs):
    """obs: site_id, time, var_id, value, lat, lon ของค่ารายชั่วโมง (period 0) → ธง range / spike / stuck / buddy"""
    out = []
    for var, (lo, hi, jump) in MET.items():
        d = obs[obs.var_id == var].drop_duplicates(["site_id", "time"]).sort_values(["site_id", "time"]).reset_index(drop=True)
        if d.empty:
            continue
        g = d.groupby("site_id")
        v, t = d.value, d.time
        prev, nxt = g.value.shift(1), g.value.shift(-1)
        near = ((t - g.time.shift(1)) <= pd.Timedelta(hours=GAP_H)) & ((g.time.shift(-1) - t) <= pd.Timedelta(hours=GAP_H))
        spike = near & (((v - prev > jump) & (v - nxt > jump)) | ((prev - v > jump) & (nxt - v > jump)))
        new_run = (v != prev) | ((t - g.time.shift(1)) > pd.Timedelta(hours=GAP_H))
        run = new_run.cumsum()
        span = t.groupby(run).transform("max") - t.groupby(run).transform("min")
        stuck = span >= pd.Timedelta(hours=STUCK_H)
        if var == "rh2m":
            stuck &= v < 99
        rng = (v < lo) | (v > hi)
        ref = (prev + nxt) / 2
        for flag, m, r in (("range", rng, np.nan), ("spike", spike & ~rng, ref), ("stuck", stuck & ~rng, np.nan)):
            f = d[m].assign(flag=flag, ref=r[m] if not np.isscalar(r) else r, n_ref=0)
            out.append(f)
        if var == "t2m":
            ok = d[~rng & ~spike]
            out.append(_buddy(ok))
    out = [f for f in out if len(f)]
    if not out:
        return pd.DataFrame()
    df = pd.concat(out, ignore_index=True)[["site_id", "time", "var_id", "flag", "value", "ref", "n_ref"]]
    df["period_h"] = 0
    return df


def _buddy(d):
    """t2m ที่ค่าผิดปกติ (จากค่าเฉลี่ยรายชั่วโมงของตัวเองในชุดนี้) ต่างจากสถานีข้างเคียงเกิน BUDDY_C"""
    clim = d.groupby(["site_id", d.time.dt.hour]).value.transform("mean")
    n = d.groupby(["site_id", d.time.dt.hour]).value.transform("size")
    d = d.assign(anom=d.value - clim, clim=clim)[n >= 10]
    if d.empty:
        return d
    wide = d.pivot(index="time", columns="site_id", values="anom")
    loc = d.drop_duplicates("site_id").set_index("site_id").loc[wide.columns]
    nb = _neighbours(loc.lat.to_numpy(), loc.lon.to_numpy())
    a = wide.to_numpy()
    med, cnt = np.full_like(a, np.nan), np.zeros(a.shape, dtype=int)
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)       # แถวที่ข้างเคียงว่างทั้งหมด
        for i, js in enumerate(nb):
            if len(js) >= 3:
                med[:, i] = np.nanmedian(a[:, js], axis=1)
                cnt[:, i] = (~np.isnan(a[:, js])).sum(axis=1)
    bad = (np.abs(a - med) > BUDDY_C) & (cnt >= 3)
    ti, si = np.nonzero(bad)
    if not len(ti):
        return d.iloc[:0]
    key = pd.DataFrame({"site_id": wide.columns[si], "time": wide.index[ti], "mref": med[ti, si], "n_ref": cnt[ti, si]})
    f = d.merge(key, on=["site_id", "time"])
    return f.assign(flag="buddy", ref=f.clim + f.mref)


def month_flags(obs, start):
    """ธง QC ของไฟล์ค่าตรวจวัดหนึ่งเดือน (ฝนรายวัน + ค่ารายชั่วโมง) · obs ต้องมี lat, lon"""
    rain = obs[(obs.var_id == "precip") & (obs.period_h == 24)]
    parts = [rain_flags(rain[["site_id", "time", "value", "lat", "lon"]], start), met_flags(obs[obs.period_h == 0])]
    parts = [p for p in parts if len(p)]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


if __name__ == "__main__":                              # ตรวจเร็ว: 4 สถานีสังเคราะห์ใกล้กัน 15 วัน ใส่ความผิดพลาดชนิดละ 1 จุด
    t = pd.date_range("2024-04-01", periods=360, freq="h")
    rows = []
    for k, (la, lo) in enumerate([(13.70, 100.50), (13.75, 100.55), (13.72, 100.45), (13.78, 100.52)]):
        tv = 30 + 5 * np.sin(2 * np.pi * t.hour / 24) + k * 0.3
        for var, vals in [("t2m", tv), ("rh2m", 100 - tv), ("pres", 1008 + np.arange(len(t)) % 7 * 0.1)]:
            rows += [dict(site_id=f"s{k}", time=x, var_id=var, period_h=0, value=float(v), lat=la, lon=lo) for x, v in zip(t, vals)]
    o = pd.DataFrame(rows)
    at = lambda s, var, i: (o.site_id == s) & (o.var_id == var) & (o.time.isin(t[i]))  # noqa: E731
    o.loc[at("s0", "t2m", [100]), "value"] = 60
    o.loc[at("s1", "t2m", [150]), "value"] += 12
    o.loc[at("s2", "pres", range(200, 208)), "value"] = 1001.0
    o.loc[at("s3", "t2m", range(250, 262)), "value"] -= 14
    got = set(zip(*met_flags(o)[["site_id", "var_id", "flag"]].T.values))
    assert got == {("s0", "t2m", "range"), ("s1", "t2m", "spike"), ("s2", "pres", "stuck"), ("s3", "t2m", "buddy")}, got
    print("qc self-check OK")
