# Enphase Solar Monitoring

## Dockhand on Raspberry Pi 5

Use the full repository as a Git stack with `compose.yaml` at its root. The collector builds from ./collector and the database and Grafana mount files from the checkout. The Pi must have access to those paths and to 10.1.40.3. Skip setup.sh when using Dockhand.

All storage uses bind mounts under ENPHASE_DATA_DIR (default /srv/enphase) or the checkout. The network-isolated grafana-init service runs once as root to make the Grafana data and plugins directories writable by the image's grafana user. Exit code 0 means success. Grafana runs as its normal user.

Connect your reverse proxy to the existing external network `frontend_network` and set its upstream to `http://enphase-grafana:3000`. No ports are published on the Pi. Grafana, PostgreSQL and the collector share the internal backend. Only the collector joins the project default bridge for outbound gateway access.

1. Sign in at https://entrez.enphaseenergy.com/ with the system owner account. Generate a local access token for the gateway serial number.
2. Set stack environment variables using .env.example as a template. Paste the raw token into ENVOY_TOKEN without a Bearer prefix. Generate three distinct random passwords for DB_PASSWORD (PostgreSQL), VIEW_PASSWORD (Grafana database reader) and ADMIN_PASSWORD (initial Grafana admin). ENVOY_HOST defaults to 10.1.40.3.
3. Deploy and look for `Saved PV=` in the collector logs. Open the reverse proxy URL and log in as admin with ADMIN_PASSWORD. Keep Grafana on the trusted LAN. The gateway client accepts its self-signed certificate without verifying its identity.

## What to expect

- The collector uses pyenphase 6.2.1 to read local data roughly once a minute. It retries failed connections. Collection starts at installation. PostgreSQL keeps all samples in the postgres directory.
- Positive grid watts mean import. Negative means export. With no battery, direct use is the smaller of production and household load. Without consumption metering, home, grid and direct use stay empty. Compare the first readings against the Enphase app during daylight to check meter orientation.
- Microinverter serial numbers appear automatically. Last reports may be older than the site readings. Check the inverter count with `docker compose logs --tail 10 collector`.
- Daily kWh uses the difference between the highest and lowest lifetime Wh observed each Paris calendar day. The first day, outages, stalled counters and resets can distort totals. Two readings are needed. Grafana's 30-day panel override applies to relative dashboard ranges.

## Maintenance

To renew the token, update ENVOY_TOKEN in Dockhand and redeploy to recreate the collector. Keep passwords stable across redeployments. Existing database and Grafana directories retain their initialized credentials.

Run `docker compose exec -T db pg_dump -U postgres -Fc postgres > solar.dump` on the Pi to back up readings. Copy the dump off the Pi. Removing the stack leaves the host directories intact.

For offline tests run `python -m unittest -v`. To inspect live service health use `docker compose ps` and `docker compose logs --tail 30`.
