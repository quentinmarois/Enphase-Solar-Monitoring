import asyncio
import base64
import json
import os
from pathlib import Path


def expiry(token):
    # Display metadata only. The gateway authenticates the token.
    try:
        payload = token.split(".")[1]
        return int(json.loads(base64.urlsafe_b64decode(payload + "==="))["exp"])
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def layout(value):
    if not value.strip():
        return []
    ids = [s.strip() for s in value.split(",")]
    if len(ids) != 8 or len(set(ids)) != 8 or not all(s.isdigit() for s in ids):
        raise ValueError("PANEL_ORDER needs eight distinct numeric serials")
    return ids


def telemetry(data):
    fields = ("last_report_date", "temperature", "dc_voltage", "dc_current",
              "ac_voltage", "ac_current", "ac_frequency", "energy_today",
              "lifetime_energy", "max_report_watts")
    return {str(k): {f: getattr(v, f) for f in fields
                     if isinstance(getattr(v, f, None), (float, int))}
            for k, v in data.inverters.items()}


def meter_counters(data):
    readings = (getattr(data, "raw", None) or {}).get("/ivp/meters/readings")
    if not isinstance(readings, list):
        return {}
    return {str(m["eid"]): {k: m[k] for k in ("actEnergyDlvd", "actEnergyRcvd")
                            if isinstance(m.get(k), (int, float))}
            for m in readings if isinstance(m, dict) and "eid" in m}


def snapshot(data):
    production = data.system_production
    if production is None or production.watts_now is None:
        raise ValueError("Missing production")
    pv = max(0, production.watts_now)
    net = getattr(data.system_net_consumption, "watts_now", None)
    home = getattr(data.system_consumption, "watts_now", None)
    # With no storage, net grid power is load minus PV.
    if net is not None:
        home = max(0, pv + net)
    elif home is not None:
        home = max(0, home)
        net = home - pv
    direct = min(home, pv) if home is not None else None
    panels = {str(k): v.last_report_watts for k, v in data.inverters.items()
              if v.last_report_watts is not None}
    return pv, production.watt_hours_lifetime, home, net, direct, panels


async def main():
    import psycopg
    from psycopg.types.json import Jsonb
    from pyenphase import Envoy
    if __package__:
        from .finance import configure
    else:
        from finance import configure

    token = os.environ["ENVOY_TOKEN"].strip()
    order = layout(os.getenv("PANEL_ORDER", ""))
    with psycopg.connect(connect_timeout=10) as db:
        db.execute(Path(__file__).with_name("schema.sql").read_text())
        db.execute("""INSERT INTO solar_config(id, serials, expires)
                      VALUES (1, %s::text[], to_timestamp(%s))
                      ON CONFLICT(id) DO UPDATE SET expires=excluded.expires,
                      serials=CASE WHEN cardinality(excluded.serials)=8
                        THEN excluded.serials ELSE solar_config.serials END""",
                   (order, expiry(token)))
        order = db.execute("SELECT serials FROM solar_config WHERE id=1").fetchone()[0]
    try:
        with psycopg.connect(connect_timeout=10) as db:
            configure(db)
        print("Financial history and tariffs loaded.")
    except Exception as exc:
        print(f"Financial setup rolled back. Keeping previous prices. {exc}")
    while True:
        envoy = Envoy(os.environ["ENVOY_HOST"])
        stage = "gateway discovery"
        try:
            await envoy.setup()
            stage = "owner token authentication"
            await envoy.authenticate(token=token)
            while True:
                stage = "reading gateway"
                data = await envoy.update()
                pv, wh, home, net, direct, panels = snapshot(data)
                details = telemetry(data)
                stage = "saving to PostgreSQL"
                with psycopg.connect(connect_timeout=10) as db:
                    db.execute(
                        "INSERT INTO solar(pv,lifetime_wh,home,grid,direct,inverters,details,meters) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                        (pv, wh, home, net, direct, Jsonb(panels),
                         Jsonb(details), Jsonb(meter_counters(data))))
                    if not order and len(details) == 8:
                        db.execute("UPDATE solar_config SET serials=%s WHERE id=1",
                                   (sorted(details),))
                # Commit telemetry first. A failed rollup catches up on the next sample.
                try:
                    with psycopg.connect(connect_timeout=10) as db:
                        db.execute("SELECT refresh_solar_hour()")
                except Exception as exc:
                    print(f"Financial aggregation failed: {exc}")
                if not order and len(details) == 8:
                    order = sorted(details)
                print(f"Saved PV={pv} W, lifetime={wh} Wh, home={home}, "
                      f"grid={net}, inverters={len(panels)}")
                await asyncio.sleep(60)
        except Exception as exc:
            print(f"Failed during {stage} ({type(exc).__name__}). Retrying in 60s.")
        finally:
            await envoy.close()
        await asyncio.sleep(60)


if __name__ == "__main__":
    asyncio.run(main())
