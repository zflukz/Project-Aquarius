#!/usr/bin/env python3
"""Generate the provisioned Grafana dashboards (Phase D) from readable Python.

    python3 docker/grafana/build_dashboards.py      # rewrites docker/grafana/dashboards/mission.json

Edit the panels here, not in the JSON: the JSON is overwritten. The JSON is baked
into the aquarius-grafana image -> rebuild it (docker compose -f compose.local.yml
up -d --build grafana). Datasource = the shared TimescaleDB (uid aquarius-tsdb).

The SQL behind the panels is in docker/db/migrations/0007_d_dashboard_helpers.sql.
"""
from __future__ import annotations

import json
import os

DS = {"type": "grafana-postgresql-datasource", "uid": "aquarius-tsdb"}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboards")
# 'latest' (default) = the mission with the newest data, looked up on every refresh: each restart of telemetry starts a
# new mission, and a picked id stays in the browser's URL -> every panel except the camera stayed empty (2026-12-27).
# No mission at all -> NULL -> 0 / empty panels. (Variable was "mission"; renamed so old URLs don't pin an old one.)
M = ("(SELECT mission_id FROM missions WHERE '$mission_id' = 'latest' OR mission_id::text = '$mission_id'"
     " ORDER BY last_ts DESC NULLS LAST LIMIT 1)")
NO_DATA = "ยังไม่มีข้อมูล"   # shown instead of Grafana's "No data"


def target(sql, ref="A", fmt="table"):
    return {"refId": ref, "datasource": DS, "editorMode": "code", "format": fmt, "rawQuery": True, "rawSql": sql}


_id = [0]


def panel(kind, title, x, y, w, h, targets, description="", no_value=NO_DATA, **extra):
    _id[0] += 1
    p = {"id": _id[0], "type": kind, "title": title, "description": description, "datasource": DS,
         "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": targets}
    p.update(extra)
    if "fieldConfig" in p and no_value:
        p["fieldConfig"]["defaults"].setdefault("noValue", no_value)
    return p


def row(title, y):
    _id[0] += 1
    return {"id": _id[0], "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


def thresholds(*steps):
    """steps: (value or None, color) ... first value must be None (base)."""
    return {"mode": "absolute", "steps": [{"value": v, "color": c} for v, c in steps]}


def stat(title, sql, x, y, w, unit="none", decimals=0, steps=None, description="", no_value="0"):
    return panel("stat", title, x, y, w, 4, [target(sql)], description, no_value=no_value,
                 fieldConfig={"defaults": {"unit": unit, "decimals": decimals,
                                           "color": {"mode": "thresholds"},
                                           "thresholds": steps or thresholds((None, "text"))},
                              "overrides": []},
                 options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                          "colorMode": "value", "graphMode": "none", "textMode": "value",
                          "justifyMode": "center", "orientation": "auto"})


def per_drone_stat(title, column, x, y, w, mappings, description="", steps=None, unit="none", no_value="0"):
    """One value per drone (newest row, aq_drone_status) with value -> text / colour mappings."""
    opts = {str(v): {"text": t, "color": c, "index": i} for i, (v, t, c) in enumerate(mappings)}
    defaults = {"color": {"mode": "thresholds"},
                "thresholds": steps or thresholds((None, "text")), "decimals": 0, "unit": unit}
    if opts:
        defaults["mappings"] = [{"type": "value", "options": opts}]
    return panel("stat", title, x, y, w, 4, [target(f"""
SELECT drone_id, ({column})::int AS value
  FROM aq_drone_status({M}, interval '1 hour') ORDER BY length(drone_id), drone_id""")], description,
                 no_value=no_value,
                 # fields "" = numeric fields only (drone_id is text) -> booleans come as 1 / 0 (::int)
                 fieldConfig={"defaults": defaults,
                              "overrides": [override("value", {"displayName": "${__data.fields.drone_id}"})]},
                 options={"reduceOptions": {"calcs": [], "fields": "", "values": True},
                          "colorMode": "value", "graphMode": "none", "textMode": "value_and_name",
                          "justifyMode": "center", "orientation": "auto"})


