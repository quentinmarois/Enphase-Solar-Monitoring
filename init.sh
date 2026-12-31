#!/bin/bash
psql -v ON_ERROR_STOP=1 --username postgres --set=pass="$VIEW_PASSWORD" <<'SQL'
CREATE ROLE viewer LOGIN PASSWORD :'pass';
CREATE TABLE solar (
  ts timestamptz PRIMARY KEY DEFAULT now(),
  pv double precision NOT NULL,
  lifetime_wh double precision,
  home double precision,
  grid double precision,
  direct double precision,
  inverters jsonb NOT NULL
);
GRANT SELECT ON solar TO viewer;
SQL
