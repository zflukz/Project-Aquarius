-- 0012 Planned path + coverage of real flights (Mission monitor), from the plan PX4 holds.
--
-- mavlink_mqtt.py reads every new mission back from PX4 -> MQTT -> Telegraf table "plan"
-- (time, fleet, drone, n, path = [[seq, lat, lon], ...]). aq_sync_plans(), called by ingestion every 2 s, copies a new
-- plan to flight_paths (kind 'planned', next version) of the mission the drone is sending telemetry for, and makes the
-- search area + grid from the planned paths, because the drawn polygon never reaches this database.
-- An area made with aq_create_search_area() always wins: then no automatic one is made.

-- set = area made by aq_sync_plans: only what was flown since this plan was uploaded counts as covered
-- (one mission_id lasts as long as the telemetry container, so it can hold several flights). NULL = whole mission.
ALTER TABLE search_area ADD COLUMN IF NOT EXISTS flown_from TIMESTAMPTZ;

CREATE OR REPLACE FUNCTION aq_coverage(
    p_area      UUID,
    p_source    TEXT DEFAULT 'flown',
    p_swath_m   DOUBLE PRECISION DEFAULT 0,
    p_min_alt_m REAL DEFAULT 2)
RETURNS TABLE (area_m2 DOUBLE PRECISION, covered_m2 DOUBLE PRECISION, coverage_pct DOUBLE PRECISION,
               cells_total INTEGER, cells_covered INTEGER)
LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_srid    INTEGER;
    v_area    geometry;
    v_mission UUID;
    v_from    TIMESTAMPTZ;
    v_kind    TEXT;
    v_foot    geometry;
BEGIN
    SELECT aq_utm_srid(a.geom), ST_Transform(a.geom, aq_utm_srid(a.geom)), a.mission_id, a.flown_from
      INTO v_srid, v_area, v_mission, v_from
      FROM search_area a WHERE a.area_id = p_area;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'search_area % not found', p_area;
    END IF;

    IF p_source = 'flown' THEN
        SELECT ST_Union(ST_Transform(f.geom, v_srid)) INTO v_foot
          FROM aq_flown_paths(v_mission, p_min_alt_m, v_from) f;
    ELSIF p_source IN ('planned', 'saved') THEN
        v_kind := CASE p_source WHEN 'planned' THEN 'planned' ELSE 'flown' END;
        SELECT ST_Union(ST_Transform(fp.geom, v_srid)) INTO v_foot
          FROM flight_paths fp
         WHERE fp.mission_id = v_mission AND fp.kind = v_kind
           AND (v_from IS NULL OR v_kind <> 'planned' OR fp.created_at >= v_from)
           AND fp.version = (SELECT max(q.version) FROM flight_paths q
                              WHERE q.mission_id = fp.mission_id AND q.drone_id = fp.drone_id AND q.kind = v_kind);
    ELSE
        RAISE EXCEPTION 'p_source must be flown, planned or saved (got %)', p_source;
    END IF;

    IF v_foot IS NOT NULL AND p_swath_m > 0 THEN
        v_foot := ST_Buffer(v_foot, p_swath_m / 2);
    END IF;
    v_foot := ST_Transform(v_foot, 4326);       -- back to 4326 so the GiST index on grid_cells is used

    RETURN QUERY
    SELECT ST_Area(v_area),
           cov.m2,
           CASE WHEN ST_Area(v_area) > 0 THEN round((100 * cov.m2 / ST_Area(v_area))::numeric, 2)::double precision END,
           (SELECT count(*)::int FROM grid_cells g WHERE g.area_id = p_area),
           cov.n
    FROM (SELECT COALESCE(sum(ST_Area(ST_Transform(c.geom, v_srid))), 0)::double precision AS m2,
                 count(*)::int AS n
            FROM grid_cells c
           WHERE c.area_id = p_area
             AND v_foot IS NOT NULL
             AND ST_Intersects(c.geom, v_foot)) cov;
END $$;

CREATE OR REPLACE FUNCTION aq_cell_coverage(
    p_area      UUID,
    p_swath_m   DOUBLE PRECISION DEFAULT 0,
    p_min_alt_m REAL DEFAULT 2)
RETURNS TABLE (cell_row INTEGER, cell_col INTEGER, lat DOUBLE PRECISION, lon DOUBLE PRECISION, covered BOOLEAN)
LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_srid    INTEGER;
    v_mission UUID;
    v_from    TIMESTAMPTZ;
    v_foot    geometry;
BEGIN
    SELECT aq_utm_srid(a.geom), a.mission_id, a.flown_from INTO v_srid, v_mission, v_from
      FROM search_area a WHERE a.area_id = p_area;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT ST_Union(ST_Transform(f.geom, v_srid)) INTO v_foot
      FROM aq_flown_paths(v_mission, p_min_alt_m, v_from) f;
    IF v_foot IS NOT NULL AND p_swath_m > 0 THEN
        v_foot := ST_Buffer(v_foot, p_swath_m / 2);
    END IF;
    v_foot := ST_Transform(v_foot, 4326);
    RETURN QUERY
    SELECT c.cell_row, c.cell_col,
           ST_Y(ST_PointOnSurface(c.geom)), ST_X(ST_PointOnSurface(c.geom)),
           COALESCE(v_foot IS NOT NULL AND ST_Intersects(c.geom, v_foot), FALSE)
      FROM grid_cells c
     WHERE c.area_id = p_area;
