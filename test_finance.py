import sqlite3
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from collector.finance import ROOT, START, METER, LIVE, history, tariffs


class FinanceTests(unittest.TestCase):
    def setUp(self):
        # Exercise the actual tariff joins and formulas with ISO dates in SQLite.
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.create_function("greatest", 2, max)
        db.executescript("""
            CREATE TABLE solar_tariff(effective TEXT,direction TEXT,price REAL,status TEXT);
            CREATE TABLE solar_history(day TEXT,pv REAL,sold REAL,bought REAL);
            CREATE TABLE solar_hour(ts TEXT,pv REAL,sold REAL,bought REAL,direct REAL,metered_hours REAL);
        """)
        source = (ROOT / "finance.sql").read_text()
        prices = source.split("VIEW solar_prices AS")[1].split(";")[0]
        db.execute("CREATE VIEW solar_prices AS " + prices.replace("'infinity'::date","'9999-12-31'"))
        self.query = (source.split("FUNCTION solar_money(pricing text)")[1].split("$$")[1]
            .replace("day::timestamp AT TIME ZONE 'Europe/Paris'", "day")
            .replace("(ts AT TIME ZONE 'Europe/Paris')::date", "substr(ts,1,10)")
            .replace("(now() AT TIME ZONE 'Europe/Paris')::date", "'2027-01-01'")
            .replace("pricing=",":mode=").replace("::float8",""))
        db.executemany("INSERT INTO solar_history VALUES (?,?,?,?)", [
            (d.isoformat(),float(p),float(s),float(i) if i is not None else None)
            for d,p,s,i in history()])
        db.executemany("INSERT INTO solar_tariff VALUES (?,?,?,?)", [
            (d.isoformat(),s,float(p),status) for d,s,p,status in tariffs(ROOT / "tariffs.csv")])

    def totals(self, mode="historical", where="1"):
        return self.db.execute("WITH money(ts,day,pv,sold,bought,direct,savings,revenue,benefit,"
            "baseline,potential,estimated,metered_hours,buy_rate,sell_rate) AS (" + self.query +
            ") SELECT count(*),sum(pv),sum(sold),sum(bought),sum(benefit) FROM money WHERE " + where,
            {"mode":mode}).fetchone()

    def test_history(self):
        data = list(history())
        self.assertEqual([r[0] for r in data], [START+timedelta(days=i) for i in range((LIVE-START).days)])
        self.assertTrue(all((i is None)==(d<METER) for d,p,s,i in data))
        self.assertEqual(len({d.strftime("%Y-%m") for d,*_ in data}),52)
        for month,expected in [("2023-04",144.8),("2026-02",455.1),("2026-10",444.6)]:
            self.assertAlmostEqual(self.totals(where=f"day LIKE '{month}%'")[3],expected)

    def test_reference(self):
        self.db.execute("DELETE FROM solar_tariff")
        self.db.executescript("""
          INSERT INTO solar_tariff VALUES ('2022-09-07','import',0.22,'estimated');
          INSERT INTO solar_tariff VALUES ('2022-09-07','export',0.10,'estimated');
        """)
        count,pv,sold,bought,benefit = self.totals()
        self.assertEqual(count,(LIVE-START).days)
        for actual,expected in zip((pv,sold,bought,benefit),(13413.1,6549.9,15843.3,2164.894)):
            self.assertAlmostEqual(actual,expected)
        self.db.execute("INSERT INTO solar_tariff VALUES ('2026-12-17','import',0.32,'confirmed')")
        self.assertAlmostEqual(self.totals()[-1],benefit+7.2*0.10*15/31)
        self.assertAlmostEqual(self.totals("current")[-1],benefit+6863.2*0.10)
        self.db.execute("INSERT INTO solar_tariff VALUES ('2027-01-01','export',0.15,'confirmed')")
        self.db.execute("INSERT INTO solar_hour VALUES ('2027-01-01 00:00',3,2,0,1,1)")
        self.assertAlmostEqual(self.totals()[-1],benefit+7.2*0.10*15/31+0.62)
        self.db.execute("INSERT INTO solar_tariff VALUES ('2028-01-01','import',9,'confirmed')")
        self.assertAlmostEqual(self.totals("current")[-1],6864.2*0.32+6551.9*0.15)

    def test_invalid_tariffs(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"prices.csv"
            valid = ("effective_from,direction,eur_per_kwh,status\n"
                     "2022-09-07,import,0.15843,confirmed\n2022-09-07,export,0,estimated\n")
            path.write_text(valid)
            self.assertEqual(list(tariffs(path))[0][2],Decimal("0.15843"))
            for line in ["2022-09-07,import,0.20,estimated","2023-01-01,import,NaN,confirmed",
                         "2024-01-01,export,0,10,estimated","2023-02-29,import,0.2,estimated"]:
                path.write_text(valid+line)
                with self.assertRaises(ValueError):
                    list(tariffs(path))
            path.write_text(valid.split("2022-09-07,export")[0])
            with self.assertRaises(ValueError):
                list(tariffs(path))
