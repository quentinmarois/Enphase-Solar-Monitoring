import asyncio
import os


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

    while True:
        envoy = Envoy(os.environ["ENVOY_HOST"])
        stage = "gateway discovery"
        try:
            await envoy.setup()
            stage = "owner token authentication"
            await envoy.authenticate(token=os.environ["ENVOY_TOKEN"].strip())
            while True:
                stage = "reading gateway"
                pv, wh, home, net, direct, panels = snapshot(await envoy.update())
                stage = "saving to PostgreSQL"
                with psycopg.connect(connect_timeout=10) as db:
                    db.execute(
                        "INSERT INTO solar(pv,lifetime_wh,home,grid,direct,inverters) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        (pv, wh, home, net, direct, Jsonb(panels)))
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
