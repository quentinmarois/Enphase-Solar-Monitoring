"""Load dated prices and the fixed pre-collector history atomically."""
import calendar
import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).parent
START = date(2022, 9, 7)
METER = date(2022, 10, 4)
LIVE = date(2027, 1, 1)


def tariffs(path):
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for line, row in enumerate(csv.DictReader(stream, strict=True), 2):
            try:
                day = date.fromisoformat(row["effective_from"])
                side = row["direction"]
                price = Decimal(row["eur_per_kwh"])
                status = row["status"]
                if (None in row or side not in ("import", "export")
                        or status not in ("estimated", "confirmed")
                        or not price.is_finite() or price < 0
                        or (day, side) in seen):
                    raise ValueError
            except (KeyError, ArithmeticError, TypeError, ValueError) as exc:
                raise ValueError(f"Invalid or duplicate tariff on line {line}") from exc
            seen.add((day, side))
            yield day, side, price, status
    for side in ("import", "export"):
        if not any(d <= START and s == side for d, s in seen):
            raise ValueError(f"Missing initial {side} price")


def history():
    # Equal weight per calendar day even across daylight saving changes.
    with (ROOT / "history.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            month = date.fromisoformat(row["month"])
            first = max(month, START).day
            last = calendar.monthrange(month.year, month.month)[1]
            days = last - first + 1
            pv = Decimal(row["produced"]) / days
            sold = Decimal(row["exported"]) / days
            for n in range(first, last + 1):
                day = month.replace(day=n)
                bought = None
                if day >= METER:
                    bought = Decimal(row["imported"]) / (last - max(month, METER).day + 1)
                yield day, pv, sold, bought


def configure(db):
    prices = list(tariffs(ROOT / "tariffs.csv"))
    db.execute((ROOT / "finance.sql").read_text(encoding="utf-8"))
    with db.cursor() as cur:
        cur.execute("DELETE FROM solar_tariff")
        cur.executemany("INSERT INTO solar_tariff VALUES (%s,%s,%s,%s)", prices)
        cur.execute("DELETE FROM solar_history")
        with cur.copy("COPY solar_history FROM STDIN") as data:
            for row in history():
                data.write_row(row)
