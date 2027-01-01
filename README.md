# Enphase Solar Monitoring

## Dockhand on Raspberry Pi 5

Use the full repository as a Git stack with `compose.yaml` at its root. The collector builds from ./collector and the database and Grafana mount files from the checkout. The Pi must have access to those paths and to 10.1.40.3. Skip setup.sh when using Dockhand.

All storage uses bind mounts under ENPHASE_DATA_DIR (default /srv/enphase) or the checkout. The network-isolated grafana-init service runs once as root to make the Grafana data and plugins directories writable by the image's grafana user. Exit code 0 means success. Grafana runs as its normal user.

Connect your reverse proxy to the existing external network `frontend_network` and set its upstream to `http://enphase-grafana:3000`. No ports are published on the Pi. Grafana, PostgreSQL and the collector share the internal backend. Only the collector joins the project default bridge for outbound gateway access.

1. Sign in at https://entrez.enphaseenergy.com/ with the system owner account. Generate a local access token for the gateway serial number.
2. Set stack environment variables using .env.example as a template. Paste the raw token into ENVOY_TOKEN without a Bearer prefix. Generate three distinct random passwords for DB_PASSWORD (PostgreSQL), VIEW_PASSWORD (Grafana database reader) and ADMIN_PASSWORD (initial Grafana admin). ENVOY_HOST defaults to 10.1.40.3.
3. Deploy and look for `Saved PV=` in the collector logs. Open the reverse proxy URL and log in as admin with ADMIN_PASSWORD. Keep Grafana on the trusted LAN. The gateway client accepts its self-signed certificate without verifying its identity.

## Dashboard upgrade

Sync the complete checkout in Dockhand, rebuild the collector and recreate Grafana. Keep both data directories. The collector adds columns, a configuration table, views and a function at startup, preserving existing readings. The Grafana home dashboard keeps its original UID. Use the links across the top to switch dashboards.

- **Overview** shows live flows, today's energy, the share of production used directly, the share of consumption met by solar and time coverage. Its power chart defaults to today. Live cards expire after three minutes.
- **Energy** follows the selected date range. Choose day, month or year for the comparison charts and widen the date range accordingly. The hourly tables use Paris local time. For appliance planning, each ranked start assumes a constant 1 kW for one hour. Surplus above that level cannot increase the estimate. The daily threshold chart counts all qualifying minutes, including separate intervals.
- **Panels** uses two rows of four. Leave PANEL_ORDER empty for automatic setup. The first complete eight-inverter snapshot fixes the order by serial. To match the roof, copy the serials from the report table into the Dockhand collector variable PANEL_ORDER, separated by commas, top row left to right then bottom row left to right. Recreate the collector. Keep all eight unique serials including leading zeros. Clearing the variable retains the last saved order. History follows serial numbers.

The map displays last reported watts and percentage of the median of at least four fresh inverters. Green starts at 85%, orange at 70%, red below 70%. Blue means comparison is paused. Check the report table to distinguish low light from missing data. Compare like orientations. Partial shading can produce genuine differences.

Estimates use elapsed time between readings and exclude gaps over three minutes. The most recent incomplete interval is excluded. The Panels table keeps Last W for diagnosis. Current W and live electrical and temperature readings require a gateway sample under three minutes old and a report under 30 minutes old.

Power and temperature history use the first observation of each serial and report timestamp. Zero means measured zero. Missing timestamps, including legacy data without report details, are excluded. Panel kWh estimates apply each report's power until the next distinct report, excluding report gaps over 30 minutes and collector gaps over three minutes. The last report contributes only when the next one arrives. Optional temperatures, electrical readings, meter counters and report ages are available only from the upgraded collector when supplied by the gateway. Raw meter counters are stored by meter ID without assuming the wiring configuration.

## Financial dashboard

Sync the complete checkout in Dockhand, rebuild the collector and recreate both the collector and Grafana. Look for `Financial history and tariffs loaded.` in the collector log. Open **Financial** from any dashboard. The history, installation cost, meter baseline and tariffs are personal data in this checkout. Keep them private.

### Change an electricity price

Edit `collector/tariffs.csv`. Use a comma separator, ISO dates, a decimal point and euros per kWh. For example, to change only the import rate on 15 March 2027, add this row.

```csv
2027-03-15,import,0.1985,confirmed
```

Use `export` for the resale rate. Each direction keeps its price until its next row, starting at midnight Paris time. To correct a price, edit its row or insert the actual start date. To correct only a limited period, include a row restoring the following price. Keep an initial rate for each direction by 7 September 2022. Use `estimated` for assumptions and `confirmed` for known prices. Future dates are supported. Each direction can have one flat rate per day.

