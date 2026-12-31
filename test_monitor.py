import unittest
from types import SimpleNamespace as Record
from collector.monitor import snapshot


def simulate(pv, net=None, home=None):
    return snapshot(Record(
        system_production=Record(watts_now=pv, watt_hours_lifetime=42000),
        system_consumption=Record(watts_now=home),
        system_net_consumption=Record(watts_now=net),
        inverters={str(i): Record(last_report_watts=pv/8) for i in range(8)}))


class TestSolar(unittest.TestCase):
    def test_export(self):
        row = simulate(800, -500, -500)
        self.assertEqual(row[:5], (800, 42000, 300, -500, 300))
        self.assertEqual(len(row[5]), 8)

    def test_import(self):
        self.assertEqual(simulate(100, 400)[2:5], (500, 400, 100))

    def test_night(self):
        self.assertEqual(simulate(-2, home=300)[2:5], (300, 300, 0))

    def test_no_meter(self):
        self.assertEqual(simulate(800)[2:5], (None, None, None))
