"""แค็ตตาล็อกข้อมูล (หน้า data.html) → site/data/catalog.json

รายละเอียดของทุกชุดข้อมูลในระบบ: แหล่งที่มา หน่วยงาน สัญญาอนุญาต ตัวแปรและหน่วย ความครอบคลุมเชิงพื้นที่
ความละเอียดเชิงเวลาของต้นทาง รอบการปรับปรุงของระบบ ความล่าช้า ช่วงเวลาที่มีข้อมูล ที่จัดเก็บ และข้อจำกัด
ค่าสถิติ (จำนวนสถานี เวลาล่าสุด ช่วงเวลา ขนาดฐานข้อมูล) คำนวณใหม่ทุกรอบจากคลังรายชั่วโมงและ manifest ของฐานข้อมูล
"""
import json
import os
import time
from pathlib import Path

import pandas as pd

import weather_core as core

RES = core.ROOT / "resources"
GHCNH_CACHE_DAYS = 7

# ---------------------------------------------------------------------------- นิยามชุดข้อมูล
# group: obs = ค่าตรวจวัด · fc = ผลพยากรณ์ · hist = ข้อมูลย้อนหลัง · derived = ผลการประมวลผล · ref = ข้อมูลอ้างอิง
# live: คีย์ของสถิติที่คำนวณจากข้อมูลจริง (ดู live_stats)
DATASETS = [
    {"id": "tmd3h", "group": "obs", "name": "รายงานตรวจอากาศผิวพื้นราย 3 ชั่วโมง (Weather3Hours)",
     "provider": "กรมอุตุนิยมวิทยา", "url": "https://data.tmd.go.th/api/index1.php", "license": "TMD Open Data",
     "variables": "อุณหภูมิอากาศ, ความชื้นสัมพัทธ์, จุดน้ำค้าง (°C, %), ฝนสะสม 3 และ 24 ชม. (มม.), ทิศและความเร็วลม (กม./ชม. → ม./วินาที), ความกดอากาศระดับน้ำทะเล (hPa), ทัศนวิสัย (กม.)",
     "spatial": "สถานีตรวจอากาศผิวพื้น (synoptic) ทั่วประเทศ", "native": "ราย 3 ชม. (01, 04, 07, …, 22 น.)",
     "update": "ดึงทุกชั่วโมง (API ให้เฉพาะรายงานล่าสุด ระบบสะสมเอง)", "latency": "~1–3 ชม.",
     "storage": "branch data: obs/tmd3h/ · ฐานข้อมูล: observation (source_id = tmd)",
     "use": "ค่าอ้างอิงการตรวจสอบอุณหภูมิและฝนราย 3 ชม. ทั่วประเทศ · แผนที่ค่าปัจจุบัน",
     "limits": "รายงานที่ระบบไม่ได้ดึงภายในรอบ 3 ชม. (เช่น GitHub Actions ล่าช้า) ไม่สามารถดึงย้อนหลังได้", "live": "tmd3h"},
    {"id": "tmdday", "group": "obs", "name": "สรุปอากาศรายวันเวลา 07:00 น. (WeatherToday)",
     "provider": "กรมอุตุนิยมวิทยา", "url": "https://data.tmd.go.th/api/index1.php", "license": "TMD Open Data",
     "variables": "ฝนสะสม 24 ชม. 07:00–07:00 น. (มม.), อุณหภูมิสูงสุดและต่ำสุดของ 24 ชม. ที่ผ่านมา (°C)",
     "spatial": "สถานีตรวจอากาศผิวพื้นทั่วประเทศ", "native": "รายวัน (สรุปเวลา 07:00 น.)",
     "update": "ดึงทุกชั่วโมง เก็บค่าใหม่วันละครั้ง", "latency": "~1–2 ชม. หลัง 07:00 น.",
     "storage": "branch data: obs/tmdday/ · ฐานข้อมูล: observation (period_h = 24)",
     "use": "การตรวจสอบฝนรายวันและอุณหภูมิสูงสุด/ต่ำสุดทั่วประเทศ (ร่วมกับ Open-Meteo Previous Runs)", "limits": "", "live": "tmdday"},
    {"id": "twday", "group": "obs", "name": "ฝนรายวันจากโทรมาตรทุกเครื่อง (ThaiWater)",
     "provider": "สถาบันสารสนเทศทรัพยากรน้ำ (สสน.) รวบรวมจากหลายหน่วยงาน", "url": "https://www.thaiwater.net/", "license": "เปิดเผยตามเงื่อนไขของ สสน.",
     "variables": "ฝนสะสม 24 ชม. 07:00–07:00 น. (มม.)",
     "spatial": "สถานีโทรมาตรทั่วประเทศ (สสน., กรมชลประทาน, กรมทรัพยากรน้ำ, กรมอุตุนิยมวิทยา ฯลฯ)", "native": "รายวัน",
     "update": "วันละครั้ง (เก็บค่าของเมื่อวาน)", "latency": "~1 วัน",
     "storage": "branch data: obs/twday/ · ฐานข้อมูล: observation (source_id = thaiwater, period_h = 24)",
     "use": "การตรวจสอบฝนรายวันที่โทรมาตรทุกเครื่อง แยกเขตเมือง/ชานเมือง/ชนบท",
     "limits": "ค่าผิดปกติ (< 0 หรือ ≥ 1,000 มม.) ถูกตัดออก · ตั้งธงคุณภาพรายวันด้วยการเทียบสถานีข้างเคียง (ตาราง observation_qc: range, stuck, isolated_high, false_zero)", "live": "twday"},
    {"id": "tw_check", "group": "obs", "name": "ฝนรายชั่วโมงและสะสม 24 ชม. ณ โทรมาตรจุดตรวจ (ThaiWater)",
     "provider": "สถาบันสารสนเทศทรัพยากรน้ำ (สสน.)", "url": "https://www.thaiwater.net/", "license": "เปิดเผยตามเงื่อนไขของ สสน.",
     "variables": "ฝนรายชั่วโมง (มม.), ฝนสะสม 24 ชม. ล่าสุด (มม.)",
     "spatial": "โทรมาตรที่เลือกเป็นจุดตรวจของตำแหน่งที่กำหนด (เขตเมืองกรุงเทพมหานครและปริมณฑล ความหนาแน่นประชากร ≥ 1,500 คน/ตร.กม., พระนครศรีอยุธยา)",
     "native": "รายชั่วโมง", "update": "ทุกชั่วโมง (ThaiWater เก็บย้อนหลังเพียง ~36 ชม.)", "latency": "< 1 ชม.",
     "storage": "branch data: obs/tw1h/, obs/thaiwater/ · ฐานข้อมูล: observation (period_h = 1, 24)",
     "use": "การตรวจสอบฝนราย 3 ชม. และมุมมองผู้ใช้งานในเขตเมือง", "limits": "เครื่องที่หยุดรายงานเกิน 24 ชม. ถูกแทนด้วยเครื่องใกล้เคียง", "live": "tw_check"},
    {"id": "air4thai", "group": "obs", "name": "คุณภาพอากาศ (Air4Thai)",
     "provider": "กรมควบคุมมลพิษ", "url": "http://air4thai.pcd.go.th/", "license": "เปิดเผย",
     "variables": "PM2.5 และ PM10 (µg/m³, เฉลี่ย 24 ชม.), O₃ (ppb, 8 ชม.), CO (ppm, 8 ชม.), NO₂ และ SO₂ (ppb, 1 ชม.), ดัชนีคุณภาพอากาศ (AQI)",
     "spatial": "สถานีตรวจวัดคุณภาพอากาศทั่วประเทศ (สถานีภาคพื้นและสถานีเคลื่อนที่)", "native": "รายชั่วโมง",
     "update": "ทุกชั่วโมง (API ให้เฉพาะค่าล่าสุด)", "latency": "~1–2 ชม.",
     "storage": "branch data: obs/air4thai/ · ฐานข้อมูล: observation (source_id = air4thai)",
     "use": "ค่าปัจจุบันบนหน้าเว็บ · ฐานข้อมูลระยะยาวด้านคุณภาพอากาศ",
     "limits": "บางสถานีไม่มีครบทุกพารามิเตอร์ · สถานีที่หยุดทำงานยังส่งรายงานล่าสุดเดิม (เก็บตามเวลาที่วัดจริง)", "live": "air4thai"},
    {"id": "user", "group": "obs", "name": "รายงานฝนจากผู้ใช้",
     "provider": "ผู้ใช้ระบบผ่าน GitHub Issues", "url": "", "license": "CC BY 4.0",
     "variables": "มีฝน/ไม่มีฝน, ปริมาณฝนโดยประมาณ (มม., ถ้าระบุ)", "spatial": "ตามตำแหน่งที่ผู้ใช้รายงาน",
     "native": "ตามเหตุการณ์", "update": "ทันทีที่สร้าง issue (observe.yml)", "latency": "< 5 นาที",
     "storage": "branch data: observations/ · ฐานข้อมูล: observation (var_id = rain_flag)",
     "use": "การตรวจสอบพยากรณ์ฝนเชิงเหตุการณ์", "limits": "รับเฉพาะบัญชีเจ้าของ repository · พิกัดในฐานข้อมูลปัดเป็น 0.01°", "live": "user"},
    {"id": "sensor_pfal", "group": "obs", "name": "เซนเซอร์ภายนอกอาคาร PFAL SIS KU (มก. บางเขน)",
     "provider": "PFAL SIS KU (เซนเซอร์ของผู้ใช้ ผ่านแพลตฟอร์ม ThingsBoard)", "url": "", "license": "ใช้ภายในโครงการ (ได้รับอนุญาตจากเจ้าของเซนเซอร์)",
     "variables": "อุณหภูมิอากาศ (°C), ความชื้นสัมพัทธ์ (%)", "spatial": "1 จุด หน้าอาคาร PFAL มหาวิทยาลัยเกษตรศาสตร์ บางเขน (13.847, 100.570)",
     "native": "ทุก ~5 นาที", "update": "วันละ 2 รอบ (database.yml) ย้อนหลัง 7 วัน (เติมช่วงที่เซิร์ฟเวอร์เซนเซอร์ล่ม) · ค่าล่าสุดบนแผนที่ทุกชั่วโมง", "latency": "< 1 วัน",
     "storage": "ฐานข้อมูล: observation (site_id = sensor:pfal_sis_ku, source_id = pfal_sis_ku)",
     "use": "ค่าตรวจวัดเสริมในเขตเมืองตอนเหนือของกรุงเทพมหานคร · ภูมิอากาศจุลภาค",
     "limits": "ไม่ใช่สถานีมาตรฐาน WMO · ช่วง 08:00–13:00 น. สูงกว่าสถานีอ้างอิง ~1–2 °C (อาจโดนแดดตอนเช้า) · ส.ค.–ก.ย. 2569 รายงานห่าง และขาด 4–25 ต.ค. 2569",
     "live": "sensor_pfal"},
    {"id": "metar", "group": "obs", "name": "รายงาน METAR ของสนามบิน (IEM)",
     "provider": "Iowa Environmental Mesonet (จากรายงานของ บวท./กรมอุตุนิยมวิทยา)", "url": "https://mesonet.agron.iastate.edu/request/download.phtml?network=TH__ASOS",
     "license": "เปิดเผย (อ้างอิง IEM)", "variables": "อุณหภูมิ, จุดน้ำค้าง, ความชื้นสัมพัทธ์, ลมและลมกระโชก, ทัศนวิสัย",
     "spatial": "39 สนามบินทั่วประเทศ", "native": "รายชั่วโมง (เก็บรายงานนาที :00)", "update": "รายเดือน (ปีปัจจุบัน)", "latency": "~1 ชม. ที่ต้นทาง",
     "storage": "ฐานข้อมูล: release db-history → observation__metar_<ปี>.parquet (site_id = metar:<ICAO>)",
     "use": "อนุกรมรายชั่วโมงของสนามบิน 2000–ปัจจุบัน · ทดสอบพยากรณ์ความร้อนที่ดอนเมือง/สุวรรณภูมิ",
     "limits": "เครือข่ายเปลี่ยนตามปี (26–37 สนามบิน) · พิกัดสุวรรณภูมิของ IEM ผิด แก้ด้วยพิกัดจริง", "live": "metar"},
    {"id": "ghcnh", "group": "hist", "name": "ค่าตรวจวัดรายชั่วโมงย้อนหลัง NOAA GHCNh",
     "provider": "NOAA National Centers for Environmental Information", "url": "https://www.ncei.noaa.gov/products/global-historical-climatology-network-hourly",
     "license": "สาธารณสมบัติ (U.S. Government)",
     "variables": "อุณหภูมิ, จุดน้ำค้าง, ความชื้นสัมพัทธ์, ความกดอากาศระดับน้ำทะเล, ทิศ/ความเร็ว/ลมกระโชก, ทัศนวิสัย, ฝนสะสม 1/3/6/12/24 ชม.",
     "spatial": "สถานี synoptic และ METAR ในประเทศไทย", "native": "รายชั่วโมง (บางสถานีราย 3 ชม.)",
     "update": "รายเดือน (วันที่ 3) แทนที่ไฟล์ของปีปัจจุบัน", "latency": "~3 วัน",
     "storage": "ฐานข้อมูล: release db-history → observation__ghcnh_<ปี>.parquet (source_id = noaa_ghcnh)",
     "use": "อนุกรมเวลาต่อเนื่อง 2543–ปัจจุบัน สำหรับภูมิอากาศวิทยา การทดสอบย้อนหลัง และการปรับแก้ความเอนเอียง",
     "limits": "ใช้เฉพาะค่าที่ผ่านการควบคุมคุณภาพ · NOAA ใช้ GHCNh แทน ISD/GSOD ซึ่งหยุดปรับปรุง ส.ค. 2568 · ปี 2543 มี 46 สถานี (เพิ่มเป็น ~160 สถานีในปัจจุบัน)", "live": "ghcnh"},
    {"id": "twhist", "group": "hist", "name": "ค่าตรวจวัดย้อนหลังจากคลังข้อมูลน้ำแห่งชาติ ThaiWater",
     "provider": "สถาบันสารสนเทศทรัพยากรน้ำ (สสน.)", "url": "https://www.thaiwater.net/", "license": "เปิดเผยตามเงื่อนไขของ สสน.",
     "variables": "ฝนรายวัน (07:00–07:00 น.) ทุกเครื่องวัด · อุณหภูมิ ความชื้นสัมพัทธ์ ความกดอากาศรายชั่วโมง (สสน. ฝนหลวง กรมอุตุฯ)",
     "spatial": "โทรมาตรทุกหน่วยงาน 4,264 เครื่องที่มีข้อมูล (อุณหภูมิ/ความชื้น 1,623 เครื่อง · ความกดอากาศ 1,617 เครื่อง) · จุดเดียวกับโทรมาตรที่เก็บรายวัน (tw:<id>)",
     "native": "รายวันและรายชั่วโมง (กรมอุตุฯ ราย 3 ชม.)",
     "update": "วันละ 2 รอบ ทีละเดือนจนครบ แล้วเดือนละครั้ง", "latency": "เดือนล่าสุดที่ครบ",
     "storage": "ฐานข้อมูล: release db-history → observation__thaiwater_<YYYY-MM>.parquet (source_id = thaiwater_hist)",
     "use": "อุณหภูมิ ความชื้น ความกดอากาศรายชั่วโมงตั้งแต่ ก.ค. 2555 · ฝนรายวันตั้งแต่ พ.ค. 2557 (ครบทุกหน่วยงานตั้งแต่ 2558) · รวม ~233 ล้านค่า · อุณหภูมิอากาศหนาแน่นในเมือง · ฝนรายวันของทุกหน่วยงานสำหรับช่วงที่ GSOD หยุดปรับปรุง",
     "limits": "มีเฉพาะเครื่องที่ยังรายงานอยู่ · ความกดอากาศเป็นค่าที่ระดับสถานี (ไม่ได้ปรับเป็นระดับน้ำทะเล สถานีบนดอยต่ำถึง ~840 hPa) · ค่า “ไม่มีข้อมูล” (999999) ถูกตัดออก · ตั้งธงคุณภาพในตาราง observation_qc (ฝน: range, stuck, isolated_high, false_zero · รายชั่วโมง: range, spike, stuck, buddy) ไม่ลบค่า", "live": "twhist"},
    {"id": "gsod", "group": "hist", "name": "ค่าสรุปรายวันย้อนหลัง NOAA GSOD (สถานีกรมอุตุนิยมวิทยา)",
     "provider": "NOAA National Centers for Environmental Information", "url": "https://www.ncei.noaa.gov/access/metadata/landing-page/bin/iso?id=gov.noaa.ncdc:C00516",
     "license": "สาธารณสมบัติ (U.S. Government)",
     "variables": "อุณหภูมิเฉลี่ย/สูงสุด/ต่ำสุด, จุดน้ำค้างเฉลี่ย, ความกดอากาศระดับน้ำทะเล, ความเร็วลมเฉลี่ย, ลมกระโชก, ทัศนวิสัย, ฝน 24 ชม.",
     "spatial": "สถานี synoptic ของกรมอุตุนิยมวิทยา (บันทึกในจุดเดียวกับสถานีของกรม: tmd:<WMO>)", "native": "รายวัน (07:00–07:00 น.)",
     "update": "ไม่ปรับปรุงแล้ว (ดึงครั้งเดียว)", "latency": "หยุดปรับปรุง ส.ค. 2568",
     "storage": "ฐานข้อมูล: release db-history → observation__gsod_<ปี>.parquet (source_id = noaa_gsod)",
     "use": "ต่ออนุกรมรายวันของสถานีกรมอุตุนิยมวิทยาย้อนหลังถึง 2543 (มีสถานีมากกว่า GHCNh ในช่วงแรก)",
     "limits": "ฝนรายวัน: วันที่ไม่มีรายงานฝน (flag I) ถือเป็น 0 มม. ตามการตรวจกับ CHIRPS · ค่าเฉลี่ยต้องมาจาก ≥ 4 การตรวจวัด", "live": "gsod"},
    {"id": "era5land", "group": "hist", "name": "ERA5-Land รายวัน",
     "provider": "ECMWF / Copernicus Climate Change Service", "url": "https://cds.climate.copernicus.eu/datasets/reanalysis-era5-land",
     "license": "Copernicus licence (อ้างอิงแหล่งที่มา)",
     "variables": "อุณหภูมิเฉลี่ย/สูงสุด/ต่ำสุด (°C), จุดน้ำค้างเฉลี่ย (°C), ฝนรวม (มม.), รังสีคลื่นสั้นขาลงรวม (MJ/m²)",
     "spatial": "ค่า ณ จุดศูนย์กลางเซลล์กริด th025 (ความละเอียดต้นทาง 0.1°)", "native": "รายวัน (วัน UTC)",
     "update": "รายเดือน: 3 เดือนล่าสุด (Open-Meteo) · ย้อนหลังผ่าน Google Earth Engine", "latency": "~5–7 วัน",
     "storage": "ฐานข้อมูล: release db-history → reanalysis_daily (dataset_id = era5_land)",
     "use": "ภูมิอากาศวิทยาเชิงพื้นที่ ค่าปกติ และข้อมูลเสริมในพื้นที่ที่ไม่มีสถานี",
     "limits": "เซลล์เหนือทะเลไม่มีค่า · ค่ารายเดือนจาก Open-Meteo ใช้ฝนและรังสีของ ERA5", "live": "era5_land"},
    {"id": "chirps", "group": "hist", "name": "CHIRPS v2.0 ฝนรายวัน",
     "provider": "UCSB Climate Hazards Center", "url": "https://www.chc.ucsb.edu/data/chirps", "license": "CC BY 4.0",
     "variables": "ฝนรายวัน (มม.) จากดาวเทียมร่วมกับสถานี", "spatial": "ค่า ณ จุดศูนย์กลางเซลล์กริด th025 (ความละเอียดต้นทาง 0.05°)",
     "native": "รายวัน", "update": "รายเดือน: 3 เดือนล่าสุด (ไฟล์ GeoTIFF ของ CHC) · ย้อนหลังผ่าน Google Earth Engine",
     "latency": "~3 สัปดาห์", "storage": "ฐานข้อมูล: release db-history → reanalysis_daily (dataset_id = chirps)",
     "use": "ฝนเชิงพื้นที่ระยะยาว", "limits": "ประเมินฝนตกหนักระยะสั้นต่ำกว่าความเป็นจริง", "live": "chirps"},
    {"id": "imerg", "group": "hist", "name": "IMERG V07 ฝนรายวันจากดาวเทียม",
     "provider": "NASA Goddard Space Flight Center (GPM)", "url": "https://gpm.nasa.gov/data/imerg", "license": "สาธารณสมบัติ (NASA)",
     "variables": "ฝนรายวัน (มม.) รวมจากราย 30 นาที (ชุด Final ปรับเทียบกับเครื่องวัดฝนรายเดือน)",
     "spatial": "ค่า ณ จุดศูนย์กลางเซลล์กริด th025 (ความละเอียดต้นทาง 0.1°)", "native": "รายวัน (วัน UTC = 07:00–07:00 น.)",
     "update": "ดึงผ่าน Google Earth Engine ในเครื่องผู้ดูแล (ไม่อัตโนมัติ)", "latency": "~3.5 เดือน (ชุด Final)",
     "storage": "ฐานข้อมูล: release db-history → reanalysis_daily (dataset_id = imerg)",
     "use": "ค่าอ้างอิงเชิงกริดสำหรับ Fractions Skill Score และการควบคุมคุณภาพโทรมาตร", "limits": "ประเมินฝนพาความร้อนระยะสั้นคลาดเคลื่อนได้", "live": "imerg"},
    {"id": "gsmap", "group": "hist", "name": "GSMaP ฝนรายวันจากดาวเทียม (ปรับแก้ด้วยเครื่องวัดฝน)",
     "provider": "JAXA Earth Observation Research Center", "url": "https://sharaku.eorc.jaxa.jp/GSMaP/", "license": "ใช้ได้โดยอ้างอิงแหล่งที่มา (JAXA)",
     "variables": "ฝนรายวัน (มม.) รวมจากรายชั่วโมง (hourlyPrecipRateGC)",
     "spatial": "ค่า ณ จุดศูนย์กลางเซลล์กริด th025 (ความละเอียดต้นทาง 0.1°)", "native": "รายวัน (วัน UTC = 07:00–07:00 น.)",
     "update": "ดึงผ่าน Google Earth Engine ในเครื่องผู้ดูแล (ไม่อัตโนมัติ)", "latency": "~3 วัน (v8 operational)",
     "storage": "ฐานข้อมูล: release db-history → reanalysis_daily (dataset_id = gsmap)",
     "use": "ค่าอ้างอิงเชิงกริดช่วงล่าสุด (IMERG Final ยังไม่ออก) สำหรับ FSS และการควบคุมคุณภาพ",
     "limits": "v6 reanalysis (2543–ก.พ. 2557) และ v8 operational (มี.ค. 2557–) ใช้อัลกอริทึมต่างกัน", "live": "gsmap"},
    {"id": "om_locations", "group": "fc", "name": "พยากรณ์รายชั่วโมงหลายแบบจำลอง ณ ตำแหน่งหลัก",
     "provider": "Open-Meteo (รวบรวมจาก ECMWF, NOAA, DWD, ECCC, JMA, Météo-France, UK Met Office, CMA)", "url": "https://open-meteo.com/",
     "license": "CC BY 4.0 (ใช้งานไม่เชิงพาณิชย์)",
     "variables": "ฝน, ความน่าจะเป็นฝน, อุณหภูมิ, อุณหภูมิปรากฏ, ความชื้นสัมพัทธ์, ลมและลมกระโชก, เมฆ, ดัชนี UV + ensemble 6 ระบบ",
     "spatial": "ตำแหน่งที่กำหนดใน config และโทรมาตรจุดตรวจของตำแหน่งนั้น", "native": "รายชั่วโมง ล่วงหน้า 8 วัน",
     "update": "ทุกชั่วโมง", "latency": "ตามรอบของแต่ละแบบจำลอง (โดยทั่วไป 4–8 ชม. หลังเวลาเริ่มรอบ)",
     "storage": "branch data: runs/ (ฝนและอุณหภูมิ) · ฐานข้อมูล: forecast_point",
     "use": "หน้าพยากรณ์ของแต่ละตำแหน่ง · การตรวจสอบความถูกต้องในมุมมองผู้ใช้", "limits": "", "live": "om_locations"},
    {"id": "om_stations", "group": "fc", "name": "พยากรณ์ ณ สถานีอุตุนิยมวิทยาทุกแห่ง (จุดตรวจทั่วประเทศ)",
     "provider": "Open-Meteo", "url": "https://open-meteo.com/", "license": "CC BY 4.0 (ใช้งานไม่เชิงพาณิชย์)",
     "variables": "ฝนและอุณหภูมิรายชั่วโมงของทุกแบบจำลองระดับโลก", "spatial": "สถานีตรวจอากาศผิวพื้นทุกแห่งของกรมอุตุนิยมวิทยา จัดกลุ่มตามจังหวัด",
     "native": "รายชั่วโมง ล่วงหน้า 8 วัน", "update": "ทุก 3 ชม. (01, 04, 07, … น. ตรงรอบวัดของกรมอุตุฯ)", "latency": "ตามรอบของแต่ละแบบจำลอง",
     "storage": "branch data: runs/ · ฐานข้อมูล: forecast_point",
     "use": "การตรวจสอบความถูกต้องราย 3 ชม. และมุมมองผู้ใช้งานรายจังหวัด", "limits": "ไม่รวม ensemble เพื่อให้อยู่ในโควตาฟรี", "live": "om_stations"},
    {"id": "prevruns", "group": "fc", "name": "พยากรณ์ย้อนหลัง (Open-Meteo Previous Runs)",
     "provider": "Open-Meteo", "url": "https://open-meteo.com/en/docs/previous-runs-api", "license": "CC BY 4.0 (ใช้งานไม่เชิงพาณิชย์)",
     "variables": "ฝนและอุณหภูมิที่พยากรณ์ไว้ล่วงหน้า 1–7 วัน", "spatial": "สถานีอุตุนิยมวิทยาทุกแห่ง และโทรมาตรทุกเครื่อง",
     "native": "รายชั่วโมง", "update": "วันละครั้ง (หลังกรมอุตุนิยมวิทยาสรุปผล 07:00 น.)", "latency": "1 วัน",
     "storage": "branch data: verification/pairs/ · ฐานข้อมูล: verification_pair (obs_source = national, national3h) · "
                "ย้อนหลังตั้งแต่ มิ.ย. 2567 ถึงเดือนล่าสุดที่ครบ ณ สถานีกรมอุตุฯ: release db-prevruns → forecast_prevrun",
     "use": "การตรวจสอบความถูกต้องระดับประเทศ ล่วงหน้า 24/72/168 ชม. · ชุดย้อนหลังใช้ศึกษาความถูกต้องหลายฤดูกาล (11 แบบจำลอง, ล่วงหน้า 1/2/3/5/7 วัน)",
     "limits": "previous_dayN ต่อกันจากหลายรอบ (ไม่ใช่ Day N จากรอบเดียว) · ชุดย้อนหลังดึงทีละเดือนภายในโควตาฟรี (~4,000 หน่วย/วัน) จนครบ", "live": "prevruns"},
    {"id": "mlwp", "group": "fc", "name": "พยากรณ์ย้อนหลังจากแบบจำลอง AI (NOAA/CIRA)",
     "provider": "NOAA GSL / CIRA (AWS Open Data)", "url": "https://registry.opendata.aws/aiwp/", "license": "สาธารณสมบัติ (US Gov)",
     "variables": "อุณหภูมิ 2 ม. ทุกแบบจำลอง · ฝนสะสม 6 ชม. เฉพาะ GraphCast",
     "spatial": "จุดกริดใกล้สถานีกรมอุตุฯ ทุกแห่ง (กริด 0.25°)", "native": "ทุก 6 ชม. ล่วงหน้า 6–168 ชม. (รอบ 00 UTC)",
     "update": "วันละครั้ง ทีละเดือน", "latency": "เดือนล่าสุดที่ครบ",
     "storage": "release db-mlwp → forecast_point (ตั้งแต่ มิ.ย. 2567)",
     "use": "เทียบแบบจำลอง AI 4 ตัว (Pangu-Weather, GraphCast, FourCastNet v2, Aurora) ที่เริ่มจาก GFS และ IFS",
     "limits": "Aurora เริ่ม 2568 · ชุดเริ่มจาก IFS ขาดช่วง ส.ค. 2567–ม.ค. 2568", "live": "mlwp"},
    {"id": "province_fc", "group": "fc", "name": "พยากรณ์รายจังหวัด 7 วัน",
     "provider": "Open-Meteo (ECMWF IFS, ECMWF AIFS, NOAA GFS, DWD ICON)", "url": "https://open-meteo.com/", "license": "CC BY 4.0 (ใช้งานไม่เชิงพาณิชย์)",
     "variables": "อุณหภูมิสูงสุด/ต่ำสุด, ดัชนีความร้อนสูงสุด, ฝนรวม, ความน่าจะเป็นฝน (สัดส่วนแบบจำลอง)",
     "spatial": "จุดตัวแทนของ 77 จังหวัด", "native": "รายชั่วโมง → สรุปรายวัน", "update": "ทุก ~6 ชม.", "latency": "ตามรอบแบบจำลอง",
     "storage": "branch data: national/ · ฐานข้อมูล: forecast_district (site_id = prov:<รหัส>)",
     "use": "แท็บ 🇹🇭 ทั่วประเทศ", "limits": "ดัชนีความร้อนยังไม่ปรับแก้ความเอนเอียง", "live": "province_fc"},
    {"id": "heatsafe", "group": "fc", "name": "พยากรณ์ภัยความร้อนรายเขต กรุงเทพมหานคร",
     "provider": "Open-Meteo 9 แบบจำลอง + ค่าปรับแก้จากการทดสอบย้อนหลัง (HEAT-SAFE Bangkok)", "url": "", "license": "CC BY 4.0",
     "variables": "ดัชนีความร้อนสูงสุดรายวัน (ปรับแก้ความเอนเอียง), ระดับเตือนภัยตามเกณฑ์กรุงเทพมหานคร, ความน่าจะเป็นเกินเกณฑ์, อุณหภูมิ, ฝน",
     "spatial": "จุดตัวแทนของ 50 เขต", "native": "รายชั่วโมง → สรุปรายวัน 7 วัน", "update": "ทุก ~3 ชม.", "latency": "ตามรอบแบบจำลอง",
     "storage": "branch data: heatsafe/ · ฐานข้อมูล: forecast_district (site_id = bkkdist:<รหัส>)",
     "use": "แท็บ 🌡️ ภัยความร้อนรายเขต", "limits": "แบบจำลองกริด 9–55 กม. จำแนกความต่างระหว่างเขตได้จำกัด", "live": "heatsafe"},
    {"id": "grid", "group": "fc", "name": "พยากรณ์บนกริด th025 (ไฟล์ GRIB ของศูนย์พยากรณ์)",
     "provider": "ECMWF Open Data (IFS, AIFS) · NOAA NOMADS (GFS)", "url": "https://data.ecmwf.int/forecasts/",
     "license": "ECMWF: CC BY 4.0 · NOAA: สาธารณสมบัติ",
     "variables": "อุณหภูมิ, จุดน้ำค้าง, ความชื้นสัมพัทธ์, ฝน, ลม u/v, เมฆ, รังสีคลื่นสั้นขาลง",
     "spatial": "กริด 0.25° ครอบคลุมประเทศไทย 957 เซลล์", "native": "ราย 3–6 ชม. ล่วงหน้า 0–168 ชม. รอบ 00/12 UTC",
     "update": "วันละ 2 รอบ (09:20 และ 21:20 UTC)", "latency": "~8–10 ชม. หลังเวลาเริ่มรอบ",
     "storage": "ฐานข้อมูล: forecast_grid (release db-YYYY-MM)", "use": "แผนที่พยากรณ์ การตรวจสอบเชิงพื้นที่ งานวิจัย",
     "limits": "ไม่ประมาณค่าในช่วง (ใช้จุดกริดเดิมของแบบจำลอง)", "live": "grid"},
    {"id": "tmdwrf", "group": "fc", "name": "TMD WRF 2 กม.", "provider": "กรมอุตุนิยมวิทยา (NWP API)", "url": "https://data.tmd.go.th/nwpapi/",
     "license": "TMD Open Data (ต้องลงทะเบียน)", "variables": "ฝน, อุณหภูมิ และตัวแปรอื่นรายชั่วโมง", "spatial": "ตำแหน่งหลักและจุดตรวจ",
     "native": "รายชั่วโมง ล่วงหน้า 48 ชม.", "update": "ทุกชั่วโมง", "latency": "ตามรอบของกรมอุตุนิยมวิทยา",
     "storage": "branch data: runs/ · ฐานข้อมูล: forecast_point (model_id = tmd_wrf)", "use": "แบบจำลองความละเอียดสูงของประเทศไทย",
     "limits": "ต้องมี token", "live": "tmdwrf"},
    {"id": "google", "group": "fc", "name": "Google Weather", "provider": "Google Maps Platform", "url": "https://developers.google.com/maps/documentation/weather",
     "license": "ตามเงื่อนไขของ Google (ภายในโควตาฟรี)", "variables": "ฝน อุณหภูมิ ความชื้นรายชั่วโมง",
     "spatial": "ตำแหน่งหลัก (กรุงเทพมหานคร) และจุดตรวจ 2 จุด", "native": "รายชั่วโมง ล่วงหน้า 10 วัน", "update": "ทุกชั่วโมง (จุดตรวจทุก 2 ชม.)",
     "latency": "ต่อเนื่อง", "storage": "branch data: runs/ · ฐานข้อมูล: forecast_point", "use": "เปรียบเทียบแบบจำลองเชิงพาณิชย์",
     "limits": "จำกัดจำนวนคำขอให้อยู่ในโควตาฟรี", "live": "google"},
    {"id": "hii", "group": "fc", "name": "HII WRF-ROMS ฝนรายวัน", "provider": "สถาบันสารสนเทศทรัพยากรน้ำ (สสน.)", "url": "https://www.thaiwater.net/weather",
     "license": "เปิดเผย", "variables": "ช่วงฝนรายวัน (มม.) อ่านจากแถบสีของภาพ", "spatial": "ตำแหน่งหลักและโทรมาตรจุดตรวจ",
     "native": "รายวัน 19:00–19:00 น. ล่วงหน้า 7 วัน", "update": "วันละครั้ง (ภาพออก ~19:00 น.)", "latency": "~1–3 ชม.",
     "storage": "branch data: hii/ · ฐานข้อมูล: forecast_hii", "use": "เปรียบเทียบกับแบบจำลองอื่นที่โทรมาตร",
     "limits": "ค่าเป็นช่วงตามแถบสี ไม่ใช่ค่าต่อเนื่อง", "live": "hii"},
    {"id": "pairs", "group": "derived", "name": "คู่พยากรณ์–ค่าตรวจวัดและคะแนนความถูกต้อง", "provider": "ระบบนี้ (weather_verify.py)", "url": "",
     "license": "CC BY 4.0", "variables": "MAE, RMSE, ความเอนเอียง, POD, FAR, CSI, frequency bias, Brier score",
     "spatial": "ทุกจุดตรวจและสถานี", "native": "ตามค่าตรวจวัด", "update": "ทุกชั่วโมง", "latency": "ตามค่าตรวจวัด",
     "storage": "branch data: verification/ · ฐานข้อมูล: verification_pair", "use": "ส่วน 🏆 การตรวจสอบความถูกต้อง และแท็บทั่วประเทศ",
     "limits": "", "live": "pairs"},
    {"id": "refs", "group": "ref", "name": "ข้อมูลอ้างอิงเชิงพื้นที่", "provider": "Natural Earth · GHS-POP (JRC) · กรุงเทพมหานคร", "url": "https://www.naturalearthdata.com/",
     "license": "สาธารณสมบัติ / CC BY 4.0", "variables": "ขอบเขตจังหวัดและภาค (6 ภาคตามกรมอุตุนิยมวิทยา), กริด th025, ความหนาแน่นประชากรที่โทรมาตร, จุดตัวแทน 50 เขต",
     "spatial": "ประเทศไทย", "native": "คงที่", "update": "เมื่อมีการเปลี่ยนแปลง", "latency": "–",
     "storage": "resources/ · web/th_provinces.geojson · ฐานข้อมูล: grid_cell, site", "use": "การจัดกลุ่มและแผนที่", "limits": "", "live": None},
]

