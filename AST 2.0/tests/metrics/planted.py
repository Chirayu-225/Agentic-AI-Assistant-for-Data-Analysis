"""
planted.py - three made-up tables with changes that were put in on purpose. The expected figures below were worked out by hand before the
code was written, from the numbers in the comments.

    sales()     two weeks. South falls, East is new, West ends. Cancelled orders do not count
    prices()    two months. No product changes its price, but the cheap one sells more: the average falls by the mix alone
    repeated()  the second week holds one day twice
"""
import pandas as pd

W0, W1 = "2026-11-30", "2026-12-07"         # Mondays


def sales() -> pd.DataFrame:
    rows = [("2026-11-30", "North", 100, "paid"), ("2026-12-06 23:59", "North", 50, "paid"), ("2026-12-02", "South", 200, "paid"), ("2026-12-03", "West", 40, "paid"),
            ("2026-12-02", "South", 999, "Cancelled"), ("2026-12-04", None, 10, "paid"),
            ("2026-12-07 00:00", "North", 160, "paid"), ("2026-12-13", "South", 90, "paid"), ("2026-12-09", "East", 25, "paid"), ("2026-12-10", None, 15, "paid"),
            ("2026-12-08", "North", 777, "Cancelled"), (None, "North", 5, "paid")]
    df = pd.DataFrame(rows, columns=["order_date", "region", "amount", "status"])
    df["order_date"] = pd.to_datetime(df["order_date"], format="mixed")
    return df


# before: 100 + 50 + 200 + 40 + 10 = 400    after: 160 + 90 + 25 + 15 = 290    change: -110
SALES = {"before": 400.0, "after": 290.0, "rows": (5, 4), "without_date": 1,
         "parts": {"South": -110.0, "West": -40.0, "East": 25.0, "North": 10.0, "(blank)": 5.0}}


def prices() -> pd.DataFrame:
    rows = [("2026-10-05", "pen", 2.0)] * 2 + [("2026-10-20", "lamp", 10.0)] * 2 + [("2026-11-03", "pen", 2.0)] * 6 + [("2026-11-30", "lamp", 10.0)] * 2
    return pd.DataFrame({"day": pd.to_datetime([r[0] for r in rows]), "product": [r[1] for r in rows], "price": [r[2] for r in rows]})


# October: (2+2+10+10)/4 = 6    November: (6x2 + 2x10)/8 = 4    change: -2, all of it from the mix
# pen: share 1/2 -> 3/4, (3/4-1/2) x (2-6) = -1     lamp: share 1/2 -> 1/4, (1/4-1/2) x (10-6) = -1
PRICES = {"before": 6.0, "after": 4.0, "itself": {"pen": 0.0, "lamp": 0.0}, "size": {"pen": -1.0, "lamp": -1.0}}


def repeated() -> pd.DataFrame:
    rows = [("2026-11-30", "A1", 10), ("2026-12-01", "A2", 20), ("2026-12-07", "A3", 10), ("2026-12-08", "A4", 20), ("2026-12-08", "A4", 20), ("2026-12-07", "A3", 10)]
    return pd.DataFrame({"day": pd.to_datetime([r[0] for r in rows]), "order": [r[1] for r in rows], "amount": [r[2] for r in rows]})
