-- Migration 0012 checks: "plan" (read back from PX4) -> flight_paths, search area, coverage (run by phase_c_check.sh).
\set ON_ERROR_STOP on
SET client_min_messages = notice;
\pset tuples_only on
\pset format unaligned

CREATE OR REPLACE FUNCTION pg_temp.check(ok BOOLEAN, what TEXT) RETURNS VOID LANGUAGE plpgsql AS $$
BEGIN
    IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FAIL %', what; END IF;
    RAISE NOTICE 'PASS %', what;
END $$;
CREATE OR REPLACE FUNCTION pg_temp.ll(e DOUBLE PRECISION, n DOUBLE PRECISION) RETURNS geometry
LANGUAGE sql IMMUTABLE AS $$ SELECT ST_Transform(ST_SetSRID(ST_MakePoint(e, n), 32647), 4326) $$;
-- lawnmower: 6 lines of 40 m, 5 m apart, from (e0, 1587000) -> the area is 45 x 30 m
CREATE OR REPLACE FUNCTION pg_temp.wp(e0 DOUBLE PRECISION) RETURNS TABLE (o INT, g geometry) LANGUAGE sql AS $$
    SELECT 2 * i + k, pg_temp.ll(e0 + CASE WHEN (i + k) % 2 = 0 THEN 0 ELSE 40 END, 1587000 + 5 * i)
      FROM generate_series(0, 5) i, generate_series(0, 1) k $$;
CREATE OR REPLACE FUNCTION pg_temp.path(e0 DOUBLE PRECISION) RETURNS TEXT LANGUAGE sql AS $$
    SELECT jsonb_agg(jsonb_build_array(2 * o, ST_Y(g), ST_X(g)) ORDER BY o)::text FROM pg_temp.wp(e0) $$;

SELECT pg_temp.check(aq_sync_plans() = 0, '0012 no plan table yet: nothing to do');
CREATE TABLE plan (time timestamptz NOT NULL, drone text, fleet text, n float8, path text);
\set m 'e0000000-0000-4000-8000-000000000001'
INSERT INTO missions (mission_id, first_ts) VALUES (:'m', now() - interval '10 minutes');
INSERT INTO drones (drone_id) VALUES ('uav921'), ('uav922') ON CONFLICT DO NOTHING;
-- an earlier flight of the same mission over the same place: must not count for the new plan
INSERT INTO telemetry (ts, drone_id, mission_id, lat, lon, alt_rel)
SELECT now() - interval '8 minutes' + o * interval '1 second', 'uav921', :'m', ST_Y(g), ST_X(g), 40 FROM pg_temp.wp(690000);
INSERT INTO telemetry (ts, drone_id, mission_id, lat, lon, alt_rel)
SELECT now(), d, :'m', ST_Y(pg_temp.ll(690000, 1587000)), ST_X(pg_temp.ll(690000, 1587000)), 0
  FROM unnest(ARRAY['uav921', 'uav922']) d;

INSERT INTO plan VALUES (now() - interval '65 seconds', '921', 'sim', 0, '[]'),
                        (now() - interval '60 seconds', '921', 'sim', 12, pg_temp.path(690000));
SELECT pg_temp.check(aq_sync_plans() = 1, '0012 new plan stored');
SELECT pg_temp.check(aq_sync_plans() = 0, '0012 same plan is not stored twice');
INSERT INTO plan VALUES (now() - interval '58 seconds', '922', 'sim', 12, pg_temp.path(690045));
SELECT pg_temp.check(aq_sync_plans() = 1, '0012 second drone of the flight');
SELECT pg_temp.check(count(*) = 1, '0012 one area for both drones') FROM search_area WHERE mission_id = :'m';
SELECT pg_temp.check(abs(area_m2 - 90 * 30) < 30 AND coverage_pct = 0,
                     format('0012 area = both regions, 0 %% before the flight (got %s m2, %s %%)', round(area_m2), coverage_pct))
  FROM aq_coverage(aq_current_area(:'m'));
SELECT pg_temp.check(coverage_pct > 99, format('0012 the plan covers its area (got %s %%)', coverage_pct))
  FROM aq_coverage(aq_current_area(:'m'), 'planned');
INSERT INTO telemetry (ts, drone_id, mission_id, lat, lon, alt_rel)
SELECT now() - interval '40 seconds' + o * interval '1 second', 'uav921', :'m', ST_Y(g), ST_X(g), 40 FROM pg_temp.wp(690000);
SELECT pg_temp.check(coverage_pct BETWEEN 49 AND 56, format('0012 one of two drones flown: about half (got %s %%)', coverage_pct))
  FROM aq_coverage(aq_current_area(:'m'));
INSERT INTO plan VALUES (now() - interval '5 seconds', '921', 'sim', 12, pg_temp.path(690000));
SELECT pg_temp.check(aq_sync_plans() = 1, '0012 next flight, same path: new version');
SELECT pg_temp.check(c.coverage_pct = 0 AND abs(c.area_m2 - 45 * 30) < 20, '0012 next flight starts at 0 %, area of its drone only')
  FROM aq_coverage(aq_current_area(:'m')) c;
DROP TABLE plan;

\echo ALL PLAN CHECKS PASSED