# ต้นทางปรับปรุง/เผยแพร่ข้อมูลใหม่บ่อยเพียงใด และเผยแพร่ช้ากว่าเวลาจริงเท่าใด (ไม่ใช่รอบการดึงของระบบนี้)
SOURCE_UPDATE = {
    "tmd3h": ("ทุก 3 ชม. ตามเวลามาตรฐานการตรวจอากาศ synoptic (01, 04, 07, 10, 13, 16, 19, 22 น.) · API แสดงเฉพาะรายงานล่าสุด", "~1 ชม. หลังเวลาตรวจ"),
    "tmdday": ("วันละครั้ง หลังสรุปผลเวลา 07:00 น.", "~1–2 ชม. หลัง 07:00 น."),
    "twday": ("โทรมาตรรายงานทุก 10–60 นาทีแล้วแต่หน่วยงาน · ค่าสะสม 07:00–07:00 น. ปิดยอดวันละครั้ง", "~1 ชม. หลัง 07:00 น."),
    "tw_check": ("ทุก 10–60 นาทีแล้วแต่หน่วยงานเจ้าของเครื่อง · ThaiWater เก็บรายชั่วโมงย้อนหลังเพียง ~36 ชม.", "~10–60 นาที"),
    "air4thai": ("รายชั่วโมง", "~20–60 นาที"),
    "user": ("ตามเหตุการณ์", "ทันที"),
    "sensor_pfal": ("ทุก ~5 นาที", "ทันที (ระบบดึงวันละ 2 รอบ)"),
    "metar": ("ทุก 30–60 นาที", "~1 ชม."),
    "ghcnh": ("NCEI ปรับปรุงไฟล์รายปีทุกวัน", "~3 วัน"),
    "gsod": ("หยุดปรับปรุง ส.ค. 2568", "–"),
    "era5land": ("ECMWF/Copernicus ปรับปรุงรายวัน (ERA5T) · ชุด DAILY_AGGR ใน Google Earth Engine ปรับปรุงตามมา", "~5 วัน (ECMWF) · ~1–2 สัปดาห์ (GEE)"),
    "imerg": ("ชุด Final ออกรายเดือน", "~3.5 เดือน"),
    "gsmap": ("รายชั่วโมง (v8 operational)", "~3 วัน"),
    "chirps": ("ชุด final ออกรายเดือน (ประมาณสัปดาห์ที่ 3 ของเดือนถัดไป) · ชุด preliminary ออกทุก 5 วัน (ไม่ได้ใช้)", "~3 สัปดาห์"),
    "om_locations": ("แต่ละแบบจำลองออกรอบใหม่ตามรอบการประมวลผลของศูนย์พยากรณ์ (ดูตารางแบบจำลองด้านล่าง) · Open-Meteo นำเข้าเมื่อศูนย์เผยแพร่", "ดูตารางแบบจำลอง"),
    "om_stations": ("ตามรอบของแต่ละแบบจำลอง (ดูตารางแบบจำลอง)", "ดูตารางแบบจำลอง"),
    "prevruns": ("ตามรอบของแต่ละแบบจำลอง", "ดูตารางแบบจำลอง"),
    "province_fc": ("ตามรอบของแบบจำลองที่ใช้ (ECMWF IFS/AIFS, GFS, ICON วันละ 4 รอบ)", "ดูตารางแบบจำลอง"),
    "heatsafe": ("ตามรอบของแบบจำลองที่ใช้ (ส่วนใหญ่วันละ 4 รอบ)", "ดูตารางแบบจำลอง"),
    "grid": ("ECMWF IFS/AIFS และ NOAA GFS ออกวันละ 4 รอบ (00/06/12/18 UTC) · ระบบเก็บรอบ 00/12 UTC ซึ่งมีระยะพยากรณ์ยาว", "IFS ~7–8 ชม. · AIFS ~6–7 ชม. · GFS ~4–5 ชม."),
    "tmdwrf": ("ตามรอบการประมวลผลของกรมอุตุนิยมวิทยา (ประมาณทุก 12 ชม.)", "~6 ชม."),
    "google": ("ปรับปรุงต่อเนื่อง (nowcast + พยากรณ์ AI)", "ไม่มีรอบชัดเจน"),
    "hii": ("วันละครั้ง (ภาพรอบ 19:00 น.)", "~1–3 ชม."),
    "pairs": ("คำนวณเมื่อมีค่าตรวจวัดใหม่", "ตามค่าตรวจวัด"),
    "refs": ("คงที่", "–"),
}

