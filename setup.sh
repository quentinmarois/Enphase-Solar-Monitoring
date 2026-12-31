#!/bin/bash
set -eu
cd "$(dirname "$0")"
command -v openssl >/dev/null
umask 077
if [ ! -e .env ]; then
  for key in DB_PASSWORD VIEW_PASSWORD ADMIN_PASSWORD; do
    secret=$(openssl rand -hex 20)
    echo "$key=$secret"
  done > .env
fi
if [ -z "${ENVOY_TOKEN:-}" ] && ! grep -q '^ENVOY_TOKEN=.' .env; then
  read -rsp 'Paste Enphase owner token and press Enter: ' ENVOY_TOKEN
  echo
  test -n "$ENVOY_TOKEN"
  printf '\nENVOY_TOKEN=%s\n' "$ENVOY_TOKEN" >> .env
fi
docker compose up -d --build
grep '^ADMIN_PASSWORD=' .env
echo 'Checking for a recent reading...'
for attempt in {1..18}; do
  if docker compose exec -T db psql -U postgres -Atc "SELECT 1 FROM solar WHERE ts > now() - interval '3 minutes' LIMIT 1" | grep -q 1; then
    docker compose exec -T db psql -U postgres -c 'SELECT ts,pv,home,grid,direct,lifetime_wh FROM solar ORDER BY ts DESC LIMIT 1'
    exit 0
  fi
  sleep 5
done
docker compose logs --tail 15 collector
echo 'No recent samples. Check the collector logs above.'
exit 1
