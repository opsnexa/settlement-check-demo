import io
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from settlement_check import engine, export, loader  # noqa: E402

SAMPLE = ROOT / "sample_data"

CARD = {
    "commission_pct": {"Apparel": 18},
    "shipping_slabs": [[500, 45], [1000, 65], [2000, 95]],
    "fixed_fee_bands": [[500, 10], [1000, 20], [None, 35]],
    "settlement_cycle_days": 10,
}
# A Rs 1,000 apparel order at 450 g: commission 180, shipping 45, fixed fee 20, net 755.
ORDERS = "order_id,order_date,sku,product,category,qty,selling_price,weight_g\nA1,2026-11-05,S1,Shirt,Apparel,1,1000,450\n"
NO_RETURNS = "order_id,return_date,return_type,received_condition\n"
RETURNED = NO_RETURNS + "A1,2026-11-12,Customer return,{condition}\n"
CLEAN_LINES = [("Sale", 1000), ("Commission", -180), ("Shipping fee", -45, 450), ("Fixed fee", -20)]
RETURN_LINES = [("Refund", -1000), ("Commission refund", 180), ("Return shipping", -45, 450)]


def run(lines, returns=NO_RETURNS, orders=ORDERS, as_of="2026-11-30"):
    rows = ["settlement_id,settlement_date,order_id,type,amount,billed_weight_g"]
    for entry in lines:
        kind, amount, *weight = entry
        order_id = "A1"
        if isinstance(kind, tuple):
            order_id, kind = kind
        rows.append(f"S1,2026-11-14,{order_id},{kind},{amount},{weight[0] if weight else ''}")
    return engine.reconcile(
        loader.load_orders(io.StringIO(orders)),
        loader.load_settlements(io.StringIO("\n".join(rows) + "\n")),
        loader.load_returns(io.StringIO(returns)),
        CARD,
        pd.Timestamp(as_of),
    )


def reasons(result):
    return dict(zip(result.exceptions["reason"], result.exceptions["impact"]))


def test_clean_order_has_no_exceptions():
    result = run(CLEAN_LINES)
    assert result.exceptions.empty
    assert result.ledger.loc[0, "status"] == engine.STATUS_OK
    assert result.ledger.loc[0, "expected_net"] == 755.0


def test_rounding_within_one_rupee_is_ignored():
    assert run([("Sale", 1000), ("Commission", -180.6), ("Shipping fee", -45, 450), ("Fixed fee", -20)]).exceptions.empty


def test_shipping_billed_in_a_higher_weight_slab():
    result = run([("Sale", 1000), ("Commission", -180), ("Shipping fee", -65, 560), ("Fixed fee", -20)])
    assert reasons(result) == {"Shipping fee overcharged": 20.0}
    detail = result.exceptions.loc[0, "detail"]
    assert "560 g" in detail and "501–1,000 g" in detail and "450 g" in detail and "0–500 g" in detail


def test_commission_overcharged_shows_both_rates():
    result = run([("Sale", 1000), ("Commission", -220), ("Shipping fee", -45, 450), ("Fixed fee", -20)])
    assert reasons(result) == {"Commission overcharged": 40.0}
    assert "22.0%" in result.exceptions.loc[0, "detail"] and "18%" in result.exceptions.loc[0, "detail"]


def test_fee_charged_twice_is_named_as_a_duplicate():
    result = run(CLEAN_LINES + [("Fixed fee", -20)])
    assert reasons(result) == {"Fixed fee charged twice": 20.0}


def test_short_sale_unexplained_charge_and_penalty():
    result = run([("Sale", 950), ("Commission", -180), ("Shipping fee", -45, 450), ("Fixed fee", -20), ("Other", -120), ("Penalty", -30)])
    assert reasons(result) == {"Sale amount short": 50.0, "Unexplained charge": 120.0, "Penalty charged": 30.0}
    actions = dict(zip(result.exceptions["reason"], result.exceptions["action"]))
    assert actions["Penalty charged"] == engine.CHECK and actions["Unexplained charge"] == engine.DISPUTE


# A second, cleanly settled order, so the settlement file is not empty when A1 has no lines.
OTHER_ORDER = "B1,2026-11-04,S1,Shirt,Apparel,1,1000,450\n"
OTHER_LINES = [(("B1", kind), amount, *rest) for kind, amount, *rest in CLEAN_LINES]


def test_old_order_with_no_settlement_is_flagged_for_its_full_payout():
    result = run(OTHER_LINES, orders=ORDERS + OTHER_ORDER)
    assert reasons(result) == {"Order not settled": 755.0}
    assert result.ledger.loc[0, "status"] == engine.STATUS_UNSETTLED


