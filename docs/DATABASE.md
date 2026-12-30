# ฐานข้อมูลอุตุนิยมวิทยาและแบบจำลองพยากรณ์อากาศของประเทศไทย (wxdb)

ฐานข้อมูลระยะยาวของระบบ BURANA (บูรณา) รวบรวม **ค่าตรวจวัดจากสถานี**, **ผลพยากรณ์จากแบบจำลองหลายระบบ** และ **ผลการตรวจสอบความถูกต้อง** ครอบคลุมทั้งประเทศไทย มีโครงสร้างตาราง (schema) และความสัมพันธ์ที่กำหนดชัดเจน เพื่อใช้ซ้ำในงานวิจัยต่อเนื่องได้ ทุกองค์ประกอบใช้บริการที่ไม่มีค่าใช้จ่าย

| หัวข้อ | รายละเอียด |
|---|---|
| ขอบเขตเชิงพื้นที่ | ประเทศไทย: กริด th025 (0.25°, 957 เซลล์ ซึ่ง 694 เซลล์อยู่ในประเทศ), สถานีอุตุนิยมวิทยา ~128 แห่ง (GHCNh ~160), โทรมาตร ~4,300 เครื่อง, สถานีคุณภาพอากาศ 173 แห่ง, จุดตัวแทน 77 จังหวัดและ 50 เขตของกรุงเทพมหานคร |
| ขอบเขตเชิงเวลา | ค่าตรวจวัดรายชั่วโมง (GHCNh) ค่าตรวจวัดรายวัน (GSOD, ถึง ส.ค. 2025) และ ERA5-Land/CHIRPS/IMERG/GSMaP รายวัน ตั้งแต่ 1 ม.ค. 2000 · พยากรณ์ย้อนหลัง (Previous Runs) มิ.ย. 2024 – เดือนล่าสุดที่ครบ · ค่าตรวจวัดของหน่วยงานไทยและพยากรณ์ ณ จุด ตั้งแต่ 27 ก.ย. 2569 · พยากรณ์กริดตั้งแต่ 16 ต.ค. 2569 · ปรับปรุงอัตโนมัติทุกวัน |
| รูปแบบ | Apache Parquet (บีบอัด zstd) แบ่งไฟล์รายเดือน · เวลาเป็น UTC ทั้งหมด |
| ที่จัดเก็บ | GitHub Releases ของ repository นี้ (`db-catalog`, `db-YYYY-MM`, `db-history`, `db-prevruns`, `db-mlwp`) · ไม่มีค่าใช้จ่ายสำหรับ repository สาธารณะ |
| เครื่องมืออ่าน | DuckDB (SQL), pandas, pyarrow, R `arrow` หรือโปรแกรมใดที่อ่าน Parquet ได้ |
| ขนาดโดยประมาณ | ~1.3 GB/ปี (พยากรณ์กริด) + ~0.2 GB/ปี (ส่วนอื่น) · ข้อมูลย้อนหลัง 2000–2026 ~0.3 GB · พยากรณ์ย้อนหลัง ~0.2 GB |

## 1. ขั้นตอนการไหลของข้อมูล (data flow)

```mermaid
flowchart LR
  subgraph SRC["แหล่งข้อมูล"]
    direction TB
    S1["กรมอุตุนิยมวิทยา<br/>สถานีราย 3 ชม./รายวัน"]
    S2["ThaiWater (สสน.)<br/>โทรมาตรรายชั่วโมง/24 ชม."]
    S3["Open-Meteo<br/>12 แบบจำลอง + 6 ensemble"]
    S4["TMD WRF · Google Weather<br/>HII WRF-ROMS"]
    S5["ECMWF Open Data<br/>IFS · AIFS (GRIB)"]
    S6["NOAA NOMADS<br/>GFS (GRIB)"]
    S7["ผู้ใช้<br/>รายงานฝน"]
    S8["Air4Thai (คพ.)<br/>คุณภาพอากาศ 173 สถานี"]
    S9["NOAA GHCNh / GSOD · METAR (IEM)<br/>สถานีรายชั่วโมง/รายวัน 2000–"]
    S10["ERA5-Land · CHIRPS · IMERG · GSMaP<br/>GEE · Open-Meteo · CHC"]
    S11["Open-Meteo Previous Runs<br/>พยากรณ์ย้อนหลัง 2024–2026"]
    S12["เซนเซอร์ของผู้ใช้<br/>ThingsBoard"]
    S13["NOAA/CIRA AI Weather Prediction<br/>Pangu · GraphCast · FourCastNet · Aurora"]
  end

  subgraph HOURLY["รอบรายชั่วโมง · collect.yml"]
    direction TB
    C1["collector.py run<br/>ดึง · ตรวจสอบ · สรุป"]
    C2[("branch data<br/>CSV รายวัน/รายรอบ<br/>คลังระยะสั้น")]
    C3["GitHub Pages<br/>หน้าเว็บ"]
    C1 --> C2
    C1 --> C3
  end

  subgraph DB["ฐานข้อมูล · database.yml"]
    direction TB
    D1["wxdb grid<br/>วันละ 2 รอบ"]
    D2["wxdb etl<br/>วันละครั้ง (ล่าช้า 2 วัน)"]
    D3["wxdb pack<br/>รายเดือน"]
    D4["wxdb points<br/>สั่งรันเอง"]
    D5["wxdb history · reanalysis<br/>รายเดือน"]
    D6["wxdb qc · reconcile<br/>วันละครั้ง"]
    D7["wxdb prevruns<br/>วันละ 2 รอบจนครบ"]
    D8["wxdb sensor<br/>วันละ 2 รอบ"]
    D9["wxdb mlwp<br/>วันละ 2 รอบจนครบ"]
    R4[("Release db-mlwp<br/>โมเดล AI ของ NOAA/CIRA")]
    R3[("Release db-prevruns<br/>พยากรณ์ย้อนหลัง")]
    R1[("Release db-YYYY-MM<br/>ตารางข้อเท็จจริง")]
    R2[("Release db-history<br/>ข้อมูลย้อนหลังรายปี")]
    R0[("Release db-catalog<br/>ตารางมิติ + manifest")]
    D1 --> R1
    D2 --> R1
    D2 --> R0
    D1 --> R0
    R1 --> D3 --> R1
    D4 --> R1
    D5 --> R2
    D7 --> R3
    D8 --> R1
    D9 --> R4
    R1 --> D6 --> R1
  end

  subgraph USE["การใช้ข้อมูล"]
    direction TB
    U1["DuckDB / pandas<br/>wxdb.connect()"]
    U3["analysis/<br/>heat_forecast_backtest"]
    U2["งานประยุกต์ เช่น HEAT-SAFE Bangkok<br/>(pip install wxdb ตรึง tag)"]
  end

  S1 & S2 & S3 & S4 & S7 & S8 --> C1
  S5 & S6 --> D1
  S3 --> D4
  S9 & S10 --> D5
  S11 --> D7
  S13 --> D9
  S12 --> D8
  C2 --> D2
  R0 & R1 & R2 & R3 --> U1 --> U2
  U1 --> U3
```