def timeseries(title, sql, x, y, w, h, unit, description="", min_=None, max_=None):
    defaults = {"unit": unit, "color": {"mode": "palette-classic-by-name"},
                "custom": {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 0, "showPoints": "never",
                           "spanNulls": True}}
    if min_ is not None:
        defaults["min"] = min_
    if max_ is not None:
        defaults["max"] = max_
    return panel("timeseries", title, x, y, w, h, [target(sql, fmt="time_series")], description,
                 fieldConfig={"defaults": defaults, "overrides": []},
                 options={"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                          "tooltip": {"mode": "multi", "sort": "none"}})


def markers(name, ref, size, color, symbol, opacity=0.9, text=None, color_field=None):
    style = {"size": {"fixed": size, "min": size, "max": size},
             "color": {"fixed": color, **({"field": color_field} if color_field else {})},
             "opacity": opacity,
             "symbol": {"mode": "fixed", "fixed": f"img/icons/marker/{symbol}.svg"},
             "symbolAlign": {"horizontal": "center", "vertical": "center"},
             "rotation": {"fixed": 0, "mode": "mod", "min": -360, "max": 360}}
    if text:
        style["text"] = {"field": text, "mode": "field", "fixed": ""}
        style["textConfig"] = {"fontSize": 12, "offsetX": 0, "offsetY": -14, "textAlign": "center",
                               "textBaseline": "middle"}
    return {"type": "markers", "name": name, "config": {"style": style, "showLegend": False},
            "location": {"mode": "coords", "latitude": "lat", "longitude": "lon"},
            "filterData": {"id": "byRefId", "options": ref}, "tooltip": True}


def override(field, props):
    return {"matcher": {"id": "byName", "options": field},
            "properties": [{"id": k, "value": v} for k, v in props.items()]}


# one colour per drone on the map (a string field is coloured through value mappings)
_PALETTE = ["#73bf69", "#f2cc0c", "#8ab8ff", "#ff780a", "#f2495c", "#5794f2", "#b877d9", "#ff9830",
            "#96d98d", "#ca95e5"]
DRONE_COLORS = [{"type": "value", "options": {f"uav{i}": {"color": c, "index": i}
                                              for i, c in enumerate(_PALETTE, start=1)}},
                {"type": "value", "options": {"uav0": {"color": "#fade2a", "index": 0}}}]


def mission_dashboard():
    _id[0] = 0
    P = []
    y = 0

    # -- overview -------------------------------------------------------------------
    P.append(row("ภาพรวมภารกิจ", y)); y += 1
    P.append(stat("Coverage", f"""
SELECT c.coverage_pct
  FROM search_area a, aq_coverage(a.area_id, 'flown', $swath_m) c
 WHERE a.area_id = aq_current_area({M})""", 0, y, 5, unit="percent", decimals=1,
        steps=thresholds((None, "orange"), (50, "yellow"), (90, "green")), no_value="ยังไม่พร้อม",
        description="พื้นที่ที่แนวบินจริงผ่าน / พื้นที่ค้นหา (C4, aq_coverage) · ความกว้างกล้องตั้งที่ตัวแปร swath_m"
                    " · \"ยังไม่พร้อม\" = ภารกิจนี้ยังไม่มีแผนบิน (search_area สร้างจากแผนที่อยู่ใน PX4)"))
    P.append(stat("ผู้ประสบภัยที่พบ", f"""
SELECT count(*) FROM persons WHERE mission_id = {M} AND status <> 'rejected'""", 5, y, 5,
        steps=thresholds((None, "text"), (1, "red")),
        description="จำนวนหมุด (คน) หลังรวมการตรวจพบที่ห่างกันไม่เกิน MERGE_RADIUS_M (C5)"))
    P.append(stat("การตรวจพบ", f"""
SELECT count(*) FROM survivors WHERE mission_id = {M}""", 10, y, 4,
        description="survivors ทั้งหมดก่อนรวม (หลายเฟรม / หลายลำต่อคน)"))
    P.append(stat("โดรนที่ส่งข้อมูล", f"""
SELECT count(*) FROM aq_drone_status({M}, interval '10 seconds')""", 14, y, 5,
        steps=thresholds((None, "red"), (1, "green")),
        description="โดรนที่มี telemetry เข้าฐานข้อมูลภายใน 10 วินาทีล่าสุด"))
    P.append(stat("message ถูกปฏิเสธ (1 ชม.)", """
SELECT count(*) FROM ingest_rejects WHERE received_at > now() - interval '1 hour'""", 19, y, 5,
        steps=thresholds((None, "green"), (1, "red")),
        description="message ที่ไม่ผ่าน schema ดูสาเหตุในตาราง ingest_rejects"))
    y += 4

    # -- map + drones -------------------------------------------------------------------
    P.append(row("แผนที่และสถานะโดรน", y)); y += 1
    map_targets = [
        target(f"""
SELECT lat, lon, CASE WHEN covered THEN 'ค้นแล้ว' ELSE 'ยังไม่ค้น' END AS covered, cell_row AS "แถว", cell_col AS "คอลัมน์"
  FROM aq_cell_coverage(aq_current_area({M}), $swath_m)""", "A"),
        target(f"""
SELECT ST_Y(p.geom) AS lat, ST_X(p.geom) AS lon, fp.drone_id
  FROM flight_paths fp
  LEFT JOIN search_area a ON a.area_id = aq_current_area({M}),
       -- a dot every 2 m, further apart on long plans
       LATERAL ST_DumpPoints(ST_Segmentize(fp.geom::geography, greatest(2, ST_Length(fp.geom::geography) / 600))::geometry) p
 WHERE fp.mission_id = {M} AND fp.kind = 'planned'
   AND (a.flown_from IS NULL OR fp.created_at >= a.flown_from)
   AND fp.version = (SELECT max(version) FROM flight_paths q
                      WHERE q.mission_id = fp.mission_id AND q.drone_id = fp.drone_id AND q.kind = 'planned')""", "B"),
        target(f"""
SELECT ST_Y(p.geom) AS lat, ST_X(p.geom) AS lon, fp.drone_id, p.path[1] AS "จุดที่"
  FROM flight_paths fp
  LEFT JOIN search_area a ON a.area_id = aq_current_area({M}),
       LATERAL ST_DumpPoints(fp.geom) p
 WHERE fp.mission_id = {M} AND fp.kind = 'planned'
   AND (a.flown_from IS NULL OR fp.created_at >= a.flown_from)
   AND fp.version = (SELECT max(version) FROM flight_paths q
                      WHERE q.mission_id = fp.mission_id AND q.drone_id = fp.drone_id AND q.kind = 'planned')""", "G"),
        target(f"""
SELECT DISTINCT ON (drone_id, time_bucket('1 second', ts)) lat, lon, drone_id
  FROM telemetry
 WHERE mission_id = {M} AND $__timeFilter(ts) AND (alt_rel IS NULL OR alt_rel >= 2)
 ORDER BY drone_id, time_bucket('1 second', ts), ts""", "C"),
        target(f"""
SELECT drone_id, lat, lon, round(battery_pct) AS "แบต %", nav_state AS "โหมด"
  FROM aq_drone_status({M}, interval '1 hour')""", "D"),
        target(f"""
SELECT lat, lon, n_detections AS "ตรวจพบ", round(max_conf::numeric, 2) AS "มั่นใจ", status
  FROM survivor_pins WHERE mission_id = {M} AND status <> 'rejected'""", "E"),
        target(f"""
SELECT lat, lon, label FROM ground_truth_persons WHERE mission_id = {M}""", "F"),
    ]
    layers = [
        markers("กริด (เขียว = ค้นแล้ว)", "A", 6, "#8e8e8e", "square", 0.6, color_field="covered"),
        markers("แนวบินตามแผน", "B", 1.5, "#ffffff", "circle", 0.9),
        markers("จุดบินตามแผน", "G", 5, "blue", "square", 0.8, color_field="drone_id"),
        markers("แนวบินจริง", "C", 3, "blue", "circle", 0.9, color_field="drone_id"),
        markers("ตำแหน่งจริงของคน (ground truth)", "F", 9, "#5794f2", "circle", 0.5),
        markers("ผู้ประสบภัย", "E", 12, "red", "triangle", 1.0, text="ตรวจพบ"),
        markers("โดรน", "D", 14, "blue", "circle", 1.0, text="drone_id", color_field="drone_id"),
    ]
    P.append(panel("geomap", "แผนที่ภารกิจ", 0, y, 14, 18, map_targets,
                   "กริดเปลี่ยนเป็นสีเขียวเมื่อแนวบินจริงผ่าน (D2) · เส้นขาว + สี่เหลี่ยม = แนวบินตามแผนที่อ่านกลับจาก PX4 · "
                   "สามเหลี่ยมแดง = หมุดผู้ประสบภัย ตัวเลข = จำนวนครั้งที่ตรวจพบ · วงกลมฟ้า = ตำแหน่งจริง (demo/F3)",
                   fieldConfig={"defaults": {"color": {"mode": "palette-classic-by-name"}},
                                "overrides": [override("drone_id", {"mappings": DRONE_COLORS}),
                                              override("covered", {"mappings": [{"type": "value", "options": {
                                    "ค้นแล้ว": {"color": "#00c853", "index": 0},
                                    "ยังไม่ค้น": {"color": "#8e8e8e", "index": 1}}}]})]},
                   options={"view": {"id": "fit", "lat": 0, "lon": 0, "zoom": 19, "allLayers": True,
                                     "padding": 10, "maxZoom": 19},
                            "controls": {"showZoom": True, "mouseWheelZoom": True, "showAttribution": True,
                                         "showScale": True, "showMeasure": True},
                            # Esri satellite like the Fleet map: Grafana's "default" basemap (CARTO) now shows
                            # "API KEY REQUIRED" tiles without a key (seen 2026-11-15)
                            "basemap": {"type": "xyz", "name": "Satellite", "config": {
                                "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/"
                                       "MapServer/tile/{z}/{y}/{x}",
                                "attribution": "Tiles © Esri"}},
                            "layers": layers, "tooltip": {"mode": "details"}}))

    P.append(panel("table", "สถานะโดรน", 14, y, 10, 7, [target(f"""
SELECT drone_id AS "โดรน", round(battery_pct) AS "แบต %", round(alt_rel::numeric, 1) AS "สูง (m)",
       round(speed_ms::numeric, 1) AS "เร็ว (m/s)", nav_state AS "โหมด", armed,
       landed AS "บนพื้น", gps_satellites AS "ดาวเทียม", health_ok AS "สุขภาพ",
       round(age_s::numeric, 1) AS "ล่าสุด (s)"
  FROM aq_drone_status({M}, interval '1 hour')""")],
        "ค่าล่าสุดของแต่ละลำ (D1) · ล่าสุด (s) = วินาทีตั้งแต่ข้อมูลเข้าฐานข้อมูล เกิน 5 = สัญญาณหาย",
        no_value="ไม่มีโดรนส่งข้อมูล",
        fieldConfig={"defaults": {"custom": {"align": "center", "minWidth": 50}},   # 10 columns fit (default 150)
                     "overrides": [
                         override("แบต %", {"custom.cellOptions": {"type": "color-background", "mode": "basic"},
                                            "color": {"mode": "thresholds"},
                                            "thresholds": thresholds((None, "red"), (20, "orange"), (40, "green"))}),
                         override("ล่าสุด (s)", {"custom.cellOptions": {"type": "color-text"},
                                                "color": {"mode": "thresholds"},
                                                "thresholds": thresholds((None, "green"), (5, "red"))}),
                         override("สุขภาพ", {"custom.cellOptions": {"type": "color-text"},
                                             "mappings": [{"type": "value", "options": {
                                                 "true": {"text": "OK", "color": "green", "index": 0},
                                                 "false": {"text": "FAULT", "color": "red", "index": 1}}}]})]},
        options={"showHeader": True, "cellHeight": "sm"}))
    P.append(timeseries("แบตเตอรี่", f"""
SELECT $__timeGroupAlias(ts, '2s'), drone_id AS metric, avg(battery_remaining) * 100 AS "แบต %"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(ts)
 GROUP BY 1, drone_id ORDER BY 1""", 14, y + 7, 10, 5, "percent", "D1", 0, 100))
    P.append(timeseries("ความสูง", f"""
SELECT $__timeGroupAlias(ts, '2s'), drone_id AS metric, avg(alt_rel) AS "สูง (m)"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(ts)
 GROUP BY 1, drone_id ORDER BY 1""", 14, y + 12, 10, 6, "lengthm", "D1"))
    y += 18

    P.append(panel("table", "หมุดผู้ประสบภัย", 0, y, 24, 6, [target(f"""
SELECT left(person_id::text, 8) AS "หมุด", status AS "สถานะ", n_detections AS "ตรวจพบ (ครั้ง)",
       round(max_conf::numeric, 2) AS "มั่นใจสูงสุด", round(lat::numeric, 6) AS lat, round(lon::numeric, 6) AS lon,
       first_ts AS "พบครั้งแรก", last_ts AS "เห็นล่าสุด", best_snapshot AS "ภาพหลักฐาน"
  FROM survivor_pins WHERE mission_id = {M} ORDER BY first_ts""")],
        "เปลี่ยนสถานะ: UPDATE persons SET status = 'confirmed' WHERE person_id = ... (หน้าจอยืนยันอยู่ใน Phase E)",
        no_value="ยังไม่พบผู้ประสบภัย",
        fieldConfig={"defaults": {}, "overrides": []}, options={"showHeader": True, "cellHeight": "sm"}))
    y += 6

    # -- power, GPS, health (same as the Fleet / MQTT section; Kafka fields since 2026-11-16) ------------
    P.append(row("แบตเตอรี่ · GPS · สุขภาพ · ภารกิจ (จาก uXRCE)", y)); y += 1
    P.append(per_drone_stat("GPS fix", "gps_fix_type", 0, y, 4,
        [(1, "ไม่มี fix", "red"), (2, "2D", "orange"), (3, "3D", "green"), (4, "DGPS", "green"),
         (5, "RTK float", "green"), (6, "RTK fixed", "green"), (8, "ประมาณค่า", "orange")],
        "PX4 vehicle_gnss fix ของแต่ละลำ (ค่าล่าสุด)"))
    P.append(per_drone_stat("ดาวเทียม GPS", "gps_satellites", 4, y, 4, [],
        "จำนวนดาวเทียมที่ใช้ (ค่าล่าสุด) · น้อยกว่า 6 = เหลือง น้อยกว่า 4 = แดง",
        steps=thresholds((None, "red"), (4, "orange"), (6, "green"))))
    P.append(per_drone_stat("สุขภาพ", "health_ok", 8, y, 4,
        [(1, "OK", "green"), (0, "FAULT", "red")],
        "FAULT = มี failsafe flag ร้ายแรงของ PX4 (attitude / position / altitude / velocity invalid, GNSS lost, "
        "แบตเสีย, failure detector) · รายชื่อ flag อยู่ในตารางด้านล่าง"))
    P.append(per_drone_stat("บนพื้น / บิน", "landed", 12, y, 4,
        [(1, "บนพื้น", "blue"), (0, "กำลังบิน", "green")], "PX4 vehicle_land_detected.landed"))
    P.append(per_drone_stat("CPU (PX4)", "round(cpu_load)", 16, y, 4, [],
        "PX4 cpuload (%) · เกิน 80 = แดง", steps=thresholds((None, "green"), (60, "orange"), (80, "red")),
        unit="percent"))
    P.append(per_drone_stat("ภารกิจ", "CASE WHEN mission_total > 0 THEN round(100.0 * (mission_seq + 1) / "
                            "mission_total) END", 20, y, 4, [],
        "waypoint ปัจจุบัน / ทั้งหมด ของภารกิจที่อัปโหลด (PX4 mission_result) · ว่าง = ไม่มีภารกิจ",
        unit="percent", no_value="ไม่มีภารกิจ"))
    y += 4
    P.append(timeseries("แรงดันแบตเตอรี่", f"""
SELECT $__timeGroupAlias(ts, '2s'), drone_id AS metric, avg(battery_voltage) AS "V"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(ts) AND battery_voltage IS NOT NULL
 GROUP BY 1, drone_id ORDER BY 1""", 0, y, 8, 7, "volt", "battery_status voltage_v"))
    P.append(timeseries("ดาวเทียม GPS", f"""
SELECT $__timeGroupAlias(ts, '2s'), drone_id AS metric, max(gps_satellites) AS "ดวง"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(ts) AND gps_satellites IS NOT NULL
 GROUP BY 1, drone_id ORDER BY 1""", 8, y, 8, 7, "none", "satellites_used", 0))
    P.append(timeseries("ความแม่นยำ GPS (eph / epv)", f"""
SELECT $__timeGroupAlias(ts, '2s'), drone_id || ' eph' AS metric, avg(gps_eph) AS "m"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(ts) AND gps_eph IS NOT NULL GROUP BY 1, drone_id
UNION ALL
SELECT $__timeGroupAlias(ts, '2s'), drone_id || ' epv' AS metric, avg(gps_epv) AS "m"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(ts) AND gps_epv IS NOT NULL GROUP BY 1, drone_id
 ORDER BY 1""", 16, y, 8, 7, "lengthm", "eph = แนวนอน, epv = แนวตั้ง (เมตร) · ยิ่งน้อยยิ่งแม่น", 0))
    y += 7
    P.append(panel("table", "failsafe flags ที่ทำงานอยู่", 0, y, 24, 4, [target(f"""
SELECT drone_id AS "โดรน", CASE WHEN health_ok THEN 'OK' WHEN health_ok = false THEN 'FAULT' END AS "สุขภาพ",
       coalesce(array_to_string(failsafe_flags, ', '), '-') AS "flags (PX4 failsafe_flags)"
  FROM aq_drone_status({M}, interval '1 hour')""")],
        "flag ที่เป็นจริงตอนนี้ · บนพื้นใน SITL ปกติจะเห็น auto_mission_missing / manual_control_signal_lost / "
        "offboard_control_signal_lost — ไม่ใช่ความผิดปกติ",
        no_value="ไม่มีโดรนส่งข้อมูล",
        fieldConfig={"defaults": {}, "overrides": [
            override("สุขภาพ", {"custom.cellOptions": {"type": "color-text"}, "mappings": [
                {"type": "value", "options": {"OK": {"color": "green", "index": 0},
                                              "FAULT": {"color": "red", "index": 1}}}]}),
            override("โดรน", {"custom.width": 90}), override("สุขภาพ", {"custom.width": 90})]},
        options={"showHeader": True, "cellHeight": "sm"}))
    y += 4
    P.append(panel("table", "ข้อความจาก PX4 (events)", 0, y, 12, 8, [target(f"""
SELECT ts AS "เวลา", drone_id AS "โดรน", level AS "ระดับ", text AS "ข้อความ"
  FROM events WHERE mission_id = {M} AND $__timeFilter(ts)
 ORDER BY ts DESC LIMIT 200""")],
        "PX4 mavlink_log (= STATUSTEXT ของฝั่ง MQTT) ผ่าน Kafka topic events · เช่น Takeoff / Landing detected, failsafe",
        no_value="ยังไม่มีข้อความ",
        fieldConfig={"defaults": {}, "overrides": [
            override("ระดับ", {"custom.width": 90, "custom.cellOptions": {"type": "color-text"}, "mappings": [
                {"type": "value", "options": {
                    **{lv: {"color": "red", "index": i} for i, lv in enumerate(("emergency", "alert", "critical", "error"))},
                    "warning": {"color": "orange", "index": 4}, "notice": {"color": "blue", "index": 5},
                    "info": {"color": "text", "index": 6}, "debug": {"color": "#8e8e8e", "index": 7}}}]}),
            override("โดรน", {"custom.width": 70}), override("เวลา", {"custom.width": 170})]},
        options={"showHeader": True, "cellHeight": "sm"}))
    P.append(timeseries("waypoint ของภารกิจ", f"""
SELECT $__timeGroupAlias(ts, '2s'), drone_id AS metric, max(mission_seq + 1) AS "waypoint"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(ts) AND mission_total > 0
 GROUP BY 1, drone_id ORDER BY 1""", 12, y, 12, 8, "none", "waypoint ปัจจุบัน (1 = จุดแรก) ของแต่ละลำ", 0))
    y += 8

    # -- cameras --------------------------------------------------------------------------
    P.append(row("กล้อง (สด จาก Kafka image-frames)", y)); y += 1
    P.append(panel("text", "", 0, y, 24, 11, [],
                   "ภาพเดียวกับที่ AI Detection อ่าน · ตั้งที่อยู่ service ที่ตัวแปร stream_url",
                   options={"mode": "html", "content":
                            '<iframe src="$stream_url/?minw=280" '
                            'style="width:100%;height:100%;border:0;background:#111217"></iframe>'},
                   datasource=None))
    y += 11

    # -- pipeline health (D3) -------------------------------------------------------------
    P.append(row("สุขภาพ pipeline (D3)", y)); y += 1
    P.append(timeseries("ความหน่วงโดรน → ฐานข้อมูล", f"""
SELECT $__timeGroupAlias(received_at, '10s'),
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY extract(epoch FROM received_at - coalesce(sent_at, ts)) * 1000) AS "p50",
       percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM received_at - coalesce(sent_at, ts)) * 1000) AS "p95"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(received_at)
 GROUP BY 1 ORDER BY 1""", 0, y, 12, 7, "ms",
        "received_at − sent_at ของ telemetry ทุก 10 วินาที (bridge → Kafka → ingestion → ฐานข้อมูล, นาฬิกาจริงทั้งคู่ 0008)"
        " · ไม่ใช้ ts เพราะใน Gazebo ts เป็นเวลา sim ที่ช้ากว่านาฬิกาจริงเมื่อ RTF < 1 · แถวเก่าก่อน 0008 ใช้ ts"))
    P.append(timeseries("telemetry ที่เข้าฐานข้อมูลต่อลำ", f"""
SELECT $__timeGroupAlias(received_at, '10s'), drone_id AS metric, count(*) / 10.0 AS "Hz"
  FROM telemetry WHERE mission_id = {M} AND $__timeFilter(received_at)
 GROUP BY 1, drone_id ORDER BY 1""", 12, y, 12, 7, "hertz",
        "ควรเป็น ~10 Hz ต่อลำ (A2) · ต่ำกว่านั้น = ข้อมูลหายระหว่างทาง (D3 loss rate)", 0))

    variables = [
        {"name": "mission_id", "label": "ภารกิจ", "type": "query", "datasource": DS,
         "query": "SELECT 'latest' AS __value, 'ล่าสุด (สด)' AS __text UNION ALL (SELECT mission_id::text, coalesce(name, left(mission_id::text, 8)) || ' · ' || "
                  "coalesce(to_char(last_ts AT TIME ZONE 'Asia/Bangkok', 'DD Mon HH24:MI'), 'no data') "
                  "FROM missions ORDER BY last_ts DESC NULLS LAST LIMIT 50)",
         "refresh": 2, "sort": 0, "includeAll": False, "multi": False,
         "current": {"text": "ล่าสุด (สด)", "value": "latest"}, "options": [],
         "hide": 0},
        {"name": "swath_m", "label": "ความกว้างกล้อง (m)", "type": "custom", "query": "0,30,70",
         "current": {"text": "0", "value": "0"}, "options": [], "hide": 0, "includeAll": False, "multi": False,
         "description": "0 = นับช่องที่เส้นบินผ่าน (C4, ค่าเริ่มต้น) · 70 = ภาพกว้างจริงที่ความสูง 30 m (HFOV 100°)"},
        {"name": "stream_url", "label": "ที่อยู่กล้อง", "type": "textbox", "query": "http://localhost:8090",
         "current": {"text": "http://localhost:8090", "value": "http://localhost:8090"}, "options": [],
         "hide": 0, "description": "เครื่องอื่นให้ใส่ IP ของ ground station เช่น http://192.168.1.10:8090"},
    ]
    return {
        "uid": "aquarius-mission", "title": "Aquarius — Mission monitor", "tags": ["aquarius", "phase-d"],
        "timezone": "browser", "editable": True, "graphTooltip": 1, "schemaVersion": 39, "version": 1,
        "refresh": "2s", "time": {"from": "now-30m", "to": "now"},
        "timepicker": {"refresh_intervals": ["1s", "2s", "5s", "10s", "30s", "1m"]},
        "templating": {"list": variables}, "annotations": {"list": []}, "links": [], "panels": P,
    }


def main():
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "mission.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(mission_dashboard(), f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