END $$;

-- Area that a set of planned paths searches: every line widened to its neighbour and the gaps closed.
-- Line spacing = short legs of the lawnmower (25th percentile of the leg lengths, 2-20 m).
CREATE OR REPLACE FUNCTION aq_plan_area(p_paths geometry[], OUT geom geometry, OUT spacing_m DOUBLE PRECISION)
LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_srid INTEGER := aq_utm_srid(ST_Collect(p_paths));
    v_m    geometry := ST_Transform(ST_Collect(p_paths), v_srid);
BEGIN
    SELECT LEAST(20, GREATEST(2, percentile_cont(0.25) WITHIN GROUP (ORDER BY ST_Length(s.geom)))) INTO spacing_m
      FROM ST_DumpSegments(v_m) s WHERE ST_Length(s.geom) > 1;
    spacing_m := COALESCE(spacing_m, 5);
    -- square corners (mitre): a rectangle stays a rectangle, so its corner cells can be covered
    geom := ST_Buffer(ST_Buffer(v_m, spacing_m, 'join=mitre endcap=square'), -spacing_m / 2, 'join=mitre');
    IF GeometryType(geom) <> 'POLYGON' THEN      -- regions far apart: one polygon around all of them
        geom := ST_ConvexHull(geom);
    END IF;
    geom := ST_Transform(geom, 4326);
END $$;

-- Returns the number of new planned paths stored.
CREATE OR REPLACE FUNCTION aq_sync_plans()
RETURNS INTEGER LANGUAGE plpgsql AS $$
DECLARE
    v_new   INTEGER := 0;
    v_t0    TIMESTAMPTZ;
    v_paths geometry[];
    v_area  UUID;
    v_geom  geometry;
    v_space DOUBLE PRECISION;
    p       RECORD;
BEGIN
    IF to_regclass('public.plan') IS NULL THEN   -- Telegraf makes it with the first plan (never with TELEMETRY_PATH=kafka)
        RETURN 0;
    END IF;
    FOR p IN
        SELECT 'uav' || q.drone AS drone_id, q.time, q.path, t.mission_id
          FROM (SELECT DISTINCT ON (drone) drone, time, n, path FROM plan
                 WHERE drone ~ '^[0-9]+$' AND time > now() - interval '1 day'
                 ORDER BY drone, time DESC) q
          CROSS JOIN LATERAL (SELECT x.mission_id, x.received_at FROM telemetry x
                               WHERE x.drone_id = 'uav' || q.drone ORDER BY x.ts DESC LIMIT 1) t
          JOIN missions m ON m.mission_id = t.mission_id
         WHERE q.n >= 2 AND q.path IS NOT NULL
           AND t.received_at > now() - interval '1 minute'          -- the drone is in this mission now
           AND q.time > m.first_ts - interval '5 minutes'           -- not a plan left from an earlier session
           AND NOT EXISTS (SELECT 1 FROM flight_paths f WHERE f.mission_id = t.mission_id AND f.kind = 'planned'
                             AND f.drone_id = 'uav' || q.drone AND f.created_at >= q.time)
    LOOP
        INSERT INTO drones (drone_id) VALUES (p.drone_id) ON CONFLICT (drone_id) DO NOTHING;
        INSERT INTO flight_paths (mission_id, drone_id, kind, version, geom, created_at)
        SELECT p.mission_id, p.drone_id, 'planned',
               COALESCE((SELECT max(version) FROM flight_paths f WHERE f.mission_id = p.mission_id
                            AND f.drone_id = p.drone_id AND f.kind = 'planned'), 0) + 1,
               ST_SetSRID(ST_MakeLine(ST_MakePoint((w->>2)::float8, (w->>1)::float8) ORDER BY o), 4326), p.time
          FROM jsonb_array_elements(p.path::jsonb) WITH ORDINALITY AS e(w, o);
        v_new := v_new + 1;

        CONTINUE WHEN EXISTS (SELECT 1 FROM search_area a WHERE a.mission_id = p.mission_id AND a.flown_from IS NULL);
        -- drones of one flight get their plans within seconds: newest path of every drone in the last 30 s
        SELECT min(b.created_at), array_agg(b.geom) INTO v_t0, v_paths
          FROM (SELECT DISTINCT ON (f.drone_id) f.created_at, f.geom FROM flight_paths f
                 WHERE f.mission_id = p.mission_id AND f.kind = 'planned'
                   AND f.created_at BETWEEN p.time - interval '30 seconds' AND p.time + interval '30 seconds'
                 ORDER BY f.drone_id, f.version DESC) b;
        SELECT g.geom, g.spacing_m INTO v_geom, v_space FROM aq_plan_area(v_paths) g;
        -- this flight's area was made from fewer drones a moment ago: replace it
        DELETE FROM search_area a WHERE a.mission_id = p.mission_id AND a.flown_from >= p.time - interval '30 seconds';
        INSERT INTO search_area (mission_id, name, cell_size_m, geom, flown_from, created_at)
        VALUES (p.mission_id, 'from flight plan',
                GREATEST(v_space, sqrt(ST_Area(v_geom::geography) / 2500)),   -- at most ~2500 cells on the map
                v_geom, v_t0, clock_timestamp())
        RETURNING area_id INTO v_area;
        PERFORM aq_make_grid(v_area);
    END LOOP;
    RETURN v_new;
END $$;