| ขั้นตอน | ความถี่ | อินพุต | เอาต์พุต | โปรแกรม |
|---|---|---|---|---|
| เก็บข้อมูลรายชั่วโมง | ทุกชั่วโมง | API ของแหล่งข้อมูล | branch `data`, หน้าเว็บ | `collector.py run` |
| พยากรณ์กริด | 09:20 และ 21:20 UTC | GRIB ของ ECMWF/NOAA | `forecast_grid`, `run` | `python -m wxdb grid` |
| พยากรณ์ ณ สถานีอุตุนิยมวิทยาทุกแห่ง (จุดตรวจทั่วประเทศ) | ทุก 3 ชม. (01, 04, 07, … น.) ใน collect.yml | Open-Meteo (อุณหภูมิและฝน ทุกแบบจำลอง) | branch `data` → `forecast_point` (ผ่าน etl, site_id = tmd:<รหัส>) | `weather_verify.collect_national` (สั่งดึงเพิ่มพร้อมความชื้นด้วย `python -m wxdb points`) |
| แปลงคลังรายชั่วโมง (ETL) | 21:20 UTC (วันที่ยังไม่ได้แปลงใน 7 วันล่าสุด) | branch `data` | `observation`, `forecast_point`, `forecast_hii`, `forecast_district`, `verification_pair`, `site`, `run` | `python -m wxdb etl` |
| โมเดล AI ของ NOAA/CIRA | 09:20 และ 21:20 UTC (≤ 30 นาที/รอบ จนครบ) | AWS Open Data `noaa-oar-mlwp-data` (netCDF, อ่านเฉพาะก้อนที่ใช้) | `forecast_point` (`db-mlwp`) | `python -m wxdb mlwp` |
| รวมไฟล์รายเดือน | วันที่ 3 ของเดือน | ไฟล์รายวันของเดือนก่อน | `<table>__YYYY-MM.parquet` | `python -m wxdb pack` |
| ค่าตรวจวัดย้อนหลัง | วันที่ 3 ของเดือน (ปีปัจจุบัน) | NOAA GHCNh | `observation` (`db-history`) | `python -m wxdb history` |
| ค่าสุดท้ายรายเดือนจากคลังของ ThaiWater | 09:20 และ 21:20 UTC (เดือนละครั้งเมื่อครบเดือน) | ThaiWater (สสน.): ฝนรายวัน 4,264 เครื่อง (พ.ค. 2557–) + อุณหภูมิ ความชื้น ความกดอากาศที่ระดับสถานีรายชั่วโมง 1,623 เครื่อง (สสน. ฝนหลวง กรมอุตุฯ, ก.ค. 2555–) · ~221 ล้านค่า | `observation` (`db-history`, `observation__thaiwater_<YYYY-MM>.parquet`, source_id `thaiwater` เดียวกับค่ารายวัน · แทนฝนรายวันชั่วคราวของเดือนนั้น) | `python -m wxdb twhist` |
| ข้อมูลย้อนหลังเชิงกริด | วันที่ 3 ของเดือน (3 เดือนล่าสุด) | ERA5-Land, CHIRPS | `reanalysis_daily` (`db-history`) | `python -m wxdb reanalysis` |
| ลดขนาดคลังระยะสั้น | วันที่ 3 ของเดือน | branch `data` | ลบ `runs/` ที่เก่ากว่า 35 วันและแปลงแล้ว แล้วยุบประวัติเหลือ commit เดียว | `python -m wxdb prune`, `scripts/squash_data.sh` |

โมเดล AI ที่ NOAA/CIRA รัน (release `db-mlwp`, ไฟล์ `forecast_point__mlwp_<model>_<YYYY-MM>.parquet`): `pangu_*`, `graphcast_*`, `fourcastnet2_*`, `aurora_*`  
โดย `_gfs` / `_ifs` คือเริ่มจากข้อมูลตั้งต้นของ GFS / IFS · รอบ 00 UTC ล่วงหน้า 6–168 ชม. ทุก 6 ชม. · จุดกริด 0.25° ที่ใกล้สถานีกรมอุตุฯ ที่สุด ·  
`t2m` ทุกโมเดล, `precip` เฉพาะ GraphCast และเป็น**ฝนสะสม 6 ชม.** ที่สิ้นสุด `valid_time` (ไม่ใช่รายชั่วโมง) · `connect(months=…)` ไม่รวม release นี้ ให้ใช้ `connect(["forecast_point"])`

หลักการ: branch `data` (อยู่ใน repository ข้อมูลแบบ private ตาม `WXDB_REPO` ไม่ใช่ repository `burana`) เป็น **คลังระยะสั้น** สำหรับหน้าเว็บและการตรวจสอบรายชั่วโมง ส่วน Releases เป็น **คลังระยะยาว** ที่มีโครงสร้างตาม schema ข้อมูลทุกแถวในคลังระยะยาวเป็น UTC มีหน่วยตามตาราง `variable` และอ้างอิงจุด/แบบจำลองผ่านคีย์

## 2. แผนภาพความสัมพันธ์ (ER diagram)

แบบจำลองดาว (star schema): ตารางมิติ (`source`, `model`, `variable`, `site`, `grid_cell`, `run`) อธิบายบริบท ส่วนตารางข้อเท็จจริง (`observation`, `forecast_*`, `verification_pair`) เก็บค่าและอ้างอิงมิติผ่านคีย์นอก ตาราง `site` เชื่อมกับ `grid_cell` ผ่าน `cell_id` ทำให้จับคู่ค่าตรวจวัดกับพยากรณ์กริดได้โดยตรง