# ข้อความภาษาอังกฤษของแต่ละชุดข้อมูล (หน้าเว็บโหมด English) · ช่องที่ไม่มีใช้ค่าภาษาไทย/ค่าเดิม
DATASETS_EN = {
    "tmd3h": {"name": "3-hourly surface weather reports (Weather3Hours)", "provider": "Thai Meteorological Department",
              "variables": "Air temperature, relative humidity, dew point (°C, %), 3- and 24-hour rain (mm), wind direction and speed (km/h → m/s), sea-level pressure (hPa), visibility (km)",
              "spatial": "Synoptic surface weather stations nationwide", "native": "Every 3 h (01, 04, 07, …, 22 Thai time)",
              "update": "Fetched every hour (the API only gives the latest report; the system keeps them)", "use": "Reference for checking 3-hour temperature and rain nationwide · current-conditions map",
              "limits": "A report missed within its 3-hour window (e.g. delayed GitHub Actions) cannot be fetched later",
              "source_update": "Every 3 h at the synoptic hours (01, 04, 07, 10, 13, 16, 19, 22 Thai time) · the API shows only the latest report", "latency": "~1 h after observation"},
    "tmdday": {"name": "Daily weather summary at 07:00 (WeatherToday)", "provider": "Thai Meteorological Department",
               "variables": "24-hour rain 07:00–07:00 (mm), max and min temperature of the past 24 h (°C)", "spatial": "Surface weather stations nationwide",
               "native": "Daily (07:00 summary)", "update": "Fetched every hour, new value once a day",
               "use": "Checking daily rain and max/min temperature nationwide (with Open-Meteo Previous Runs)",
               "source_update": "Once a day, after the 07:00 summary", "latency": "~1–2 h after 07:00"},
    "twday": {"name": "Daily rain from every telemetry gauge (ThaiWater)", "provider": "Hydro-Informatics Institute (HII), compiled from many agencies",
              "license": "Open under HII terms", "variables": "24-hour rain 07:00–07:00 (mm)",
              "spatial": "Telemetry gauges nationwide (HII, Royal Irrigation Department, Department of Water Resources, TMD, etc.)", "native": "Daily",
              "update": "Once a day (yesterday's value)", "use": "Checking daily rain at every gauge, split urban/suburban/rural",
              "limits": "Impossible values (< 0 or ≥ 1,000 mm) are removed · daily quality flags from comparing neighbouring gauges (table observation_qc: range, stuck, isolated_high, false_zero)",
              "source_update": "Gauges report every 10–60 min depending on the agency · the 07:00–07:00 total closes once a day", "latency": "~1 h after 07:00"},
    "tw_check": {"name": "Hourly and 24-hour rain at check-point gauges (ThaiWater)", "provider": "Hydro-Informatics Institute (HII)",
                 "license": "Open under HII terms", "variables": "Hourly rain (mm), latest 24-hour rain (mm)",
                 "spatial": "Gauges chosen as check points for the main locations (urban Bangkok and neighbouring provinces with ≥ 1,500 people/km², Ayutthaya)",
                 "native": "Hourly", "update": "Every hour (ThaiWater keeps only ~36 h of hourly history)",
                 "use": "Checking 3-hour rain, and the everyday-user view in the city", "limits": "Gauges silent for more than 24 h are replaced by a nearby gauge",
                 "source_update": "Every 10–60 min depending on the gauge owner · ThaiWater keeps only ~36 h of hourly history", "latency": "~10–60 min"},
    "air4thai": {"name": "Air quality (Air4Thai)", "provider": "Pollution Control Department", "license": "Open",
                 "variables": "PM2.5 and PM10 (µg/m³, 24-h mean), O₃ (ppb, 8 h), CO (ppm, 8 h), NO₂ and SO₂ (ppb, 1 h), air quality index (AQI)",
                 "spatial": "Air quality stations nationwide (fixed and mobile)", "native": "Hourly", "update": "Every hour (the API gives only the latest value)",
                 "use": "Current values on the website · long-term air quality database",
                 "limits": "Not every station measures every pollutant · stopped stations keep sending their last report (stored by the real measurement time)",
                 "source_update": "Hourly", "latency": "~20–60 min"},
    "user": {"name": "Rain reports from users", "provider": "Website users, via GitHub Issues",
             "variables": "Rain / no rain, rough rain amount (mm, if given)", "spatial": "Wherever the user reports from", "native": "Per event",
             "update": "As soon as the issue is created (observe.yml)", "use": "Event-based check of rain forecasts",
             "limits": "Only the repository owner's account is accepted · coordinates are rounded to 0.01° in the database",
             "source_update": "Per event", "latency": "Immediate"},
    "sensor_pfal": {"name": "Outdoor sensor at PFAL, SIS KU (Kasetsart University, Bang Khen)", "provider": "PFAL SIS KU (sensor owner's ThingsBoard platform)",
                    "license": "Project use only (with the sensor owner's permission)", "variables": "Air temperature (°C), relative humidity (%)",
                    "spatial": "1 point in front of the PFAL building, Kasetsart University, Bang Khen (13.847, 100.570)", "native": "Every ~5 min",
                    "update": "Twice a day (database.yml), last 7 days (fills gaps when the sensor server is down) · latest value on the map every hour", "use": "Extra measurement in northern Bangkok · microclimate",
                    "limits": "Not a WMO-standard station · 08:00–13:00 reads ~1–2 °C above the reference station (possibly morning sun) · sparse reports Aug–Sep 2026, gap 4–25 Oct 2026",
                    "source_update": "Every ~5 min", "latency": "Immediate (fetched twice a day)"},
    "metar": {"name": "Airport METAR reports (IEM)", "provider": "Iowa Environmental Mesonet (from AEROTHAI/TMD reports)", "license": "Open (cite IEM)",
              "variables": "Temperature, dew point, relative humidity, wind and gusts, visibility", "spatial": "39 airports nationwide",
              "native": "Hourly (reports at :00)", "update": "Monthly (current year)",
              "use": "Hourly airport series 2000–present · testing heat forecasts at Don Mueang/Suvarnabhumi",
              "limits": "The network changes by year (26–37 airports) · IEM's Suvarnabhumi coordinates are wrong and are replaced with the real ones",
              "source_update": "Every 30–60 min", "latency": "~1 h"},
    "ghcnh": {"name": "Past hourly measurements, NOAA GHCNh", "license": "Public domain (U.S. Government)",
              "variables": "Temperature, dew point, relative humidity, sea-level pressure, wind direction/speed/gusts, visibility, 1/3/6/12/24-hour rain",
              "spatial": "Synoptic and METAR stations in Thailand", "native": "Hourly (some stations every 3 h)",
              "update": "Monthly (on the 3rd), replacing the current year's file", "use": "Continuous series 2000–present for climatology, back-testing and bias correction",
              "limits": "Only quality-controlled values are used · NOAA replaced ISD/GSOD with GHCNh, which stopped updating in Aug 2025 · 46 stations in 2000 (about 160 today)",
              "source_update": "NCEI updates the yearly files daily", "latency": "~3 days"},
    "twhist": {"name": "Past measurements from the national water archive ThaiWater", "license": "Open under HII terms",
               "variables": "Daily rain (07:00–07:00) for every gauge · hourly temperature, relative humidity and pressure (HII, Royal Rainmaking, TMD)",
               "spatial": "Telemetry of all agencies, 4,264 gauges with data (1,623 with temperature/humidity, 1,617 with pressure) · same points as the daily telemetry (tw:<id>)",
               "native": "Daily and hourly (TMD every 3 h)", "update": "Twice a day, one month at a time until complete, then monthly",
               "use": "Hourly temperature, humidity and pressure from July 2012 · daily rain from May 2014 (all agencies from 2015) · about 233 million values · dense urban air temperature · daily rain from all agencies for the period after GSOD stopped",
               "limits": "Only gauges still reporting · pressure is at station level (not reduced to sea level; mountain stations read as low as about 840 hPa) · “no data” values (999999) removed · quality flags in table observation_qc (rain: range, stuck, isolated_high, false_zero · hourly: range, spike, stuck, buddy), values are kept",
               "source_update": "Hourly", "latency": "Latest complete month"},
    "gsod": {"name": "Past daily summaries, NOAA GSOD (Thai Meteorological Department stations)", "license": "Public domain (U.S. Government)",
             "variables": "Mean/max/min temperature, mean dew point, sea-level pressure, mean wind speed, gusts, visibility, 24-hour rain",
             "spatial": "TMD synoptic stations (stored at the same point as the TMD station: tmd:<WMO>)", "native": "Daily (07:00–07:00)",
             "update": "No longer updated (fetched once)", "use": "Extends TMD daily series back to 2000 (more stations than GHCNh in early years)",
             "limits": "Daily rain: days with no rain report (flag I) count as 0 mm, as checked against CHIRPS · means need ≥ 4 observations",
             "source_update": "Stopped updating in Aug 2025", "latency": "–"},
    "era5land": {"name": "ERA5-Land, daily", "license": "Copernicus licence (cite the source)",
                 "variables": "Mean/max/min temperature (°C), mean dew point (°C), total rain (mm), total downward shortwave radiation (MJ/m²)",
                 "spatial": "Value at the centre of each th025 grid cell (source resolution 0.1°)", "native": "Daily (UTC day)",
                 "update": "Monthly: last 3 months (Open-Meteo) · history via Google Earth Engine",
                 "use": "Spatial climatology, normals, and filling areas without stations",
                 "limits": "Sea cells have no value · monthly values from Open-Meteo use ERA5 rain and radiation",
                 "source_update": "ECMWF/Copernicus update daily (ERA5T) · the Google Earth Engine DAILY_AGGR set follows later", "latency": "~5 days (ECMWF) · ~1–2 weeks (GEE)"},
    "chirps": {"name": "CHIRPS v2.0 daily rain", "variables": "Daily rain (mm) from satellite combined with stations",
               "spatial": "Value at the centre of each th025 grid cell (source resolution 0.05°)", "native": "Daily",
               "update": "Monthly: last 3 months (CHC GeoTIFF files) · history via Google Earth Engine",
               "use": "Long-term spatial rain", "limits": "Underestimates short, heavy rain",
               "source_update": "Final set monthly (about the 3rd week of the next month) · the 5-day preliminary set is not used", "latency": "~3 weeks"},
    "imerg": {"name": "IMERG V07 daily satellite rain", "license": "Public domain (NASA)",
              "variables": "Daily rain (mm) summed from 30-minute values (Final run, calibrated to monthly gauges)",
              "spatial": "Value at the centre of each th025 grid cell (source resolution 0.1°)", "native": "Daily (UTC day = 07:00–07:00)",
              "update": "Fetched via Google Earth Engine on the maintainer's computer (not automatic)",
              "use": "Gridded reference for the Fractions Skill Score and gauge quality control", "limits": "Can misjudge short convective rain",
              "source_update": "Final run released monthly", "latency": "~3.5 months"},
    "gsmap": {"name": "GSMaP daily satellite rain (gauge-adjusted)", "license": "Free to use with attribution (JAXA)",
              "variables": "Daily rain (mm) summed from hourly values (hourlyPrecipRateGC)",
              "spatial": "Value at the centre of each th025 grid cell (source resolution 0.1°)", "native": "Daily (UTC day = 07:00–07:00)",
              "update": "Fetched via Google Earth Engine on the maintainer's computer (not automatic)",
              "use": "Recent gridded reference (before IMERG Final is out) for FSS and quality control",
              "limits": "v6 reanalysis (2000–Feb 2014) and v8 operational (Mar 2014–) use different algorithms",
              "source_update": "Hourly (v8 operational)", "latency": "~3 days"},
    "om_locations": {"name": "Hourly multi-model forecasts at the main locations", "provider": "Open-Meteo (from ECMWF, NOAA, DWD, ECCC, JMA, Météo-France, UK Met Office, CMA)",
                     "license": "CC BY 4.0 (non-commercial use)",
                     "variables": "Rain, rain chance, temperature, feels-like temperature, relative humidity, wind and gusts, cloud, UV index + 6 ensembles",
                     "spatial": "Locations set in the config, and their check-point gauges", "native": "Hourly, 8 days ahead", "update": "Every hour",
                     "use": "The forecast page for each location · everyday-user accuracy check",
                     "source_update": "Each model publishes new runs on its centre's schedule (see the model table below) · Open-Meteo imports them on release", "latency": "See the model table"},
    "om_stations": {"name": "Forecasts at every weather station (nationwide check points)", "license": "CC BY 4.0 (non-commercial use)",
                    "variables": "Hourly rain and temperature from every global model", "spatial": "Every TMD surface station, grouped by province",
                    "native": "Hourly, 8 days ahead", "update": "Every 3 h (01, 04, 07, … Thai time, matching TMD report rounds)", "use": "3-hour accuracy checks and the everyday-user view by province",
                    "limits": "Ensembles excluded to stay within the free quota",
                    "source_update": "On each model's schedule (see the model table)", "latency": "See the model table"},
    "prevruns": {"name": "Past forecasts (Open-Meteo Previous Runs)", "license": "CC BY 4.0 (non-commercial use)",
                 "variables": "Rain and temperature forecast 1–7 days ahead", "spatial": "Every weather station and every telemetry gauge",
                 "native": "Hourly", "update": "Once a day (after the TMD 07:00 summary)",
                 "use": "Nationwide accuracy at 24/72/168 h ahead · the history set supports multi-season studies (11 models, 1/2/3/5/7 days ahead)",
                 "limits": "previous_dayN joins values from several runs (not Day N from one run) · the history set is fetched a month at a time within the free quota (~4,000 units/day)",
                 "source_update": "On each model's schedule", "latency": "See the model table"},
    "mlwp": {"name": "AI model reforecasts (NOAA/CIRA)", "license": "Public domain (US Gov)",
             "variables": "2 m temperature for all models · 6-hour rain for GraphCast only",
             "spatial": "Nearest grid point to every TMD station (0.25° grid)", "native": "6-hourly, 6–168 h ahead (00 UTC run)",
             "update": "Daily, one month at a time", "use": "Compare 4 AI models (Pangu-Weather, GraphCast, FourCastNet v2, Aurora) started from GFS and IFS",
             "limits": "Aurora starts in 2025 · IFS-started runs have a gap Aug 2024–Jan 2025",
             "source_update": "Daily runs", "latency": "Last complete month"},
    "province_fc": {"name": "7-day forecast by province", "license": "CC BY 4.0 (non-commercial use)",
                    "variables": "Max/min temperature, max heat index, total rain, rain chance (share of models)", "spatial": "Central points of 77 provinces",
                    "native": "Hourly → daily summary", "update": "Every ~6 h", "use": "The 🇹🇭 Nationwide tab", "limits": "Heat index not yet bias-corrected",
                    "source_update": "On the schedule of the models used (ECMWF IFS/AIFS, GFS, ICON, 4 runs a day)", "latency": "See the model table"},
    "heatsafe": {"name": "Heat forecast by district, Bangkok", "provider": "9 Open-Meteo models + corrections from a back-test (HEAT-SAFE Bangkok)",
                 "variables": "Daily max heat index (bias-corrected), Bangkok warning level, chance of passing a level, temperature, rain",
                 "spatial": "Central points of 50 districts", "native": "Hourly → 7-day daily summary", "update": "Every ~3 h",
                 "use": "The 🌡️ Heat by district tab", "limits": "Models with 9–55 km grids separate neighbouring districts only a little",
                 "source_update": "On the schedule of the models used (mostly 4 runs a day)", "latency": "See the model table"},
    "grid": {"name": "Forecasts on the th025 grid (forecast centres' GRIB files)", "license": "ECMWF: CC BY 4.0 · NOAA: public domain",
             "variables": "Temperature, dew point, relative humidity, rain, u/v wind, cloud, downward shortwave radiation",
             "spatial": "0.25° grid over Thailand, 957 cells", "native": "Every 3–6 h, 0–168 h ahead, 00/12 UTC runs",
             "update": "Twice a day (09:20 and 21:20 UTC)", "use": "Forecast maps, spatial verification, research",
             "limits": "No interpolation (the model's own grid points are used)",
             "source_update": "ECMWF IFS/AIFS and NOAA GFS run 4 times a day (00/06/12/18 UTC) · the system keeps the long-range 00/12 UTC runs", "latency": "IFS ~7–8 h · AIFS ~6–7 h · GFS ~4–5 h"},
    "tmdwrf": {"name": "TMD WRF 2 km", "provider": "Thai Meteorological Department (NWP API)", "license": "TMD Open Data (registration required)",
               "variables": "Rain, temperature and other hourly variables", "spatial": "Main locations and check points", "native": "Hourly, 48 h ahead",
               "update": "Every hour", "use": "Thailand's high-resolution model", "limits": "Needs a token",
               "source_update": "On the TMD run schedule (about every 12 h)", "latency": "~6 h"},
    "google": {"name": "Google Weather", "license": "Google terms (within the free quota)", "variables": "Hourly rain, temperature, humidity",
               "spatial": "Main location (Bangkok) and 2 check points", "native": "Hourly, 10 days ahead", "update": "Every hour (check points every 2 h)",
               "use": "Comparison with a commercial model", "limits": "Requests are limited to stay within the free quota",
               "source_update": "Continuous (nowcast + AI forecast)", "latency": "No fixed runs"},
    "hii": {"name": "HII WRF-ROMS daily rain", "provider": "Hydro-Informatics Institute (HII)", "license": "Open",
            "variables": "Daily rain range (mm) read from the image colour scale", "spatial": "Main locations and check-point gauges",
            "native": "Daily 19:00–19:00, 7 days ahead", "update": "Once a day (images out ~19:00)", "use": "Comparison with other models at gauges",
            "limits": "Values are colour-scale ranges, not continuous numbers", "source_update": "Once a day (19:00 images)", "latency": "~1–3 h"},
    "pairs": {"name": "Forecast–measurement pairs and accuracy scores", "provider": "This system (weather_verify.py)",
              "variables": "MAE, RMSE, bias, POD, FAR, CSI, frequency bias, Brier score", "spatial": "Every check point and station",
              "native": "Follows the measurements", "update": "Every hour", "use": "The 🏆 accuracy section and the Nationwide tab",
              "source_update": "Calculated when new measurements arrive", "latency": "Follows the measurements"},
    "refs": {"name": "Spatial reference data", "provider": "Natural Earth · GHS-POP (JRC) · Bangkok Metropolitan Administration", "license": "Public domain / CC BY 4.0",
             "variables": "Province and region boundaries (6 TMD regions), th025 grid, population density at gauges, central points of 50 districts",
             "spatial": "Thailand", "native": "Fixed", "update": "When something changes", "use": "Grouping and maps",
             "source_update": "Fixed", "latency": "–"},
}