def test_recent_order_with_no_settlement_is_not_yet_due():
    result = run(OTHER_LINES, orders=ORDERS.replace("2026-11-05", "2026-11-25") + OTHER_ORDER)
    assert result.exceptions.empty
    assert result.ledger.loc[0, "status"] == engine.STATUS_NOT_DUE
    assert result.summary["orders_checked"] == 1


def test_clean_return_has_no_exceptions():
    result = run(CLEAN_LINES + RETURN_LINES, RETURNED.format(condition="Good"))
    assert result.exceptions.empty
    assert result.ledger.loc[0, "expected_net"] == -110.0  # shipping both ways plus the fixed fee


def test_return_without_commission_refund():
    lines = CLEAN_LINES + [("Refund", -1000), ("Return shipping", -45, 450)]
    assert reasons(run(lines, RETURNED.format(condition="Good"))) == {"Commission not refunded on return": 180.0}


@pytest.mark.parametrize(
    "condition, reason",
    [("Not received", "Return not received back"), ("Damaged", "Return received damaged")],
)
def test_refunded_item_not_back_in_good_condition_is_a_possible_claim(condition, reason):
    result = run(CLEAN_LINES + RETURN_LINES, RETURNED.format(condition=condition))
    assert reasons(result) == {reason: 1000.0}
    assert result.exceptions.loc[0, "action"] == engine.CLAIM
    assert result.summary["possible_claims"] == 1000.0 and result.summary["short_paid"] == 0.0


def test_refund_with_no_return_on_record():
    result = run(CLEAN_LINES + RETURN_LINES)
    assert reasons(result) == {
        "Refund deducted, no return on record": 1000.0,
        "Return shipping charged, no return on record": 45.0,
        "Paid more than expected": -180.0,
    }


def test_settlement_line_for_an_order_not_in_the_orders_report():
    result = run(CLEAN_LINES + [(("ZZ9", "Shipping fee"), -65, 800)])
    assert reasons(result) == {"Settlement line for unknown order": 65.0}


def test_category_missing_from_rate_card_is_a_clear_error():
    with pytest.raises(loader.InputError, match="Toys"):
        run(CLEAN_LINES, orders=ORDERS.replace("Apparel", "Toys"))


@pytest.mark.parametrize(
    "text, message",
    [
        ("order_id,order_date\nA1,2026-11-05\n", "missing column"),
        (ORDERS.replace("1000,450", "abc,450"), "'selling_price' is not a number on row 2"),
        (ORDERS.replace("2026-11-05", "05/11/2026"), "not a date"),
        (ORDERS + "A1,2026-11-06,S1,Shirt,Apparel,1,1000,450\n", "more than once"),
    ],
)
def test_bad_order_files_give_readable_errors(text, message):
    with pytest.raises(loader.InputError, match=message):
        loader.load_orders(io.StringIO(text))


# ---------- the sample data set ----------

@pytest.fixture(scope="module")
def sample():
    return engine.reconcile(
        loader.load_orders(SAMPLE / "orders.csv"),
        loader.load_settlements(SAMPLE / "settlements.csv"),
        loader.load_returns(SAMPLE / "returns.csv"),
        loader.load_rate_card((SAMPLE / "rate_card.json").read_text(encoding="utf-8")),
    )


def test_sample_finds_every_planted_problem_and_nothing_else(sample):
    key = pd.read_csv(SAMPLE / "answer_key.csv")
    found = set(zip(sample.exceptions["order_id"], sample.exceptions["reason"]))
    planted = set(zip(key["order_id"], key["reason"]))
    assert found == planted


def test_sample_exceptions_add_up_to_the_ledger_gap(sample):
    gap = sample.ledger["gap"].dropna().sum()
    explained = sample.exceptions[
        (sample.exceptions["action"] != engine.CLAIM)
        & (sample.exceptions["reason"] != "Settlement line for unknown order")
    ]["impact"].sum()
    assert gap == pytest.approx(explained, abs=0.01)
    assert sample.summary["expected_payout"] - sample.summary["actual_payout"] == pytest.approx(gap, abs=0.01)


def test_excel_export_has_four_sheets(sample):
    sheets = pd.read_excel(io.BytesIO(export.to_excel(sample)), sheet_name=None)
    assert list(sheets) == ["Summary", "By reason", "Exceptions", "Order ledger"]
    assert len(sheets["Exceptions"]) == len(sample.exceptions)
    assert len(sheets["Order ledger"]) == 140


def test_rate_card_json_is_valid():
    card = json.loads((SAMPLE / "rate_card.json").read_text(encoding="utf-8"))
    assert loader.load_rate_card(json.dumps(card))["settlement_cycle_days"] == 10
