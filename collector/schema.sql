ALTER TABLE solar ADD COLUMN IF NOT EXISTS details jsonb;
ALTER TABLE solar ADD COLUMN IF NOT EXISTS meters jsonb;
CREATE TABLE IF NOT EXISTS solar_config (
  id integer PRIMARY KEY CHECK (id=1), serials text[] NOT NULL, expires timestamptz
);

-- Split measured intervals at hour boundaries. Never extrapolate across an outage.
CREATE OR REPLACE FUNCTION solar_samples(lo timestamptz, hi timestamptz)
RETURNS TABLE(t timestamptz, hours float8, pv float8, home float8, direct float8,
              bought float8, sold float8, inverters jsonb, details jsonb)
LANGUAGE sql STABLE AS $$
  WITH pairs AS (
    SELECT s.*, lead(ts) OVER (ORDER BY ts) AS finish
    FROM solar s WHERE ts BETWEEN lo - interval '3 minutes' AND hi + interval '3 minutes'
  ), spans AS (
    SELECT *, greatest(lo,ts) AS a, least(hi,finish) AS b
    FROM pairs WHERE finish-ts <= interval '3 minutes' AND finish>lo AND ts<hi
  )
  SELECT greatest(a,h), extract(epoch FROM least(b,h+interval '1 hour')-greatest(a,h))::float8/3600,
         pv,home,direct, CASE WHEN grid IS NOT NULL THEN greatest(0,grid) END,
         CASE WHEN grid IS NOT NULL THEN greatest(0,-grid) END,inverters,details
  FROM spans CROSS JOIN LATERAL generate_series(date_trunc('hour',a,'UTC'),b,interval '1 hour') AS x(h)
  WHERE h<b
$$;

CREATE OR REPLACE VIEW solar_layout AS
SELECT pos::int AS slot, serial FROM solar_config
CROSS JOIN LATERAL unnest(serials) WITH ORDINALITY AS u(serial,pos);

CREATE OR REPLACE VIEW solar_live AS
WITH latest AS (SELECT * FROM solar ORDER BY ts DESC LIMIT 1),
readings AS (
 SELECT slot,serial,ts,pv,(inverters->>serial)::float8 AS watts,
        details->serial AS info,
        to_timestamp(nullif(details->serial->>'last_report_date','0')::float8) AS reported
 FROM solar_layout LEFT JOIN latest ON true
), status AS (
 SELECT *, coalesce(ts>now()-interval '3 minutes' AND watts IS NOT NULL
       AND reported>now()-interval '30 minutes',false) AS fresh FROM readings
), peers AS (
 SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY watts) AS median_w
 FROM status WHERE fresh HAVING count(*)>=4
)
SELECT status.*, median_w,
 CASE WHEN fresh AND median_w>=30 AND pv>=240 THEN 100*watts/median_w END AS performance
FROM status LEFT JOIN peers ON true;

GRANT SELECT ON solar_config, solar_layout, solar_live TO viewer;
GRANT EXECUTE ON FUNCTION solar_samples(timestamptz,timestamptz) TO viewer;
