"""Generate fictional marketplace reports for the demo.

"DemoMart" is not a real marketplace. Its fees, report layout, sellers and
orders are invented. Known problems are planted in the data and listed in
sample_data/answer_key.csv, so the check can be tested against them.

    python scripts/make_sample_data.py
"""

from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "sample_data"

RATE_CARD = {
    "marketplace": "DemoMart (fictional)",
    "commission_pct": {"Electronics accessories": 12, "Home & kitchen": 15, "Apparel": 18},
    "shipping_slabs": [[500, 45], [1000, 65], [2000, 95], [5000, 140]],
    "fixed_fee_bands": [[500, 10], [1000, 20], [None, 35]],
    "settlement_cycle_days": 10,
}

PRODUCTS = [
    ("EA-101", "USB-C Cable 1m", "Electronics accessories", 349, 80),
    ("EA-102", "Phone Stand", "Electronics accessories", 499, 220),
    ("EA-103", "Power Bank 10000mAh", "Electronics accessories", 1299, 420),
    ("EA-104", "Wireless Mouse", "Electronics accessories", 699, 180),
    ("HK-201", "Steel Water Bottle 1L", "Home & kitchen", 599, 480),
    ("HK-202", "Non-stick Tawa", "Home & kitchen", 899, 950),
    ("HK-203", "Storage Container Set", "Home & kitchen", 749, 1400),
    ("HK-204", "Kitchen Scale", "Home & kitchen", 549, 650),
    ("AP-301", "Cotton T-shirt", "Apparel", 399, 250),
    ("AP-302", "Track Pants", "Apparel", 699, 450),
    ("AP-303", "Hooded Sweatshirt", "Apparel", 1199, 700),
    ("AP-304", "Sports Socks (3 pairs)", "Apparel", 299, 150),
]

MONTH_START = date(2026, 11, 1)
MONTH_END = date(2026, 11, 30)
ORDER_COUNT = 140


def slab_fee(weight: float) -> float:
    for limit, fee in RATE_CARD["shipping_slabs"]:
        if weight <= limit:
            return fee
    return RATE_CARD["shipping_slabs"][-1][1]


def next_slab_weight(weight: float) -> int:
    """A billed weight that lands one slab above the listed weight."""
    limits = [s[0] for s in RATE_CARD["shipping_slabs"]]
    for index, limit in enumerate(limits[:-1]):
        if weight <= limit:
            return limit + 40 + int(weight) % 60
    return limits[-1]


def fixed_fee(price: float) -> float:
    for limit, fee in RATE_CARD["fixed_fee_bands"]:
        if limit is None or price <= limit:
            return fee
    return RATE_CARD["fixed_fee_bands"][-1][1]


