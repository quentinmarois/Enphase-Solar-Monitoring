"""Offline checks plus optional SQL validation through the running PostgreSQL container."""
import json
import sqlite3
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from collector.monitor import layout, expiry, telemetry, meter_counters


def read(name):
    return json.loads(Path(name).read_text(encoding="utf-8"))


boards = [read(f+".json") for f in ("dashboard","energy","panels","financial")]


def all_panels(board):
    for panel in board["panels"]:
        yield panel
        yield from panel.get("panels", [])


provisioning = read("provisioning/alerting/solar.json")
rules = provisioning["groups"][0]["rules"]


class DashboardTests(unittest.TestCase):
    def test_summary_rows(self):
        for board, y, width in [(boards[0],0,6), (boards[0],13,4), (boards[1],0,4)]:
            row = [p for p in board["panels"] if p["gridPos"]["y"] == y]
            self.assertEqual(len(row),24//width)
            for i,p in enumerate(row):
                self.assertEqual(p["gridPos"],dict(x=width*i,y=y,w=width,h=4))
                self.assertEqual(p["type"],"stat")
                self.assertEqual(p["options"]["textMode"],"value")
                self.assertEqual(p["options"]["colorMode"],"value")
        self.assertEqual(max(p["gridPos"]["y"]+p["gridPos"]["h"]
                             for p in boards[0]["panels"]),25)

    def test_live_watts(self):
        live = [p for p in boards[0]["panels"] if p["gridPos"]["y"] == 0]
        self.assertEqual([p["title"].split()[0] for p in live],["Solar","Home","Import","Export"])
        for p in live:
            defaults = p["fieldConfig"]["defaults"]
            self.assertEqual((defaults["unit"],defaults["decimals"]),("suffix: W",0))
        self.assertNotIn("Live power flows",[p["title"] for p in boards[0]["panels"]])

    def test_financial_year_labels(self):
        labels = {}
        for panel in all_panels(boards[3]):
            for target in panel["targets"]:
                for name in ("Year", "Period"):
                    if f'AS "{name}"' in target["rawSql"]:
                        config = panel["fieldConfig"]
                        self.assertEqual(config["defaults"]["unit"], "currencyEUR")
                        labels[panel["title"]] = name
                        self.assertIn({"id":"unit", "value":"string"}, [
                            prop for rule in config["overrides"]
                            if rule["matcher"] == {"id":"byName", "options":name}
                            for prop in rule["properties"]])
        self.assertEqual(labels["Annual benefits"], "Period")
        self.assertEqual(labels["Monthly benefit by year"], "Year")

    def test_layout(self):
        for board in boards:
            used = set()
            items = list(all_panels(board))
            self.assertEqual(len(items),len({p["id"] for p in items}))
            for p in items:
                if p["type"]=="row":
                    continue
                g = p["gridPos"]
                self.assertLessEqual(g["x"]+g["w"],24)
                for x in range(g["x"],g["x"]+g["w"]):
                    for y in range(g["y"],g["y"]+g["h"]):
                        self.assertNotIn((x,y),used)
                        used.add((x,y))
                for target in p["targets"]:
                    self.assertEqual(target["datasource"]["uid"],"solar-db")
                    self.assertTrue(target["rawSql"].strip())
            self.assertEqual({link["url"] for link in board["links"]},
                             {"/d/"+b["uid"] for b in boards if b != board})
        self.assertEqual(len([p for p in boards[2]["panels"] if p["type"]=="stat"]),8)

    def test_alerts(self):
        self.assertEqual({rule["uid"] for rule in rules},
                         {"solar-offline","solar-reports","solar-token","solar-low-production"})
        self.assertEqual({r["uid"] for r in provisioning["deleteRules"]},
                         {"solar-meter","solar-yield"})
        for rule in rules:
            self.assertEqual(rule["labels"]["system"],"enphase")
            self.assertEqual(rule["condition"],rule["data"][1]["refId"])
            self.assertEqual(rule["data"][0]["datasourceUid"],"solar-db")

    def test_array_outage(self):
        rule = next(r for r in rules if r["uid"]=="solar-low-production")
        self.assertEqual(rule["for"],"30m")
        self.assertEqual(rule["notification_settings"]["receiver"],"marois_solar_all")
        sql = (rule["data"][0]["model"]["rawSql"]
               .replace("extract(hour FROM now() AT TIME ZONE 'Europe/Paris')",":hour")
               .replace("now()", "3600").replace("interval '3 minutes'", "180"))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE solar_live(serial TEXT,ts INTEGER,pv REAL,fresh INTEGER)")
        def result(hour=14):
            return db.execute(sql,{"hour":hour}).fetchone()[0]
        self.assertEqual(result(),0)
        db.executemany("INSERT INTO solar_live VALUES (?,3540,9.99,0)",[(i,) for i in range(7)])
        self.assertEqual(result(),0)
        db.execute("INSERT INTO solar_live VALUES ('7',3540,9.99,0)")
        self.assertEqual([result(h) for h in (9,10,14,15,16,23)],[0,1,1,1,0,0])
        db.execute("UPDATE solar_live SET fresh=1 WHERE serial='7'")
        self.assertEqual(result(),0)
        db.execute("UPDATE solar_live SET fresh=0,pv=10")
        self.assertEqual(result(),0)
        db.execute("UPDATE solar_live SET pv=0,ts=3420")
        self.assertEqual(result(),0)

    def test_cached_reports(self):
        # Exercise the generated window queries with SQLite JSON and seconds.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE solar(ts INTEGER,inverters TEXT,details TEXT)")
        def sample(ts,reported,watts):
            info = {"42":{"last_report_date":reported,"temperature":8}}
            db.execute("INSERT INTO solar VALUES (?,?,?)",
                       (ts,json.dumps({"42":watts}),json.dumps(info)))
        def query(title):
            panel = next(p for p in boards[2]["panels"] if p["title"].startswith(title))
            sql = (panel["targets"][0]["rawSql"]
                .replace("::timestamptz","").replace("::float8","").replace("to_timestamp(","(")
                .replace("$__timeFrom()","86000").replace("$__timeTo()","92000").replace("now()","92000")
                .replace("interval '30 minutes'","1800").replace("interval '3 minutes'","180")
                .replace("interval '2 minutes'","120").replace("extract(epoch FROM elapsed)","elapsed")
                .replace("LATERAL jsonb_each(details) AS d(serial,info)","json_each(details) AS d")
                .replace("ts,segment,serial,","ts,segment,d.key AS serial,")
                .replace("info->>","d.value->>").replace("inverters->>serial","json_extract(inverters,'$.'||d.key)*1.0"))
            for col in ("a","b"):
                sql = sql.replace(f"date_trunc('day',{col},'Europe/Paris')",f"({col}/86400)*86400")
            return db.execute(sql.replace("greatest(","max(").replace("least(","min(")).fetchall()

        sample(86280,86280,300)
        sample(86340,86280,15)
        sample(86400,86280,15)
        sample(86460,86460,0)
        sample(86520,86460,15)
        sample(87000,87000,150)
        for t in range(87060,89100,60):
            sample(t,87000,150)
        sample(89100,89100,10)
        sample(89160,None,100)
        self.assertEqual(query("Last reported power"),
                         [(86280,"42",300),(86460,"42",0),(87000,"42",150),(89100,"42",10)])
        self.assertEqual(len(query("Inverter temperatures")),4)
        self.assertEqual(query("Estimated daily"),[(0,"42",0.01),(86400,"42",0.005)])

    def test_mapping(self):
        self.assertEqual(layout(""),[])
        self.assertEqual(layout("08, 7,6,5,4,3,2,1")[0],"08")
        for bad in ("1,2","1,2,3,4,5,6,7,7","1,2,3,4,5,6,7,x"):
            with self.assertRaises(ValueError):
                layout(bad)

    def test_details(self):
        data = SimpleNamespace(inverters={"42":SimpleNamespace(last_report_date=123,temperature=0)},
            raw={"/ivp/meters/readings":[{"eid":1,"actEnergyDlvd":90,"extra":"x"}]})
        self.assertEqual(telemetry(data),{"42":{"temperature":0,"last_report_date":123}})
        self.assertEqual(meter_counters(data),{"1":{"actEnergyDlvd":90}})
        self.assertIsNone(expiry("unknown"))
        self.assertEqual(expiry("x.eyJleHAiOjEyM30.y"),123)


def check_sql():
    queries = [(p["title"],t["rawSql"]) for b in boards for p in all_panels(b) for t in p["targets"]]
    queries.extend((r["title"], r["data"][0]["model"]["rawSql"]) for r in rules)
    sql = ["BEGIN READ ONLY;", "SET LOCAL ROLE viewer;", "SET LOCAL statement_timeout='15s';"]
    for title,query in queries:
        query = (query.replace("$__timeFilter(ts)", "ts BETWEEN $__timeFrom() AND $__timeTo()")
                 .replace("$__timeFrom()", "(now()-interval '2 hours')").replace("$__timeTo()", "now()")
                 .replace("$__interval_ms","60000").replace("${period:sqlstring}","'day'")
                 .replace("${grouping:sqlstring}","'month'").replace("${pricing:sqlstring}","'historical'")
                 .replace("${projection:sqlstring}","'actual'"))
        sql.extend(["\\echo "+title, "SELECT count(*) FROM ("+query+") AS results;"])
    sql.append("ROLLBACK;")
    subprocess.run(["docker","exec","-i","enphase-db","psql","-X","-q","-U","postgres","-v","ON_ERROR_STOP=1"],
                   input="\n".join(sql).encode(),check=True)


if __name__ == "__main__":
    if "--sql" in sys.argv:
        check_sql()
    else:
        unittest.main()