<!-- ER_START -->
```mermaid
erDiagram
    source {
        string source_id PK
        string name
        string agency
        string kind
        string url
        string license
        string time_res
        string notes
    }
    model {
        string model_id PK
        string name
        string agency
        string kind
        string physics
        float grid_km
        int members
        string source_id FK
    }
    variable {
        string var_id PK
        string name_th
        string name_en
        string unit
        string cell_method
        string cf_name
    }
    site {
        string site_id PK
        string network
        string native_id
        string name
        string province
        string agency
        double lat
        double lon
        float elev_m
        int cell_id FK
        string source_id FK
        timestamp first_seen
        timestamp last_seen
    }
    grid_cell {
        int cell_id PK
        int row
        int col
        float lat
        float lon
        bool in_thailand
        string province_th
        string province_en
    }
    run {
        string model_id PK
        timestamp init_time PK
        timestamp first_fetched
        string source_id FK
    }
    forecast_grid {
        string model_id PK
        timestamp init_time PK
        int lead_h PK
        timestamp valid_time
        int step_h
        int cell_id PK
        float t2m
        float td2m
        float rh2m
        float precip
        float u10
        float v10
        float tcc
        float ssrd
    }
    forecast_point {
        string model_id PK
        timestamp init_time PK
        timestamp fetched_at
        string site_id PK
        timestamp valid_time PK
        int lead_h
        string var_id PK
        float value
    }
    forecast_district {
        timestamp issued PK
        string site_id PK
        string model_id PK
        date date PK
        int lead_day
        float tmax
        float tmin
        float rh_min
        float hi_max_raw
        float bias
        float hi_max
        float precip
    }
    observation {
        string site_id PK
        timestamp time PK
        string var_id PK
        int period_h PK
        float value
        string source_id PK
    }
    forecast_hii {
        timestamp init_time PK
        string site_id PK
        int day PK
        int domain_km
        timestamp valid_start
        timestamp valid_end
        float low
        float high
        float mid
    }
    verification_pair {
        string obs_source PK
        string site_id PK
        timestamp valid_time PK
        string var_id PK
        string model_id PK
        string kind PK
        string lead PK
        float lead_h
        timestamp init_time PK
        string scheme PK
        float fc
        float ob
        bool ev_fc
        bool ev_ob
    }
    forecast_prevrun {
        string model_id PK
        string site_id PK
        timestamp valid_time PK
        int lead_day PK
        string var_id PK
        float value
    }
    observation_qc {
        string site_id PK
        timestamp time PK
        string var_id PK
        int period_h PK
        string source_id PK
        string flag PK
        float value
        float ref
        int n_ref
    }
    reanalysis_daily {
        string dataset_id PK
        int cell_id PK
        date date PK
        float t2m_mean
        float t2m_max
        float t2m_min
        float td2m_mean
        float precip
        float ssrd
        string channel
    }
    grid_cell ||--o{ forecast_grid : "cell_id"
    grid_cell ||--o{ reanalysis_daily : "cell_id"
    grid_cell ||--o{ site : "cell_id"
    model ||--o{ forecast_district : "model_id"
    model ||--o{ forecast_grid : "model_id"
    model ||--o{ forecast_point : "model_id"
    model ||--o{ forecast_prevrun : "model_id"
    model ||--o{ run : "model_id"
    model ||--o{ verification_pair : "model_id"
    run ||--o{ forecast_grid : "(model_id, init_time)"
    site ||--o{ forecast_district : "site_id"
    site ||--o{ forecast_hii : "site_id"
    site ||--o{ forecast_point : "site_id"
    site ||--o{ forecast_prevrun : "site_id"
    site ||--o{ observation : "site_id"
    site ||--o{ observation_qc : "site_id"
    site ||--o{ verification_pair : "site_id"
    source ||--o{ model : "source_id"
    source ||--o{ observation : "source_id"
    source ||--o{ observation_qc : "source_id"
    source ||--o{ reanalysis_daily : "dataset_id"
    source ||--o{ run : "source_id"
    source ||--o{ site : "source_id"
    variable ||--o{ forecast_point : "var_id"
    variable ||--o{ forecast_prevrun : "var_id"
    variable ||--o{ observation : "var_id"
    variable ||--o{ observation_qc : "var_id"
    variable ||--o{ verification_pair : "var_id"
```
<!-- ER_END -->

## 3. ข้อกำหนดของข้อมูล

- **เวลา** ทุกคอลัมน์เป็น UTC (ไม่มีเขตเวลา) · เวลาไทย = UTC + 7 ชม.
- **ค่าสะสม** (ฝน, รังสี): ค่าของช่วง (เวลา − `period_h` หรือ `step_h`, เวลา] — เช่น ฝน `period_h = 24` ที่ `time = 00:00 UTC` คือฝนสะสม 07:00–07:00 น. ตามนิยามรายวันของกรมอุตุนิยมวิทยา
- **รหัสจุด** `site_id = <เครือข่าย>:<รหัสเดิม>` เช่น `tmd:48455` (สถานีกรุงเทพมหานคร), `tw:1` (โทรมาตร ThaiWater), `bkkdist:1001` (จุดตัวแทนเขตพระนคร), `loc:<lat>_<lon>` (ตำแหน่งที่กำหนดใน config), `user:<lat>_<lon>` (รายงานผู้ใช้ ปัดพิกัด 0.01°)
- **รอบพยากรณ์** `init_time` มาจาก metadata ของผู้ให้บริการ ข้อมูลก่อน ~29 ก.ย. 2569 ไม่มี metadata จึงใช้เวลาที่ดึงแทน
- **พยากรณ์ ณ จุด** (`forecast_point`) เก็บเฉพาะค่าแรกที่ได้รับของแต่ละรอบ ค่าที่ดึงซ้ำในรอบเดียวกันไม่เพิ่มสารสนเทศ
- **พยากรณ์กริด** (`forecast_grid`) ดึงจากไฟล์ GRIB ของศูนย์พยากรณ์โดยตรง (ไม่ผ่าน Open-Meteo) ใช้เซลล์ที่ตรงกับจุดกริดเดิมของแบบจำลอง (ไม่ประมาณค่าในช่วง) ค่าสะสมแปลงเป็นค่าของแต่ละช่วงด้วยนิยามเดียวกันทุกแบบจำลอง
- **การแก้ไขข้อมูล** ไฟล์ที่เผยแพร่แล้วไม่ถูกแก้ไข ยกเว้นการรวมรายเดือน ซึ่งตัดแถวซ้ำตามคีย์หลักโดยเก็บแถวแรก

## 4. การใช้งาน

### Python (DuckDB)

```python
import wxdb                                    # ต้องอยู่ในโฟลเดอร์ repository หรือติดตั้ง requirements-db.txt
con = wxdb.connect()                           # view ทุกตาราง อ่านจาก URL โดยตรง
con.sql("SELECT network, count(*) FROM site GROUP BY 1").df()

# MAE ของอุณหภูมิ ณ สถานีอุตุนิยมวิทยา: พยากรณ์กริด ECMWF IFS ล่วงหน้า 24 ชม. เทียบค่าตรวจวัดราย 3 ชม.
con.sql("""
  SELECT s.province, avg(abs(f.t2m - o.value)) AS mae, count(*) AS n
  FROM observation o
  JOIN site s USING (site_id)
  JOIN forecast_grid f ON f.cell_id = s.cell_id AND f.valid_time = o.time
  WHERE o.var_id = 't2m' AND s.network = 'tmd' AND f.model_id = 'ecmwf_ifs' AND f.lead_h = 24
  GROUP BY 1 ORDER BY 2
""").df()

# จำกัดเดือนและเก็บไฟล์ไว้ในเครื่องเพื่อใช้ซ้ำแบบออฟไลน์
con = wxdb.connect(months=["2026-10"], cache_dir="~/wxdb_cache")
```

