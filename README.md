# Enphase Solar Monitoring

## Dockhand on Raspberry Pi 5

Use the full repository as a Git stack with `compose.yaml` at its root. The collector builds from ./collector and the database and Grafana mount files from the checkout. The Pi must have access to those paths and to 10.1.40.3. Skip setup.sh when using Dockhand.

All storage uses bind mounts. Before first deployment, prepare the directories on the Pi. If you change ENPHASE_DATA_DIR in Dockhand, use the same absolute path below.

```bash
sudo install -d -m 700 /srv/enphase/postgres
sudo install -d -m 750 -o 472 -g 0 /srv/enphase/grafana
```

1. Sign in at https://entrez.enphaseenergy.com/ with the system owner account. Generate a local access token for the gateway serial number.
2. Set stack environment variables using .env.example as a template. Paste the raw token into ENVOY_TOKEN without a Bearer prefix. Generate three distinct random passwords for DB_PASSWORD (PostgreSQL), VIEW_PASSWORD (Grafana database reader) and ADMIN_PASSWORD (initial Grafana admin). ENVOY_HOST defaults to 10.1.40.3.
3. Deploy and look for `Saved PV=` in the collector logs. Open http://PI-IP:3000 and log in as admin with ADMIN_PASSWORD. Keep Grafana on the trusted LAN. The gateway client accepts its self-signed certificate without verifying its identity.

## What to expect

- The collector uses pyenphase 6.2.1 to read local data roughly once a minute. It retries failed connections. Collection starts at installation. PostgreSQL keeps all samples in the postgres directory.
- Positive grid watts mean import. Negative means export. With no battery, direct use is the smaller of production and household load. Without consumption metering, home, grid and direct use stay empty. Compare the first readings against the Enphase app during daylight to check meter orientation.
- Microinverter serial numbers appear automatically. Last reports may be older than the site readings. Check the inverter count with `docker compose logs --tail 10 collector`.
- Daily kWh uses the difference between the highest and lowest lifetime Wh observed each Paris calendar day. The first day, outages, stalled counters and resets can distort totals. Two readings are needed. Grafana's 30-day panel override applies to relative dashboard ranges.

## Maintenance

To renew the token, update ENVOY_TOKEN in Dockhand and redeploy to recreate the collector. Keep passwords stable across redeployments. Existing database and Grafana directories retain their initialized credentials.

Run `docker compose exec -T db pg_dump -U postgres -Fc postgres > solar.dump` on the Pi to back up readings. Copy the dump off the Pi. Removing the stack leaves the host directories intact.

For offline tests run `python -m unittest -v`. To inspect live service health use `docker compose ps` and `docker compose logs --tail 30`.