SCHEDULE = [
    ("ทุกชั่วโมง", "collect.yml", "พยากรณ์ ณ ตำแหน่งหลักและจุดตรวจ, ค่าตรวจวัด TMD/ThaiWater/Air4Thai, การตรวจสอบความถูกต้อง, หน้าเว็บ"),
    ("ทุก ~3 ชม.", "collect.yml", "พยากรณ์ภัยความร้อนรายเขต กรุงเทพมหานคร"),
    ("ทุก ~6 ชม.", "collect.yml", "พยากรณ์รายจังหวัด และพยากรณ์ ณ สถานีอุตุนิยมวิทยาทุกแห่ง"),
    ("วันละครั้ง", "collect.yml", "ฝนรายวันโทรมาตรทุกเครื่อง, Previous Runs ทั่วประเทศ, HII WRF-ROMS"),
    ("วันละ 2 รอบ (09:20, 21:20 UTC)", "database.yml", "พยากรณ์กริด th025 และแปลงคลังรายชั่วโมงเข้าฐานข้อมูล (ล่าช้า 2 วัน)"),
    ("รายเดือน (วันที่ 3)", "database.yml", "GHCNh ปีปัจจุบัน, ERA5-Land/CHIRPS 3 เดือนล่าสุด, รวมไฟล์รายเดือน, ลดขนาดคลังระยะสั้น"),
]