### DuckDB CLI / R / เครื่องมืออื่น

URL ของทุกไฟล์อยู่ใน [`manifest.json`](https://github.com/Navavit/burana/releases/download/db-catalog/manifest.json) (ฟิลด์ `files[].release` และ `files[].name`)

```sql
SELECT * FROM read_parquet('https://github.com/Navavit/burana/releases/download/db-catalog/site.parquet');
```

### คำสั่งดูแลระบบ

```bash
pip install -r requirements.txt -r requirements-db.txt
python -m wxdb status                          # สรุปจำนวนแถว ขนาด และช่วงเวลาของแต่ละตาราง
python -m wxdb grid --days 3                   # ดึงพยากรณ์กริดที่ยังขาด
python -m wxdb etl --archive archive --from 2026-10-01 --to 2026-10-05
python -m wxdb pack --month 2026-10
python scripts/build_db_docs.py                # สร้าง ER และพจนานุกรมข้อมูลในเอกสารนี้ใหม่จาก wxdb/schema.py
```

## 5. พจนานุกรมข้อมูล (data dictionary)

ส่วนนี้สร้างอัตโนมัติจาก [`wxdb/schema.py`](../wxdb/schema.py) และ [`wxdb/catalog.py`](../wxdb/catalog.py)

<!-- DICT_START -->
### ตารางมิติ (release `db-catalog`)

#### `source`

แหล่งข้อมูล (หน่วยงาน บริการ หรือชุดข้อมูล) พร้อมสัญญาอนุญาต  
คีย์หลัก: `source_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `source_id` | ข้อความ | รหัสแหล่งข้อมูล เช่น tmd, thaiwater, ecmwf_opendata |
| `name` | ข้อความ | ชื่อแหล่งข้อมูล |
| `agency` | ข้อความ | หน่วยงานผู้ผลิตข้อมูล |
| `kind` | ข้อความ | ประเภท: station_network | model_api | model_grib | model_image | reanalysis | satellite | crowd |
| `url` | ข้อความ | ที่อยู่บริการ |
| `license` | ข้อความ | สัญญาอนุญาต/เงื่อนไขการใช้ |
| `time_res` | ข้อความ | ความละเอียดเชิงเวลา |
| `notes` | ข้อความ | หมายเหตุ |

#### `model`

แบบจำลองพยากรณ์อากาศเชิงตัวเลข (NWP) แบบจำลองปัญญาประดิษฐ์ และระบบ ensemble  
คีย์หลัก: `model_id` · คีย์นอก: `source_id` → `source.source_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `model_id` | ข้อความ | รหัสแบบจำลอง เช่น ecmwf_ifs |
| `name` | ข้อความ | ชื่อแบบจำลอง เช่น ECMWF IFS |
| `agency` | ข้อความ | หน่วยงานผู้พัฒนา |
| `kind` | ข้อความ | det (deterministic) | ens (ensemble) | regional |
| `physics` | ข้อความ | Physics | AI/ML |
| `grid_km` | ทศนิยม 32 บิต | ระยะห่างกริดโดยประมาณ (กม.) |
| `members` | จำนวนเต็ม | จำนวนสมาชิก ensemble (det = 1) |
| `source_id` | ข้อความ | ช่องทางที่ระบบนี้ใช้ดึงข้อมูล |

#### `variable`

ตัวแปรอุตุนิยมวิทยา หน่วย และวิธีสรุปค่าเชิงเวลา (CF cell_methods)  
คีย์หลัก: `var_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `var_id` | ข้อความ | รหัสตัวแปร เช่น t2m, precip |
| `name_th` | ข้อความ | ชื่อภาษาไทย |
| `name_en` | ข้อความ | ชื่อภาษาอังกฤษ |
| `unit` | ข้อความ | หน่วย |
| `cell_method` | ข้อความ | point | sum | mean | max | min (ตลอดช่วง period_h) |
| `cf_name` | ข้อความ | CF standard name (ถ้ามี) |

#### `site`

จุดตรวจวัดหรือจุดพยากรณ์: สถานีอุตุนิยมวิทยา โทรมาตร จุดผู้ใช้ และจุดตัวแทนเขต  
คีย์หลัก: `site_id` · คีย์นอก: `source_id` → `source.source_id`, `cell_id` → `grid_cell.cell_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `site_id` | ข้อความ | รหัสจุด <เครือข่าย>:<รหัสเดิม> เช่น tmd:48455, tw:1, bkkdist:1001 |
| `network` | ข้อความ | เครือข่าย: tmd | tw | air4thai | ghcnh | user | bkkdist | bkksub | prov | loc |
| `native_id` | ข้อความ | รหัสจุดของหน่วยงานต้นทาง |
| `name` | ข้อความ | ชื่อจุด |
| `province` | ข้อความ | จังหวัด |
| `agency` | ข้อความ | หน่วยงานเจ้าของจุด |
| `lat` | ทศนิยม 64 บิต | ละติจูด (WGS84) |
| `lon` | ทศนิยม 64 บิต | ลองจิจูด (WGS84) |
| `elev_m` | ทศนิยม 32 บิต | ความสูงจากระดับทะเล (ม.) |
| `cell_id` | จำนวนเต็ม | เซลล์กริด th025 ที่ใกล้ที่สุด (เชื่อมค่าตรวจวัดกับพยากรณ์กริด) |
| `source_id` | ข้อความ | แหล่งข้อมูลของจุด |
| `first_seen` | เวลา (UTC) | เวลาที่พบในระบบครั้งแรก (UTC) |
| `last_seen` | เวลา (UTC) | เวลาที่พบในระบบล่าสุด (UTC) |

#### `grid_cell`

เซลล์ของกริด th025 (0.25°) ครอบคลุมประเทศไทยและแนวกันชน 0.25°  
คีย์หลัก: `cell_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `cell_id` | จำนวนเต็ม | row × 37 + col ในกรอบ 21°N–5°N, 97°E–106°E |
| `row` | จำนวนเต็ม | แถว (0 = 21°N) |
| `col` | จำนวนเต็ม | คอลัมน์ (0 = 97°E) |
| `lat` | ทศนิยม 32 บิต | ละติจูดจุดศูนย์กลาง |
| `lon` | ทศนิยม 32 บิต | ลองจิจูดจุดศูนย์กลาง |
| `in_thailand` | จริง/เท็จ | จุดศูนย์กลางอยู่ภายในประเทศไทย |
| `province_th` | ข้อความ | จังหวัด (หรือจังหวัดที่ใกล้ที่สุด) |
| `province_en` | ข้อความ | จังหวัด (อังกฤษ) |

#### `run`

รอบการประมวลผลของแบบจำลอง (forecast cycle) ที่ระบบได้รับ  
คีย์หลัก: `model_id, init_time` · คีย์นอก: `model_id` → `model.model_id`, `source_id` → `source.source_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `model_id` | ข้อความ | แบบจำลอง |
| `init_time` | เวลา (UTC) | เวลาเริ่มต้นของรอบ (UTC) |
| `first_fetched` | เวลา (UTC) | เวลาที่ระบบได้รับรอบนี้ครั้งแรก (UTC) — ใช้ประเมินความล่าช้าในการเผยแพร่ |
| `source_id` | ข้อความ | ช่องทางที่ได้รับ |

### ตารางข้อเท็จจริง (release `db-YYYY-MM`)

#### `forecast_grid`

พยากรณ์บนกริด th025 จากไฟล์ GRIB ของศูนย์พยากรณ์ (รอบ 00/12 UTC, ล่วงหน้า 0–168 ชม.)  
คีย์หลัก: `model_id, init_time, lead_h, cell_id` · คีย์นอก: `model_id` → `model.model_id`, `cell_id` → `grid_cell.cell_id`, `(model_id, init_time)` → `run.(model_id, init_time)`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `model_id` | ข้อความ | แบบจำลอง |
| `init_time` | เวลา (UTC) | เวลาเริ่มต้นของรอบ (UTC) |
| `lead_h` | จำนวนเต็ม | ระยะล่วงหน้า (ชม.) |
| `valid_time` | เวลา (UTC) | เวลาที่พยากรณ์ (UTC) = init_time + lead_h |
| `step_h` | จำนวนเต็ม | ช่วงสะสมของ precip และ ssrd (ชม.) — 3 หรือ 6 |
| `cell_id` | จำนวนเต็ม | เซลล์กริด |
| `t2m` | ทศนิยม 32 บิต | อุณหภูมิอากาศที่ 2 ม. (°C) |
| `td2m` | ทศนิยม 32 บิต | อุณหภูมิจุดน้ำค้างที่ 2 ม. (°C) |
| `rh2m` | ทศนิยม 32 บิต | ความชื้นสัมพัทธ์ที่ 2 ม. (%) |
| `precip` | ทศนิยม 32 บิต | ฝนสะสมในช่วง step_h ชม. ก่อน valid_time (มม.) |
| `u10` | ทศนิยม 32 บิต | ลมองค์ประกอบตะวันออก–ตะวันตกที่ 10 ม. (ม./วินาที) |
| `v10` | ทศนิยม 32 บิต | ลมองค์ประกอบเหนือ–ใต้ที่ 10 ม. (ม./วินาที) |
| `tcc` | ทศนิยม 32 บิต | เมฆปกคลุมทั้งหมด (%) |
| `ssrd` | ทศนิยม 32 บิต | รังสีคลื่นสั้นขาลงที่ผิวโลก เฉลี่ยในช่วง step_h (W/m²) |

#### `forecast_point`

พยากรณ์รายชั่วโมง ณ จุด จาก Open-Meteo / TMD WRF / Google (เก็บค่าแรกที่ได้รับของแต่ละรอบ)  
คีย์หลัก: `model_id, init_time, site_id, valid_time, var_id` · คีย์นอก: `model_id` → `model.model_id`, `site_id` → `site.site_id`, `var_id` → `variable.var_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `model_id` | ข้อความ | แบบจำลอง |
| `init_time` | เวลา (UTC) | เวลาเริ่มต้นของรอบ (UTC; ประมาณจาก metadata เมื่อแหล่งไม่ระบุ) |
| `fetched_at` | เวลา (UTC) | เวลาที่ดึงข้อมูล (UTC) |
| `site_id` | ข้อความ | จุด |
| `valid_time` | เวลา (UTC) | เวลาที่พยากรณ์ (UTC; สิ้นสุดช่วงสะสม) |
| `lead_h` | จำนวนเต็ม | ระยะล่วงหน้า (ชม.) |
| `var_id` | ข้อความ | ตัวแปร |
| `value` | ทศนิยม 32 บิต | ค่า (หน่วยตาม variable) |

#### `forecast_district`

พยากรณ์รายวันต่อแบบจำลองรายพื้นที่ (ออกวันละครั้งหลัง 07:00 น.): เขตของกรุงเทพมหานคร (ปรับแก้ความเอนเอียงของ HI) และ 77 จังหวัด (ไม่ปรับแก้)  
คีย์หลัก: `issued, site_id, model_id, date` · คีย์นอก: `model_id` → `model.model_id`, `site_id` → `site.site_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `issued` | เวลา (UTC) | เวลาออกพยากรณ์ (UTC) |
| `site_id` | ข้อความ | จุดตัวแทนพื้นที่ (bkksub:<รหัสแขวง>, bkkdist:<รหัสเขต> ถึง 2026-12 หรือ prov:<รหัส ISO 3166-2>) |
| `model_id` | ข้อความ | แบบจำลอง |
| `date` | วันที่ | วันที่ (เวลาไทย) |
| `lead_day` | จำนวนเต็ม | ระยะล่วงหน้า (วัน) |
| `tmax` | ทศนิยม 32 บิต | อุณหภูมิสูงสุด (°C) |
| `tmin` | ทศนิยม 32 บิต | อุณหภูมิต่ำสุด (°C) |
| `rh_min` | ทศนิยม 32 บิต | ความชื้นสัมพัทธ์ต่ำสุด (%) |
| `hi_max_raw` | ทศนิยม 32 บิต | ดัชนีความร้อนสูงสุดก่อนปรับแก้ (°C) |
| `bias` | ทศนิยม 32 บิต | ความเอนเอียงที่ใช้ปรับแก้ (°C) |
| `hi_max` | ทศนิยม 32 บิต | ดัชนีความร้อนสูงสุดหลังปรับแก้ (°C) · เฉพาะ bkkdist รุ่นเดิม |
| `precip` | ทศนิยม 32 บิต | ฝนรวมรายวัน (มม.) |

#### `observation`

ค่าตรวจวัดจากสถานีและรายงานของผู้ใช้  
คีย์หลัก: `site_id, time, var_id, period_h, source_id` · คีย์นอก: `site_id` → `site.site_id`, `var_id` → `variable.var_id`, `source_id` → `source.source_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `site_id` | ข้อความ | จุดตรวจวัด |
| `time` | เวลา (UTC) | เวลาตรวจวัด (UTC; สิ้นสุดช่วงสะสม) |
| `var_id` | ข้อความ | ตัวแปร |
| `period_h` | จำนวนเต็ม | ช่วงสะสม/สรุป (ชม.); 0 = ค่า ณ เวลา |
| `value` | ทศนิยม 32 บิต | ค่า |
| `source_id` | ข้อความ | แหล่ง/บริการที่ให้ค่า |

#### `forecast_hii`

พยากรณ์ฝนรายวัน HII WRF-ROMS (สสน.) อ่านจากภาพ: ช่วงฝนตามแถบสี  
คีย์หลัก: `init_time, site_id, day` · คีย์นอก: `site_id` → `site.site_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `init_time` | เวลา (UTC) | เวลาเริ่มต้นของรอบ (UTC) |
| `site_id` | ข้อความ | จุด |
| `day` | จำนวนเต็ม | วันล่วงหน้า (1 = 19:00–19:00 น. ถัดไป) |
| `domain_km` | จำนวนเต็ม | ความละเอียดโดเมน (กม.) |
| `valid_start` | เวลา (UTC) | ต้นช่วง (UTC) |
| `valid_end` | เวลา (UTC) | ปลายช่วง (UTC) |
| `low` | ทศนิยม 32 บิต | ขอบล่างของช่วงฝน (มม.) |
| `high` | ทศนิยม 32 บิต | ขอบบนของช่วงฝน (มม.) |
| `mid` | ทศนิยม 32 บิต | ค่ากลางของช่วงฝน (มม.) |

#### `verification_pair`

คู่ค่าพยากรณ์–ค่าตรวจวัดที่จับคู่แล้วตามเกณฑ์ WMO (ใช้คำนวณคะแนน MAE, RMSE, CSI, Brier ฯลฯ)  
คีย์หลัก: `obs_source, site_id, valid_time, var_id, model_id, kind, lead, init_time, scheme` · คีย์นอก: `site_id` → `site.site_id`, `var_id` → `variable.var_id`, `model_id` → `model.model_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `obs_source` | ข้อความ | ชุดค่าตรวจวัดที่ใช้: tmd3h | tmdday | tw24h | hii24h | user |
| `site_id` | ข้อความ | จุดตรวจวัด |
| `valid_time` | เวลา (UTC) | เวลาสิ้นสุดช่วงตรวจวัด (UTC) |
| `var_id` | ข้อความ | ตัวแปร |
| `model_id` | ข้อความ | แบบจำลอง |
| `kind` | ข้อความ | det | ens |
| `lead` | ข้อความ | ระยะล่วงหน้าที่รายงาน เช่น H24, D+1 |
| `lead_h` | ทศนิยม 32 บิต | ระยะล่วงหน้าจริง (ชม. จาก init_time ถึงกลางช่วง) |
| `init_time` | เวลา (UTC) | เวลาเริ่มต้นของรอบ (UTC) |
| `scheme` | ข้อความ | วิธีจับคู่ |
| `fc` | ทศนิยม 32 บิต | ค่าพยากรณ์ |
| `ob` | ทศนิยม 32 บิต | ค่าตรวจวัด |
| `ev_fc` | จริง/เท็จ | พยากรณ์ว่าเกิดเหตุการณ์ (ฝน ≥ เกณฑ์) |
| `ev_ob` | จริง/เท็จ | เกิดเหตุการณ์จริง |

#### `forecast_prevrun`

พยากรณ์ย้อนหลังรายชั่วโมง ณ สถานี จาก Open-Meteo Previous Runs: ค่าที่ทายไว้ล่วงหน้า N วัน (ใช้ศึกษาความถูกต้องย้อนหลังเมื่อยังไม่ได้เก็บรอบพยากรณ์จริง)  
คีย์หลัก: `model_id, site_id, valid_time, var_id, lead_day` · คีย์นอก: `model_id` → `model.model_id`, `site_id` → `site.site_id`, `var_id` → `variable.var_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `model_id` | ข้อความ | แบบจำลอง |
| `site_id` | ข้อความ | จุด |
| `valid_time` | เวลา (UTC) | เวลาที่พยากรณ์ (UTC; สิ้นสุดชั่วโมงสะสม) |
| `lead_day` | จำนวนเต็ม | N ของ previous_dayN: มาจากรอบที่ออกก่อนเวลาที่พยากรณ์ 24N–24N+23 ชม. โดยประมาณ |
| `var_id` | ข้อความ | ตัวแปร |
| `value` | ทศนิยม 32 บิต | ค่า (หน่วยตาม variable) |

#### `observation_qc`

ธงการควบคุมคุณภาพของค่าตรวจวัด (เฉพาะค่าที่ถูกตั้งธง) — ใช้คัดออกก่อนตรวจสอบความถูกต้อง  
คีย์หลัก: `site_id, time, var_id, period_h, source_id, flag` · คีย์นอก: `site_id` → `site.site_id`, `var_id` → `variable.var_id`, `source_id` → `source.source_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `site_id` | ข้อความ | จุด |
| `time` | เวลา (UTC) | เวลาสิ้นสุดช่วงตรวจวัด (UTC) |
| `var_id` | ข้อความ | ตัวแปร |
| `period_h` | จำนวนเต็ม | ช่วงสะสม (ชม.) |
| `source_id` | ข้อความ | แหล่งข้อมูลของค่าตรวจวัด |
| `flag` | ข้อความ | range | stuck | isolated_high | false_zero | spike | buddy |
| `value` | ทศนิยม 32 บิต | ค่าที่ถูกตั้งธง |
| `ref` | ทศนิยม 32 บิต | ค่าอ้างอิง (มัธยฐานของสถานีข้างเคียง · spike: ค่าเฉลี่ยก่อน-หลัง · buddy: ค่าที่คาดจากสถานีข้างเคียง) |
| `n_ref` | จำนวนเต็ม | จำนวนสถานีข้างเคียงที่ใช้ |

#### `reanalysis_daily`

ข้อมูลย้อนหลังเชิงกริดรายวัน (วัน UTC) ณ จุดศูนย์กลางเซลล์ th025: ERA5-Land, CHIRPS, IMERG และ GSMaP ตั้งแต่ปี 2000  
คีย์หลัก: `dataset_id, cell_id, date` · คีย์นอก: `dataset_id` → `source.source_id`, `cell_id` → `grid_cell.cell_id`

| คอลัมน์ | ชนิด | คำอธิบาย |
|---|---|---|
| `dataset_id` | ข้อความ | ชุดข้อมูล: era5_land | chirps | imerg | gsmap |
| `cell_id` | จำนวนเต็ม | เซลล์กริด th025 |
| `date` | วันที่ | วันที่ (UTC 00–24) |
| `t2m_mean` | ทศนิยม 32 บิต | อุณหภูมิเฉลี่ยรายวัน (°C) |
| `t2m_max` | ทศนิยม 32 บิต | อุณหภูมิสูงสุด (°C) |
| `t2m_min` | ทศนิยม 32 บิต | อุณหภูมิต่ำสุด (°C) |
| `td2m_mean` | ทศนิยม 32 บิต | จุดน้ำค้างเฉลี่ย (°C) |
| `precip` | ทศนิยม 32 บิต | ฝนรวมรายวัน (มม.) |
| `ssrd` | ทศนิยม 32 บิต | รังสีคลื่นสั้นขาลงรวมรายวัน (MJ/m²) |
| `channel` | ข้อความ | ช่องทางที่ดึง: gee | openmeteo | chc |

### รหัสตัวแปร (`variable`)

| var_id | ชื่อ | หน่วย | วิธีสรุปค่า |
|---|---|---|---|
| `t2m` | อุณหภูมิอากาศ 2 ม. | °C | point |
| `td2m` | อุณหภูมิจุดน้ำค้าง 2 ม. | °C | point |
| `rh2m` | ความชื้นสัมพัทธ์ 2 ม. | % | point |
| `tmax` | อุณหภูมิสูงสุด | °C | max |
| `tmin` | อุณหภูมิต่ำสุด | °C | min |
| `precip` | ปริมาณฝน | มม. | sum |
| `precip_prob` | ความน่าจะเป็นฝน (สัดส่วนสมาชิก ensemble ที่ฝน ≥ เกณฑ์) | % | point |
| `rain_flag` | มีฝน (รายงานผู้ใช้) | 0/1 | point |
| `wind_speed` | ความเร็วลม 10 ม. | ม./วินาที | point |
| `wind_dir` | ทิศทางลม 10 ม. | องศา | point |
| `wind_gust` | ลมกระโชก | ม./วินาที | max |
| `u10` | ลมองค์ประกอบตะวันออก 10 ม. | ม./วินาที | point |
| `v10` | ลมองค์ประกอบเหนือ 10 ม. | ม./วินาที | point |
| `pres` | ความกดอากาศที่ระดับสถานี | hPa | point |
| `mslp` | ความกดอากาศระดับน้ำทะเล | hPa | point |
| `visibility` | ทัศนวิสัย | กม. | point |
| `tcc` | เมฆปกคลุมทั้งหมด | % | point |
| `ssrd` | รังสีคลื่นสั้นขาลงที่ผิวโลก | W/m² | mean |
| `pm25` | ฝุ่นละอองขนาดไม่เกิน 2.5 ไมครอน | µg/m³ | mean |
| `pm10` | ฝุ่นละอองขนาดไม่เกิน 10 ไมครอน | µg/m³ | mean |
| `o3` | โอโซน | ppb | mean |
| `co` | คาร์บอนมอนอกไซด์ | ppm | mean |
| `no2` | ไนโตรเจนไดออกไซด์ | ppb | mean |
| `so2` | ซัลเฟอร์ไดออกไซด์ | ppb | mean |
| `aqi` | ดัชนีคุณภาพอากาศ (AQI ของประเทศไทย) |  | point |

### แหล่งข้อมูล (`source`)

| source_id | แหล่งข้อมูล | หน่วยงาน | ประเภท | สัญญาอนุญาต |
|---|---|---|---|---|
| `tmd` | [TMD Weather3Hours / WeatherToday](https://data.tmd.go.th/api/) | กรมอุตุนิยมวิทยา | station_network | TMD Open Data |
| `thaiwater` | [ThaiWater (คลังข้อมูลน้ำแห่งชาติ)](https://www.thaiwater.net/) | สถาบันสารสนเทศทรัพยากรน้ำ (สสน.) | station_network | เปิดเผยตามเงื่อนไขของ สสน. |
| `air4thai` | [Air4Thai](http://air4thai.pcd.go.th/) | กรมควบคุมมลพิษ | station_network | เปิดเผย |
| `noaa_ghcnh` | [NOAA Global Historical Climatology Network – hourly (GHCNh)](https://www.ncei.noaa.gov/products/global-historical-climatology-network-hourly) | NOAA NCEI | station_network | สาธารณสมบัติ (US Gov) |
| `pfal_sis_ku` | เซนเซอร์ภายนอกอาคาร PFAL SIS KU (มก. บางเขน) | PFAL SIS KU (เซนเซอร์ของผู้ใช้) | private_sensor | ใช้ภายในโครงการ (ได้รับอนุญาตจากเจ้าของเซนเซอร์) |
| `iem_metar` | [METAR สนามบินในประเทศไทย (Iowa Environmental Mesonet)](https://mesonet.agron.iastate.edu/request/download.phtml?network=TH__ASOS) | Iowa State University (จากรายงานของ บวท./กรมอุตุนิยมวิทยา) | station_network | เปิดเผย (อ้างอิง IEM) |
| `noaa_gsod` | [NOAA Global Surface Summary of the Day (GSOD)](https://www.ncei.noaa.gov/access/metadata/landing-page/bin/iso?id=gov.noaa.ncdc:C00516) | NOAA NCEI | station_network | สาธารณสมบัติ (US Gov) |
| `user` | รายงานฝนจากผู้ใช้ | ผู้ใช้ระบบ (GitHub Issues) | crowd | CC BY 4.0 |
| `openmeteo` | [Open-Meteo Forecast / Ensemble API](https://open-meteo.com/) | Open-Meteo (รวบรวมจากศูนย์พยากรณ์) | model_api | CC BY 4.0 (ใช้งานไม่เชิงพาณิชย์ ≤ 10,000 คำขอ/วัน) |
| `tmd_nwp` | [TMD NWP API (WRF)](https://data.tmd.go.th/nwpapi/) | กรมอุตุนิยมวิทยา | model_api | TMD Open Data |
| `google_weather` | [Google Weather API](https://developers.google.com/maps/documentation/weather) | Google Maps Platform | model_api | ตามเงื่อนไข Google (โควตาฟรี) |
| `hii_image` | [ThaiWater ภาพพยากรณ์ฝน WRF-ROMS](https://www.thaiwater.net/weather) | สสน. | model_image | เปิดเผย |
| `ecmwf_opendata` | [ECMWF Open Data](https://data.ecmwf.int/forecasts/) | ECMWF | model_grib | CC BY 4.0 |
| `noaa_mlwp` | [AI Weather Prediction reforecasts (AWS Open Data: noaa-oar-mlwp-data)](https://registry.opendata.aws/aiwp/) | NOAA GSL / CIRA | model_netcdf | สาธารณสมบัติ (US Gov) |
| `noaa_nomads` | [NOAA NOMADS GRIB filter](https://nomads.ncep.noaa.gov/) | NOAA NCEP | model_grib | สาธารณสมบัติ (US Gov) |
| `era5_land` | [ERA5-Land](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-land) | ECMWF / Copernicus Climate Change Service | reanalysis | Copernicus licence (อ้างอิงแหล่งที่มา) |
| `chirps` | [CHIRPS v2.0](https://www.chc.ucsb.edu/data/chirps) | UCSB Climate Hazards Center | satellite | CC BY 4.0 |
| `imerg` | [NASA GPM IMERG V07 Final](https://gpm.nasa.gov/data/imerg) | NASA Goddard Space Flight Center | satellite | สาธารณสมบัติ (NASA) |
| `gsmap` | [JAXA GSMaP (v8 operational / v6 reanalysis)](https://sharaku.eorc.jaxa.jp/GSMaP/) | JAXA Earth Observation Research Center | satellite | ใช้ได้โดยอ้างอิงแหล่งที่มา (JAXA) |
| `heatsafe` | พยากรณ์ความร้อนรายเขต กทม. รุ่นเดิม (bkkdist) | BURANA | model_api | CC BY 4.0 |
<!-- DICT_END -->

## 6. ข้อจำกัดและแผนการพัฒนา

- **API ของกรมอุตุนิยมวิทยาให้เฉพาะค่าล่าสุด** ค่าตรวจวัดราย 3 ชม. ที่รอบเก็บข้อมูลพลาด (เช่น GitHub Actions ล่าช้าเกิน 3 ชม.) จะดึงย้อนหลังไม่ได้
- **ความซ้ำซ้อนระหว่างแหล่ง** สถานีของกรมอุตุนิยมวิทยามีค่าทั้งจาก API ของกรม (`tmd`, ตั้งแต่ 27 ก.ย. 2569) NOAA GHCNh (`noaa_ghcnh`, 2000–ปัจจุบัน) และ NOAA GSOD (`noaa_gsod`, รายวัน 2000–ส.ค. 2025) ค่าจาก API ของกรมกับ GHCNh ในช่วงที่ซ้อนกันตรงกัน ~99% (อุณหภูมิต่างเฉลี่ย 0.01 °C) ทุกชุดเก็บไว้ตามแหล่งที่มา view `observation_best` ใน `wxdb.connect()` เลือกค่าเดียวต่อจุด–เวลา–ตัวแปร (หน่วยงานไทย > GHCNh > GSOD) · แบบจำลอง ECMWF IFS/AIFS และ GFS มีทั้งค่า ณ จุด (`forecast_point`, ผ่าน Open-Meteo ซึ่งประมาณค่าจากกริดความละเอียดสูงกว่า) และบนกริด 0.25° (`forecast_grid`, จากไฟล์ GRIB) ซึ่งเป็นผลิตภัณฑ์ต่างกัน ไม่ใช่ข้อมูลซ้ำ
- **ความซ้ำซ้อนข้ามไฟล์** รอบพยากรณ์หนึ่งรอบปรากฏในไฟล์รายวันหลายไฟล์ระหว่างเดือน งาน `pack --current` รวมไฟล์ของเดือนปัจจุบันทุกวันและตัดแถวซ้ำตามคีย์หลัก
- **คลังระยะสั้นกับคลังระยะยาว** branch `data` เป็นสำเนาชั่วคราว (ลบ `runs/` เมื่อเกิน 35 วันและแปลงแล้ว) ส่วน release `local-archive-*` เป็นไฟล์ดิบจากเครื่องผู้ดูแล (ไม่อยู่ใน manifest และไม่ถูกอ่านโดย `wxdb.connect()`)
- **ค่าตรวจวัดย้อนหลัง** ใช้ NOAA GHCNh ซึ่ง NOAA ใช้แทน ISD/GSOD (หยุดปรับปรุง ส.ค. 2568) ค่าของสถานีเดียวกันอาจมีทั้งจาก `tmd` (API ของกรมอุตุนิยมวิทยา) และ `noaa_ghcnh` ในเวลาเดียวกัน ควรเลือก `source_id` ให้ชัดเจนเมื่อวิเคราะห์ · สถานีที่ไม่มีรหัส WMO ใช้ `site_id = ghcnh:<ID>`
- **GSOD รวมกับสถานีของกรมอุตุนิยมวิทยา** รหัส USAF `48xxx0` + WBAN `99999` ตรงกับรหัส WMO `48xxx` จึงบันทึกเป็น `site_id = tmd:<WMO>` จุดเดียวกับค่ารายวันจาก API ของกรม (`tmdday`) ทำให้ได้อนุกรมรายวันต่อเนื่อง 2000–ปัจจุบัน (ช่วง ก.ย. 2025 – ก.ย. 2026 ใช้ GHCNh แทน) · วัน GSOD (00–24 UTC) = 07:00–07:00 น. ตรงกับวันอุตุนิยมวิทยาของไทย · ฝนรายวันที่ไม่มีรายงาน (flag I) ถือเป็น 0 มม. (ตรวจกับ CHIRPS ปี 2024: วัน flag I มีฝน > 5 มม. ใน CHIRPS เพียง 5.6%)
- **ERA5-Land/CHIRPS** เป็นค่าของเซลล์ต้นทาง (0.1° และ 0.05°) ที่ครอบจุดศูนย์กลางเซลล์ th025 ไม่ใช่ค่าเฉลี่ยทั้งเซลล์ 0.25° · เซลล์เหนือทะเลไม่มีค่า ERA5-Land · ค่ารายเดือนจาก Open-Meteo ใช้ฝนและรังสีของ ERA5 (ERA5-Land ใช้ฝนและรังสีของ ERA5 เป็นข้อมูลขับเคลื่อน) ค่าจาก GEE (ช่วงย้อนหลัง) มีลำดับความสำคัญสูงกว่าเมื่อมีทั้งสองช่องทาง (คอลัมน์ `channel`)
- **Air4Thai** ช่วงเฉลี่ยตามนิยามดัชนีคุณภาพอากาศของกรมควบคุมมลพิษ: PM2.5/PM10 24 ชม., O3/CO 8 ชม., NO2/SO2 1 ชม. (`period_h`) · เก็บตั้งแต่ 18 ต.ค. 2569
- **พยากรณ์ ณ สถานีอุตุนิยมวิทยา** เก็บโดยรอบรายชั่วโมงทุก 3 ชม. (จุดตรวจทั่วประเทศ) · คำสั่ง `wxdb points` เก็บเฉพาะชั่วโมงตั้งแต่เวลาที่ดึง เนื่องจาก Open-Meteo เติมชั่วโมงก่อนหน้าด้วยผลของรอบก่อน
- รายละเอียดแหล่งข้อมูล ความถี่ที่ต้นทางปรับปรุง และความล่าช้าของแต่ละชุด ดูที่หน้า [ข้อมูลและแหล่งที่มา](https://navavit.github.io/burana/data.html)
- **สัญญาอนุญาต** ข้อมูลแต่ละแหล่งอยู่ภายใต้เงื่อนไขของผู้ผลิต (ตาราง `source`) — การเผยแพร่ต่อควรอ้างอิงแหล่งที่มาตามนั้น
