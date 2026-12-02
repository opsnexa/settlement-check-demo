"""Work out what each order should have paid, compare with what was settled, and explain every gap.

Sign convention: amounts are from the seller's side. Money received is positive,
money deducted is negative. `impact` on an exception is how much the seller is
short by (positive), or ahead by (negative).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .loader import InputError

TOLERANCE = 1.00  # rupees; marketplaces round fees

DISPUTE = "Dispute"
CHECK = "Check"
CLAIM = "Claim"
FAVOUR = "In your favour"

STATUS_OK = "Matches"
STATUS_EXCEPTION = "Has exceptions"
STATUS_UNSETTLED = "Not settled"
STATUS_NOT_DUE = "Not yet due"

FORWARD_TYPES = ["Sale", "Commission", "Shipping fee", "Fixed fee"]
RETURN_TYPES = ["Refund", "Commission refund", "Return shipping"]
KNOWN_TYPES = FORWARD_TYPES + RETURN_TYPES


@dataclass
class Result:
    exceptions: pd.DataFrame
    ledger: pd.DataFrame
    as_of: pd.Timestamp
    summary: dict = field(default_factory=dict)

    def by_reason(self) -> pd.DataFrame:
        """Count and rupee total for each reason, largest first."""
        if self.exceptions.empty:
            return pd.DataFrame(columns=["reason", "action", "orders", "amount"])
        grouped = (
            self.exceptions.groupby(["reason", "action"], as_index=False)
            .agg(orders=("order_id", "count"), amount=("impact", "sum"))
            .sort_values("amount", ascending=False, ignore_index=True)
        )
        grouped["amount"] = grouped["amount"].round(2)
        return grouped


# ---------- rate card ----------

def slab_limit_and_fee(weight_g: float, slabs: list) -> tuple[float, float]:
    """Return (slab upper limit in grams, fee) for a weight."""
    for limit, fee in slabs:
        if weight_g <= limit:
            return float(limit), float(fee)
    limit, fee = slabs[-1]
    return float(limit), float(fee)


def fixed_fee(price: float, bands: list) -> float:
    for limit, fee in bands:
        if limit is None or price <= limit:
            return float(fee)
    return float(bands[-1][1])


def expected_lines(orders: pd.DataFrame, returned_ids: set, card: dict) -> pd.DataFrame:
    """One row per order and transaction type: what the rate card says should happen."""
    unknown = sorted(set(orders["category"]) - set(card["commission_pct"]))
    if unknown:
        raise InputError(f"Rate card: no commission rate for category: {', '.join(unknown)}.")

    rows = []
    for order in orders.itertuples():
        price = float(order.selling_price)
        commission = round(price * card["commission_pct"][order.category] / 100, 2)
        _, shipping = slab_limit_and_fee(order.weight_g, card["shipping_slabs"])
        fee = fixed_fee(price, card["fixed_fee_bands"])
        lines = {"Sale": price, "Commission": -commission, "Shipping fee": -shipping, "Fixed fee": -fee}
        if order.order_id in returned_ids:
            lines.update({"Refund": -price, "Commission refund": commission, "Return shipping": -shipping})
        rows += [{"order_id": order.order_id, "type": t, "expected": a} for t, a in lines.items()]
    return pd.DataFrame(rows, columns=["order_id", "type", "expected"])


# ---------- reconciliation ----------

def _inr(amount: float) -> str:
    return f"₹{abs(amount):,.2f}"


def _slab_text(limit: float, slabs: list) -> str:
    limits = [float(s[0]) for s in slabs]
    lower = 0 if limits.index(limit) == 0 else int(limits[limits.index(limit) - 1]) + 1
    return f"{lower:,}–{int(limit):,} g"


def reconcile(
    orders: pd.DataFrame,
    settlements: pd.DataFrame,
    returns: pd.DataFrame,
    card: dict,
    as_of: pd.Timestamp | None = None,
) -> Result:
    as_of = as_of or settlements["settlement_date"].max()
    due_before = as_of - pd.DateOffset(days=int(card["settlement_cycle_days"]))
    returned = returns.set_index("order_id") if not returns.empty else pd.DataFrame()
    returned_ids = set(returned.index)

    expected = expected_lines(orders, returned_ids, card)
    expected_by_order = {
        order_id: dict(zip(group["type"], group["expected"]))
        for order_id, group in expected.groupby("order_id")
    }

    known = settlements[settlements["order_id"].isin(set(orders["order_id"]))]
    actual = known.groupby(["order_id", "type"]).agg(
        actual=("amount", "sum"), lines=("amount", "count"), billed_weight=("billed_weight_g", "max")
    )
    actual_by_order: dict[str, dict] = {}
    for (order_id, line_type), row in actual.iterrows():
        actual_by_order.setdefault(order_id, {})[line_type] = row

    exceptions: list[dict] = []
    ledger: list[dict] = []

    def add(order, reason, action, impact, detail, expected_amount=None, actual_amount=None):
        exceptions.append(
            {
                "order_id": order.order_id,
                "sku": order.sku,
                "product": order.product,
                "reason": reason,
                "action": action,
                "impact": round(float(impact), 2),
                "expected": expected_amount,
                "actual": actual_amount,
                "detail": detail,
            }
        )

    for order in orders.itertuples():
        want = expected_by_order[order.order_id]
        got = actual_by_order.get(order.order_id, {})
        expected_net = round(sum(want.values()), 2)
        actual_net = round(sum(float(row["actual"]) for row in got.values()), 2)
        before = len(exceptions)

        if not got:
            if order.order_date > due_before:
                status = STATUS_NOT_DUE
            else:
                status = STATUS_UNSETTLED
                days = (as_of - order.order_date).days
                add(
                    order, "Order not settled", DISPUTE, expected_net,
                    f"Ordered {order.order_date:%d %b}, {days} days before the last settlement, "
                    f"with no payment or return on record.",
                    expected_net, 0.0,
                )
            ledger.append(_ledger_row(order, expected_net, 0.0 if status == STATUS_UNSETTLED else None, status))
            continue

        for line_type in KNOWN_TYPES:
            target = float(want.get(line_type, 0.0))
            row = got.get(line_type)
            paid = float(row["actual"]) if row is not None else 0.0
            lines = int(row["lines"]) if row is not None else 0
            short = round(target - paid, 2)  # positive: seller received less than expected
            if abs(short) <= TOLERANCE:
                continue

            doubled = lines >= 2 and target != 0 and abs(paid - 2 * target) <= TOLERANCE
            if short < 0:
                if line_type == "Refund" and lines == 0:
                    reason, detail = (
                        "Return recorded, refund not yet deducted",
                        "A return is on record but no refund has been taken yet. Expect it in a later settlement.",
                    )
                else:
                    reason, detail = (
                        "Paid more than expected",
                        f"{line_type}: expected {_inr(target)}, settled {_inr(paid)}.",
                    )
                add(order, reason, FAVOUR, short, detail, target, paid)
            elif doubled:
                add(
                    order, f"{line_type} charged twice", DISPUTE, short,
                    f"{line_type} of {_inr(target)} appears {lines} times for this order.", target, paid,
                )
            elif line_type == "Sale":
                add(
                    order, "Sale amount short", DISPUTE, short,
                    f"Selling price {_inr(target)}, settled {_inr(paid)}.", target, paid,
                )
            elif line_type == "Commission":
                rate = card["commission_pct"][order.category]
                charged = abs(paid) / float(order.selling_price) * 100
                add(
                    order, "Commission overcharged", DISPUTE, short,
                    f"Charged {charged:.1f}% of the selling price; the rate card for {order.category} is {rate}%.",
                    target, paid,
                )
            elif line_type == "Return shipping" and order.order_id not in returned_ids:
                add(
                    order, "Return shipping charged, no return on record", DISPUTE, short,
                    f"{_inr(paid)} was charged for return shipping, but this order is not in the returns report.",
                    target, paid,
                )
            elif line_type in ("Shipping fee", "Return shipping"):
                listed_limit, _ = slab_limit_and_fee(order.weight_g, card["shipping_slabs"])
                billed = row["billed_weight"] if row is not None else None
                if billed is not None and pd.notna(billed):
                    billed_limit, _ = slab_limit_and_fee(float(billed), card["shipping_slabs"])
                    detail = (
                        f"Billed at {int(billed):,} g ({_slab_text(billed_limit, card['shipping_slabs'])} slab); "
                        f"listed weight is {int(order.weight_g):,} g "
                        f"({_slab_text(listed_limit, card['shipping_slabs'])} slab)."
                    )
                else:
                    detail = f"Expected {_inr(target)} for {int(order.weight_g):,} g, charged {_inr(paid)}."
                add(order, f"{line_type} overcharged", DISPUTE, short, detail, target, paid)
            elif line_type == "Fixed fee":
                add(
                    order, "Fixed fee overcharged", DISPUTE, short,
                    f"Expected {_inr(target)} for this price band, charged {_inr(paid)}.", target, paid,
                )
            elif line_type == "Refund":
                add(
                    order, "Refund deducted, no return on record", DISPUTE, short,
                    f"{_inr(paid)} was taken back, but this order is not in the returns report.", target, paid,
                )
            elif line_type == "Commission refund":
                add(
                    order, "Commission not refunded on return", DISPUTE, short,
                    f"The order was returned, but the commission of {_inr(target)} was not given back.",
                    target, paid,
                )

        for line_type, row in got.items():
            if line_type in KNOWN_TYPES:
                continue
            amount = float(row["actual"])
            if amount >= 0:
                add(order, "Paid more than expected", FAVOUR, -amount, f"Unlisted credit '{line_type}'.", 0.0, amount)
            elif line_type.lower() == "penalty":
                add(
                    order, "Penalty charged", CHECK, -amount,
                    f"A penalty of {_inr(amount)} was deducted. Check it against your dispatch record.",
                    0.0, amount,
                )
            else:
                add(
                    order, "Unexplained charge", DISPUTE, -amount,
                    f"'{line_type}' of {_inr(amount)} is not on the rate card.", 0.0, amount,
                )

        if order.order_id in returned_ids and "Refund" in got:
            condition = str(returned.loc[order.order_id, "received_condition"])
            if condition in ("Not received", "Damaged"):
                reason = "Return not received back" if condition == "Not received" else "Return received damaged"
                add(
                    order, reason, CLAIM, float(order.selling_price),
                    f"{_inr(order.selling_price)} was refunded to the buyer, and the returns report shows the "
                    f"item as '{condition}'. A claim may be possible; check the marketplace's claim window.",
                )

        status = STATUS_EXCEPTION if len(exceptions) > before else STATUS_OK
        ledger.append(_ledger_row(order, expected_net, actual_net, status))

    order_lookup = set(orders["order_id"])
    strays = settlements[~settlements["order_id"].isin(order_lookup)]
    for order_id, group in strays.groupby("order_id"):
        total = float(group["amount"].sum())
        exceptions.append(
            {
                "order_id": order_id, "sku": "", "product": "",
                "reason": "Settlement line for unknown order",
                "action": DISPUTE if total < 0 else FAVOUR,
                "impact": round(-total, 2), "expected": 0.0, "actual": round(total, 2),
                "detail": f"{len(group)} settlement line(s) for an order that is not in your orders report.",
            }
        )

    columns = ["order_id", "sku", "product", "reason", "action", "impact", "expected", "actual", "detail"]
    exceptions_frame = pd.DataFrame(exceptions, columns=columns).sort_values(
        "impact", ascending=False, ignore_index=True
    )
    ledger_frame = pd.DataFrame(ledger)
    return Result(exceptions_frame, ledger_frame, as_of, _summary(exceptions_frame, ledger_frame))


def _ledger_row(order, expected_net, actual_net, status) -> dict:
    return {
        "order_id": order.order_id,
        "order_date": order.order_date.date(),
        "sku": order.sku,
        "product": order.product,
        "selling_price": float(order.selling_price),
        "expected_net": expected_net,
        "actual_net": actual_net,
        "gap": None if actual_net is None else round(expected_net - actual_net, 2),
        "status": status,
    }


def _summary(exceptions: pd.DataFrame, ledger: pd.DataFrame) -> dict:
    checked = ledger[ledger["status"] != STATUS_NOT_DUE]
    short = exceptions[exceptions["action"].isin([DISPUTE, CHECK])]
    return {
        "orders_total": int(len(ledger)),
        "orders_checked": int(len(checked)),
        "orders_not_due": int((ledger["status"] == STATUS_NOT_DUE).sum()),
        "orders_matching": int((ledger["status"] == STATUS_OK).sum()),
        "orders_with_exceptions": int(checked["order_id"].isin(exceptions["order_id"]).sum()),
        "expected_payout": round(float(checked["expected_net"].sum()), 2),
        "actual_payout": round(float(checked["actual_net"].sum()), 2),
        "short_paid": round(float(short["impact"].sum()), 2),
        "possible_claims": round(float(exceptions.loc[exceptions["action"] == CLAIM, "impact"].sum()), 2),
        "in_your_favour": round(float(-exceptions.loc[exceptions["action"] == FAVOUR, "impact"].sum()), 2),
    }