# ---------------------------------------------------------------------------- สถิติจากข้อมูลจริง
def _files(archive, sub, pattern="*.csv*"):
    return sorted((Path(archive) / sub).glob(pattern))


def _obs_stats(archive, kind, id_col="id", time_col="time"):
    files = _files(archive, f"obs/{kind}")
    if not files:
        return {}
    last = pd.concat([pd.read_csv(f, dtype={id_col: str}) for f in files[-2:]], ignore_index=True)
    out = {"count": int(last[id_col].nunique()), "first": files[0].name[:10]}
    if time_col in last:
        out["latest"] = str(pd.to_datetime(last[time_col], errors="coerce").max())[:16]
    return out


def _coords(archive, kind, name_col="name"):
    files = _files(archive, f"obs/{kind}")
    if not files:
        return []
    d = pd.concat([pd.read_csv(f, dtype={"id": str}) for f in files[-2:]], ignore_index=True).drop_duplicates("id", keep="last")
    return [[str(r.id), str(getattr(r, name_col, "")), round(float(r.lat), 4), round(float(r.lon), 4)] for r in d.itertuples()
            if pd.notna(r.lat) and pd.notna(r.lon)]


def _ghcnh_stations(archive):
    cache = Path(archive) / "catalog" / "ghcnh_stations.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < GHCNH_CACHE_DAYS * 86400:
        return json.loads(cache.read_text(encoding="utf-8"))
    try:
        from wxdb import history
        st = history.stations()
        rows = [[r.ghcnh_id, r.name, r.lat, r.lon] for r in st.itertuples()]
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return rows
    except Exception as e:                              # noqa: BLE001 — ใช้แคชเดิมถ้ามี
        print(f"⚠️ แค็ตตาล็อก GHCNh: {e}")
        return json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else []


