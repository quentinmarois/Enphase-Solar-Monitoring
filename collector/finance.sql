CREATE TABLE IF NOT EXISTS solar_tariff (
  effective date, direction text, price numeric NOT NULL, status text NOT NULL,
  PRIMARY KEY(direction,effective)
);
CREATE TABLE IF NOT EXISTS solar_history (
  day date PRIMARY KEY CHECK(day < DATE '2027-01-01'),
  pv numeric NOT NULL, sold numeric NOT NULL, bought numeric
);
CREATE TABLE IF NOT EXISTS solar_linky (reading date PRIMARY KEY, injection numeric NOT NULL);
INSERT INTO solar_linky VALUES ('2027-01-01',6447) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS solar_hour (
  ts timestamptz PRIMARY KEY, pv float8, sold float8, bought float8, direct float8,
  metered_hours float8
);

-- Recompute the last occupied hour so a pair straddling midnight is captured.
CREATE OR REPLACE FUNCTION refresh_solar_hour() RETURNS void LANGUAGE sql AS $$
  INSERT INTO solar_hour
  SELECT date_trunc('hour',t,'UTC'), sum(pv*hours)/1000, sum(sold*hours)/1000,
         sum(bought*hours)/1000, sum(direct*hours)/1000,
         sum(hours) FILTER (WHERE sold IS NOT NULL)
  FROM solar_samples(coalesce((SELECT max(ts) FROM solar_hour),
                     timestamptz '2027-01-01 00:00 Europe/Paris'),now())
  GROUP BY 1
  ON CONFLICT(ts) DO UPDATE SET pv=excluded.pv,sold=excluded.sold,
    bought=excluded.bought,direct=excluded.direct,metered_hours=excluded.metered_hours
$$;
REVOKE EXECUTE ON FUNCTION refresh_solar_hour() FROM PUBLIC;

CREATE OR REPLACE VIEW solar_prices AS
SELECT *, lead(effective,1,'infinity'::date) OVER
 (PARTITION BY direction ORDER BY effective) AS until_day FROM solar_tariff;

CREATE OR REPLACE FUNCTION solar_money(pricing text)
RETURNS TABLE(ts timestamptz, day date, pv float8, sold float8, bought float8,
 direct float8, savings float8, revenue float8, benefit float8, baseline float8,
 potential float8, estimated boolean, metered_hours float8, buy_rate float8, sell_rate float8)
LANGUAGE sql STABLE AS $$
 WITH energy AS (
   SELECT day::timestamp AT TIME ZONE 'Europe/Paris' AS ts,day,
          pv::float8,sold::float8,bought::float8,(pv-sold)::float8 AS direct,NULL::float8 AS metered_hours
   FROM solar_history
   UNION ALL
   SELECT ts,(ts AT TIME ZONE 'Europe/Paris')::date,pv,sold,bought,direct,metered_hours
   FROM solar_hour
 ), priced AS (
   SELECT e.*,CASE WHEN pricing='current' THEN (now() AT TIME ZONE 'Europe/Paris')::date
                   ELSE e.day END AS rate_day FROM energy e
 )
 SELECT e.ts,e.day,e.pv,e.sold,e.bought,e.direct,e.direct*i.price::float8,e.sold*x.price::float8,
        e.direct*i.price::float8+e.sold*x.price::float8,(e.bought+e.direct)*i.price::float8,
        e.sold*greatest(0,i.price-x.price)::float8,
        i.status='estimated' OR x.status='estimated',e.metered_hours,i.price::float8,x.price::float8
 FROM priced e
 JOIN solar_prices i ON i.direction='import' AND e.rate_day>=i.effective AND e.rate_day<i.until_day
 JOIN solar_prices x ON x.direction='export' AND e.rate_day>=x.effective AND e.rate_day<x.until_day
$$;
GRANT SELECT ON solar_tariff,solar_prices,solar_history,solar_linky,solar_hour TO viewer;
GRANT EXECUTE ON FUNCTION solar_money(text) TO viewer;
