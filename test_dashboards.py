"""Offline checks plus optional SQL validation through the running PostgreSQL container."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from collector.monitor import layout, expiry, telemetry, meter_counters


def read(name):
    return json.loads(Path(name).read_text(encoding="utf-8"))


boards = [read(f+".json") for f in ("dashboard","energy","panels")]
rules = read("provisioning/alerting/solar.json")["groups"][0]["rules"]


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

    def test_layout(self):
        for board in boards:
            used = set()
            for p in board["panels"]:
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
        self.assertEqual(len(set(rule["uid"] for rule in rules)),5)
        for rule in rules:
            self.assertEqual(rule["condition"],rule["data"][1]["refId"])
            self.assertEqual(rule["data"][0]["datasourceUid"],"solar-db")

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
    queries = [(p["title"],t["rawSql"]) for b in boards for p in b["panels"] for t in p["targets"]]
    queries.extend((r["title"], r["data"][0]["model"]["rawSql"]) for r in rules)
    sql = ["BEGIN READ ONLY;", "SET LOCAL ROLE viewer;", "SET LOCAL statement_timeout='15s';"]
    for title,query in queries:
        query = (query.replace("$__timeFilter(ts)", "ts BETWEEN $__timeFrom() AND $__timeTo()")
                 .replace("$__timeFrom()", "(now()-interval '2 hours')").replace("$__timeTo()", "now()")
                 .replace("$__interval_ms","60000").replace("${period:sqlstring}","'day'"))
        sql.extend(["\\echo "+title, "SELECT count(*) FROM ("+query+") AS results;"])
    sql.append("ROLLBACK;")
    subprocess.run(["docker","exec","-i","enphase-db","psql","-X","-q","-U","postgres","-v","ON_ERROR_STOP=1"],
                   input="\n".join(sql).encode(),check=True)


if __name__ == "__main__":
    if "--sql" in sys.argv:
        check_sql()
    else:
        unittest.main()