Sync the CSV and recreate the collector to reload it. The file replaces the tariff schedule in one transaction. Duplicate dates for the same direction or invalid prices roll back the import. Check the log and the **Tariff history** table. Energy readings stay unchanged. Choose **historical** to apply dated prices or **current** to revalue all periods at today's prices.

### How to read the estimates

- The top row always covers the installation lifetime. Cost is €7,182.50 with no known subsidy. Fixed charges and maintenance are excluded. The chart uses monthly totals and a constant projected pace. The adjusted forecast adds the estimated December 2026 shortfall to 2026 for calculating that pace only. The outage started 6 December. Its end date is unknown.
- Through December 2026, `collector/history.csv` contains 52 monthly records. Energy is spread evenly over eligible calendar days for partial ranges and tariff changes. Production and exports start 7 September 2022. Imports start 4 October 2022. Early self-use is unreliable. Bill comparisons exclude days without imports. The initial historical prices are estimates.
- From 1 January 2027, hourly totals use the same time-weighted readings as Energy and exclude gaps over three minutes. The collector updates the current hour after each sample and catches up on restart. The range selects buckets by start time. Use whole hours or days. Metered hours help identify incomplete coverage. Raw meter counters are not used because their grid direction has not been verified.
- The Linky index of 6,447 kWh is compared against exports through 31 December 2026, assuming a common starting point. The difference is shown separately. Export revenue uses Enphase totals. The load shifting estimate assumes all surplus could replace purchases at the same rates.

## Alerts

### Cloudflare Email Sending

1. Enable Email Sending for the sender domain in Cloudflare. On Workers Free, verify the destination address in the same account. Create an API token with Email Sending Edit permission.
2. In Dockhand set `SMTP_ENABLED=true`, `SMTP_PASSWORD` to the raw Cloudflare API token and `SMTP_FROM_ADDRESS` to the sender (default `grafana@marois.app`). Redeploy Grafana. It uses implicit TLS to `smtp.mx.cloudflare.net:465` with username `api_token`.
3. In Grafana under Alerting → Notification configuration → Contact points, add an Email contact point with the recipient address. Test and save it.
4. Under Notification policies, add a child policy matching `system=enphase` and select that contact point. Save the policy.

### Alert rules

In Grafana, check Alerting → Alert rules → Enphase. All four rules run every minute and carry the label `system=enphase`.

- No gateway samples for five minutes.
- **All microinverters stopped reporting** replaces the 24-hour rule in place. From 10:00 until 16:00 on the Europe/Paris dashboard clock, the gateway sample must be under three minutes old, production below 10 W and all eight configured inverters stale or missing for 30 consecutive minutes. Reports become stale after 30 minutes, so cached reports normally trigger the alert about an hour after the last update. A fresh report, production of at least 10 W, loss of gateway updates or the end of the fixed window clears the condition. No site coordinates are used.
- Missing or stale inverter reports during production.
- Owner token expiry within 30 days when the expiration date is available.

Before upgrading, verify the Grafana contact point `marois_solar_all` exists. The array outage rule sends directly to it. The other rules retain policy routing. Sync the dashboards and provisioning files together and recreate Grafana. Provisioning removes the old household measurement and relative inverter performance alerts. The panel map still shows relative performance.

Run `python generate_dashboards.py` after changing the generator. Commit the generated JSON files together with the source. Run `python -m unittest -v` for offline tests. On the Docker host with the updated collector running, `python3 test_dashboards.py --sql` runs the dashboard and alert queries read-only as viewer over the last two hours.

## What to expect

- The collector uses pyenphase 6.2.1 to read local data roughly once a minute. It retries failed connections. Collection starts at installation. PostgreSQL keeps all samples in the postgres directory.
- Positive grid watts mean import. Negative means export. With no battery, direct use is the smaller of production and household load. Without consumption metering, home, grid and direct use stay empty. Compare the first readings against the Enphase app during daylight to check meter orientation.
- Microinverter serial numbers appear automatically. Last reports may be older than the site readings. Check the inverter count with `docker compose logs --tail 10 collector`.
- Daily kWh uses the difference between the highest and lowest lifetime Wh observed each Paris calendar day. The first day, outages, stalled counters and resets can distort totals. Two readings are needed. Grafana's 30-day panel override applies to relative dashboard ranges.

## Maintenance

To renew the token, update ENVOY_TOKEN in Dockhand and redeploy to recreate the collector. Keep passwords stable across redeployments. Existing database and Grafana directories retain their initialized credentials.

Run `docker compose exec -T db pg_dump -U postgres -Fc postgres > solar.dump` on the Pi to back up readings. Copy the dump off the Pi. Removing the stack leaves the host directories intact.

For offline tests run `python -m unittest -v`. To inspect live service health use `docker compose ps` and `docker compose logs --tail 30`.