def _manifest():
    try:
        import requests                                 # อ่าน URL สาธารณะตรง ๆ (collect.yml ไม่ได้ติดตั้ง pyarrow)
        repo = os.environ.get("GITHUB_REPOSITORY", "Navavit/burana")
        r = requests.get(f"https://github.com/{repo}/releases/download/db-catalog/manifest.json", timeout=60)
        r.raise_for_status()
        return r.json()
    except Exception as e:                              # noqa: BLE001
        print(f"⚠️ แค็ตตาล็อก manifest: {e}")
        return {"files": []}


def _span(man, table, release_prefix=None, name_part=None):
    fs = [f for f in man.get("files", []) if f["table"] == table and f.get("tmin")
          and (release_prefix is None or f["release"].startswith(release_prefix)) and (name_part is None or name_part in f["name"])]
    if not fs:
        return {}
    return {"from": min(f["tmin"] for f in fs)[:10], "to": max(f["tmax"] for f in fs)[:10],
            "rows": sum(f.get("rows", 0) for f in fs), "bytes": sum(f.get("bytes", 0) for f in fs), "files": len(fs)}


def _first_run(archive, pts, frac=0.0):
    """วันแรกที่จุดชุดนี้มีไฟล์พยากรณ์ใน runs/ (ชื่อไฟล์ <เวลาดึง>_<lat>_<lon>.csv.gz) ครบเกินสัดส่วน frac — None ถ้าไม่พบ
    frac > 0 ใช้กับชุดที่บางจุดเคยเป็นจุดตรวจมาก่อน เพื่อให้ได้วันที่ชุดนั้นเริ่มเก็บจริง"""
    keys = {f"_{p['lat']:.3f}_{p['lon']:.3f}.csv.gz" for p in pts}
    seen = set()
    for d in sorted((Path(archive) / "runs").glob("*/*/*")):
        seen |= {f.name[15:] for f in d.glob("*.csv.gz")} & keys
        if seen and len(seen) > frac * len(keys):
            return "-".join(d.parts[-3:])
    return None