def main() -> None:
    rng = random.Random(2026)
    orders, lines, returns, key = [], [], [], []

    for number in range(1, ORDER_COUNT + 1):
        sku, product, category, unit_price, unit_weight = rng.choice(PRODUCTS)
        qty = 2 if rng.random() < 0.12 else 1
        orders.append(
            {
                "order_id": "",
                "order_date": MONTH_START + timedelta(days=rng.randrange(30)),
                "sku": sku, "product": product, "category": category, "qty": qty,
                "selling_price": unit_price * qty, "weight_g": unit_weight * qty,
            }
        )
    orders.sort(key=lambda o: o["order_date"])
    for number, order in enumerate(orders, start=1):
        order["order_id"] = f"DM-2611-{number:04d}"  # numbered in date order, like a real report

    cutoff = MONTH_END - timedelta(days=RATE_CARD["settlement_cycle_days"])
    old = [o for o in orders if o["order_date"] <= cutoff]
    rng.shuffle(old)
    take = iter(old)

    def pick(count):
        return [next(take) for _ in range(count)]

    plan = {
        "unsettled": pick(3), "sale_short": pick(2), "weight": pick(5), "commission": pick(3),
        "double_fixed": pick(1), "double_commission": pick(1), "other": pick(3), "penalty": pick(2),
        "favour": pick(1),
        "return_ok": pick(5), "return_no_commission": pick(1), "return_not_received": pick(2),
        "return_damaged": pick(1), "refund_no_return": pick(1),
    }
    role = {o["order_id"]: name for name, group in plan.items() for o in group}

    def line(order, when, kind, amount, billed=None, note=""):
        lines.append(
            {
                "settlement_id": f"STL-{when:%m%d}", "settlement_date": when, "order_id": order["order_id"],
                "type": kind, "amount": round(amount, 2), "billed_weight_g": billed or "", "note": note,
            }
        )

    def note(order, reason):
        key.append({"order_id": order["order_id"], "reason": reason})

    for order in orders:
        kind = role.get(order["order_id"], "clean")
        if kind == "unsettled":
            note(order, "Order not settled")
            continue
        settled = order["order_date"] + timedelta(days=rng.randint(6, 10))
        if settled > MONTH_END:
            continue  # not yet due: no settlement lines this month

        price = order["selling_price"]
        commission = round(price * RATE_CARD["commission_pct"][order["category"]] / 100, 2)
        shipping = slab_fee(order["weight_g"])
        fee = fixed_fee(price)

        if kind == "sale_short":
            line(order, settled, "Sale", price - 50)
            note(order, "Sale amount short")
        else:
            line(order, settled, "Sale", price)

        if kind == "commission":
            line(order, settled, "Commission", -round(price * 0.22, 2))
            note(order, "Commission overcharged")
        else:
            line(order, settled, "Commission", -commission)
            if kind == "double_commission":
                line(order, settled, "Commission", -commission)
                note(order, "Commission charged twice")

        if kind == "weight":
            billed = next_slab_weight(order["weight_g"])
            line(order, settled, "Shipping fee", -slab_fee(billed), billed)
            note(order, "Shipping fee overcharged")
        else:
            line(order, settled, "Shipping fee", -shipping, order["weight_g"])

        if kind == "favour":
            note(order, "Paid more than expected")  # fixed fee left out by the marketplace
        else:
            line(order, settled, "Fixed fee", -fee)
            if kind == "double_fixed":
                line(order, settled, "Fixed fee", -fee)
                note(order, "Fixed fee charged twice")

        if kind == "other":
            line(order, settled, "Other", -rng.choice([120, 245, 380]), note="Adjustment")
            note(order, "Unexplained charge")
        if kind == "penalty":
            line(order, settled, "Penalty", -30, note="Late dispatch")
            note(order, "Penalty charged")

        if kind.startswith("return") or kind == "refund_no_return":
            back = min(settled + timedelta(days=rng.randint(1, 4)), MONTH_END)
            line(order, back, "Refund", -price)
            if kind == "return_no_commission":
                note(order, "Commission not refunded on return")
            else:
                line(order, back, "Commission refund", commission)
            line(order, back, "Return shipping", -shipping, order["weight_g"])
            if kind == "refund_no_return":
                note(order, "Refund deducted, no return on record")
            else:
                condition = {"return_not_received": "Not received", "return_damaged": "Damaged"}.get(kind, "Good")
                returns.append(
                    {
                        "order_id": order["order_id"], "return_date": back - timedelta(days=1),
                        "return_type": rng.choice(["Customer return", "Customer return", "Undelivered"]),
                        "received_condition": condition,
                    }
                )
                if condition == "Not received":
                    note(order, "Return not received back")
                elif condition == "Damaged":
                    note(order, "Return received damaged")

    stray = {"order_id": "DM-2610-0931"}
    line(stray, MONTH_END, "Shipping fee", -65, 800, note="Previous month")
    key.append({"order_id": stray["order_id"], "reason": "Settlement line for unknown order"})
    # refund_no_return also has unexpected commission refund and return shipping lines
    extra = plan["refund_no_return"][0]
    key.append({"order_id": extra["order_id"], "reason": "Paid more than expected"})
    key.append({"order_id": extra["order_id"], "reason": "Return shipping charged, no return on record"})

    lines.sort(key=lambda r: (r["settlement_date"], r["order_id"]))
    OUT.mkdir(exist_ok=True)
    for name, rows in (("orders", orders), ("settlements", lines), ("returns", returns), ("answer_key", key)):
        with open(OUT / f"{name}.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(f"wrote {name}.csv ({len(rows)} rows)")
    (OUT / "rate_card.json").write_text(json.dumps(RATE_CARD, indent=2), encoding="utf-8")
    print("wrote rate_card.json")


if __name__ == "__main__":
    main()