def _first_file(archive, sub, n=10):
    files = sorted((Path(archive) / sub).glob("*.csv*"))
    return files[0].name[:n] if files else None


def live_stats(archive, man):
    a = Path(archive)
    pts = json.loads((a / "verification" / "points.json").read_text(encoding="utf-8")) if (a / "verification" / "points.json").exists() else []
    live = {"tmd3h": _obs_stats(a, "tmd3h"), "tmdday": _obs_stats(a, "tmdday"), "twday": _obs_stats(a, "twday", time_col="_"),
            "air4thai": _obs_stats(a, "air4thai")}
    tw = [p for p in pts if p["kind"] == "tw"]
    live["tw_check"] = {"count": len(tw), "active": sum(p.get("active", True) for p in tw), **{k: v for k, v in _obs_stats(a, "tw1h").items() if k != "count"}}
    obs = sorted((a / "observations").glob("*.json"))
    live["user"] = {"count": len(obs)}
    live["sensor_pfal"] = {"count": 1, "first": "2026-06-24"}
    live["metar"] = {**_span(man, "observation", "db-history", "metar"), "count": 39}
    nat = [p for p in pts if p.get("national")]
    loc = [p for p in pts if not p.get("national")]
    live["om_locations"] = {"count": len(loc) + len(core.resolve_locations()), "models": len(core.active_models()) + 2,
                            "ensembles": len(core.active_ensembles())}
    live["om_stations"] = {"count": len(nat), "provinces": len({p["for"] for p in nat}), "models": len(core.active_models())}
    pf = a / "national" / "forecast.json"
    if pf.exists():
        j = json.loads(pf.read_text(encoding="utf-8"))
        live["province_fc"] = {"count": len(j.get("provinces", [])), "latest": j.get("generated", "")[:16].replace("T", " ")}
    hs = a / "heatsafe" / "latest.json"
    if hs.exists():
        j = json.loads(hs.read_text(encoding="utf-8"))
        live["heatsafe"] = {"count": len(j.get("districts", [])), "latest": j.get("generated", "")[:16].replace("T", " "), "models": len(j.get("models", []))}
    hii = sorted((a / "hii").glob("*.csv"))
    live["hii"] = {"first": hii[0].name[:8], "latest": hii[-1].name[:13]} if hii else {}
    pairs = sorted((a / "verification" / "pairs").glob("*.csv.gz"))
    live["pairs"] = {"first": pairs[0].name[:7] if pairs else None, "files": len(pairs)}
    live["ghcnh"] = {**_span(man, "observation", "db-history", "ghcnh")}
    live["gsod"] = {**_span(man, "observation", "db-history", "gsod")}
    live["twhist"] = {**_span(man, "observation", "db-history", "thaiwater")}
    live["era5_land"] = {**_span(man, "reanalysis_daily", "db-history", "era5_land")}
    live["chirps"] = {**_span(man, "reanalysis_daily", "db-history", "chirps")}
    live["imerg"] = {**_span(man, "reanalysis_daily", "db-history", "imerg")}
    live["gsmap"] = {**_span(man, "reanalysis_daily", "db-history", "gsmap")}
    live["prevruns_db"] = {**_span(man, "forecast_prevrun", "db-prevruns")}
    live["mlwp"] = {**_span(man, "forecast_point", "db-mlwp")}
    live["grid"] = {**_span(man, "forecast_grid"), "cells": 957}
    # วันแรกที่ระบบมีข้อมูล (ความครอบคลุมเชิงเวลาของแอป) สำหรับชุดที่ไม่มีในสถิติข้างต้น
    runs0 = _first_run(a, [{"lat": la, "lon": lo} for la, lo, *_ in core.resolve_locations()] + loc)
    live["om_locations"]["first"] = runs0
    live["om_stations"]["first"] = _first_run(a, nat, frac=0.5)
    live["tmdwrf"] = live["google"] = {"first": runs0}
    live.setdefault("province_fc", {})["first"] = _first_file(a, "national/daily")
    live.setdefault("heatsafe", {})["first"] = _first_file(a, "heatsafe/daily")
    if obs:
        first = json.loads(obs[0].read_text(encoding="utf-8"))
        live["user"].update({"first": first.get("obs_time", "")[:10],
                             "latest": json.loads(obs[-1].read_text(encoding="utf-8")).get("obs_time", "")[:16]})
    live["prevruns"] = {"first": min(filter(None, [live["tmdday"].get("first"), _first_file(a, "verification/gauges"), live["prevruns_db"].get("from")]), default=None)}
    live["pairs"]["first"] = min(filter(None, [live["tmd3h"].get("first"), live["tmdday"].get("first")]), default=live["pairs"]["first"])
    return live, pts


def model_meta():
    """รอบการประมวลผลจริงของแต่ละแบบจำลองจาก metadata ของ Open-Meteo: ช่วงห่างระหว่างรอบ ความละเอียดเชิงเวลา
    ความล่าช้าของรอบล่าสุด (เวลาเผยแพร่ − เวลาเริ่มรอบ) และสถานะ (หยุดปรับปรุงหากรอบล่าสุดเก่ากว่า 3 เท่าของช่วงห่าง + 1 วัน)"""
    now = time.time()
    rows = []
    for name, ds in core.RUN_META.items():
        m = {**core.DETERMINISTIC_MODELS, **core.ENSEMBLE_MODELS}
        info = next((v for v in m.values() if v["name"] == name), {})
        row = {"name": name, "kind": "ensemble" if name in [v["name"] for v in core.ENSEMBLE_MODELS.values()] else "deterministic",
               "grid_km": info.get("grid_km"), "agency": info.get("agency", "")}
        if ds:
            try:
                j = core.SESSION.get(core.RUN_META_URL.format(ds), timeout=30).json()
                iv, res = j.get("update_interval_seconds"), j.get("temporal_resolution_seconds")
                init, avail = j.get("last_run_initialisation_time"), j.get("last_run_availability_time")
                row.update({"interval_h": iv / 3600 if iv else None, "per_day": round(86400 / iv) if iv else None,
                            "resolution_h": res / 3600 if res else None,
                            "last_init": pd.Timestamp(init, unit="s").strftime("%Y-%m-%d %H:%MZ") if init else None,
                            "latency_h": round((avail - init) / 3600, 1) if init and avail else None,
                            "stale": bool(init and iv and now - init > 3 * iv + 86400), "source": "metadata"})
            except Exception as e:                      # noqa: BLE001
                row["error"] = str(e)[:80]
        elif name in core.RUN_CYCLE:
            cyc, lat = core.RUN_CYCLE[name]
            row.update({"interval_h": cyc, "per_day": round(24 / cyc), "latency_h": lat, "source": "ประมาณ (ไม่มี metadata)"})
        rows.append(row)
    for name, (cyc, lat) in core.RUN_CYCLE.items():
        if name not in core.RUN_META:
            rows.append({"name": name, "kind": "regional", "interval_h": cyc, "per_day": round(24 / cyc), "latency_h": lat,
                         "source": "ประมาณ (ไม่มี metadata)"})
    return rows


def _sensors():
    from wxdb import sensor
    return sensor.SENSORS


def _inventory():
    """สรุปค่าตรวจวัดรายแหล่ง × ตัวแปร (python -m wxdb inventory สร้างไว้ใน db-catalog)"""
    try:
        import requests
        repo = os.environ.get("GITHUB_REPOSITORY", "Navavit/burana")
        r = requests.get(f"https://github.com/{repo}/releases/download/db-catalog/inventory.json", timeout=60)
        r.raise_for_status()
        return r.json()
    except Exception as e:                              # noqa: BLE001 — ยังไม่มีไฟล์: หน้าเว็บซ่อนตาราง
        print(f"⚠️ แค็ตตาล็อก inventory: {e}")
        return {}


def build(archive, site_dir):
    man = _manifest()
    live, pts = live_stats(archive, man)
    tot = man.get("totals", {})
    ghcnh = _ghcnh_stations(archive)
    live["ghcnh"]["count"] = len(ghcnh)
    payload = {
        "generated": pd.Timestamp.now(tz="Asia/Bangkok").isoformat(timespec="minutes"),
        "datasets": [{**d, "source_update": SOURCE_UPDATE.get(d["id"], ("", ""))[0], "latency": SOURCE_UPDATE.get(d["id"], ("", d.get("latency", "")))[1],
                      "en": DATASETS_EN.get(d["id"], {}), "stats": live.get(d["live"], {}) if d["live"] else {}} for d in DATASETS],
        "inventory": _inventory(),
        "model_runs": model_meta(),
        "schedule": [{"when": w, "workflow": f, "what": x} for w, f, x in SCHEDULE],
        "database": {"generated": man.get("generated"), "base_url": man.get("base_url"),
                     "tables": {t: {**v, **_span(man, t)} for t, v in tot.items()},
                     "total_bytes": sum(v.get("bytes", 0) for v in tot.values()),
                     "total_rows": sum(v.get("rows", 0) for v in tot.values())},
        "models": [{"name": m["name"], "agency": m["agency"], "type": m["type"], "grid_km": m["grid_km"]}
                   for m in list(core.DETERMINISTIC_MODELS.values()) + [core.TMD_MODEL, core.GOOGLE_MODEL]],
        "ensembles": [{"name": m["name"], "members": m["members"], "grid_km": m["grid_km"]} for m in core.ENSEMBLE_MODELS.values()],
        "layers": {"tmd": _coords(archive, "tmd3h"), "air4thai": _coords(archive, "air4thai"), "ghcnh": ghcnh,
                   "sensor": [[k, s["name"], s["lat"], s["lon"]] for k, s in _sensors().items()],
                   "check": [[p["key"], p["name"], p["lat"], p["lon"], p.get("for", ""), bool(p.get("national"))] for p in pts]},
    }
    out = Path(site_dir) / "data"
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")
    return payload


if __name__ == "__main__":
    import sys
    build(sys.argv[1] if len(sys.argv) > 1 else core.ROOT / "archive", sys.argv[2] if len(sys.argv) > 2 else "site")
