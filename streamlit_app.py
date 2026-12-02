"""Settlement Check: an Opsnexa demonstration.

Run with:  python -m streamlit run streamlit_app.py
"""

from pathlib import Path

import pandas as pd
import streamlit as st

from settlement_check import engine, export, loader

SAMPLE = Path(__file__).parent / "sample_data"
ACTIONS = [engine.DISPUTE, engine.CHECK, engine.CLAIM, engine.FAVOUR]
MONEY = st.column_config.NumberColumn(format="₹%.2f")

st.set_page_config(page_title="Settlement Check", page_icon=":material/fact_check:", layout="wide")
st.session_state.setdefault("result", None)
st.session_state.setdefault("card", None)


def rupees(amount: float) -> str:
    return f"₹{amount:,.0f}"


def run_check(orders, settlements, returns, card) -> None:
    try:
        card_data = loader.load_rate_card(card)
        st.session_state.result = engine.reconcile(
            loader.load_orders(orders),
            loader.load_settlements(settlements),
            loader.load_returns(returns),
            card_data,
        )
        st.session_state.card = card_data
        st.session_state.error = None
    except loader.InputError as problem:
        st.session_state.result = None
        st.session_state.error = str(problem)


st.title("Settlement Check")
st.caption(
    "Matches every marketplace order to what was actually settled, and lists each rupee that "
    "does not tie up, with the reason."
)

with st.expander("Use your own files", icon=":material/upload_file:"):
    st.caption(
        "Four files in this demo's layout. The sample files in the sample_data folder show the "
        "columns. Reports from a real marketplace need mapping to this layout first."
    )
    left, right = st.columns(2)
    orders_file = left.file_uploader("Orders (CSV)", type="csv")
    settlements_file = right.file_uploader("Settlements (CSV)", type="csv")
    returns_file = left.file_uploader("Returns (CSV)", type="csv")
    card_file = right.file_uploader("Rate card (JSON)", type="json")
    ready = all([orders_file, settlements_file, returns_file, card_file])
    if st.button("Check my files", type="primary", icon=":material/play_arrow:", disabled=not ready):
        run_check(orders_file, settlements_file, returns_file, card_file)

if st.button("Run on sample data", icon=":material/science:"):
    run_check(
        SAMPLE / "orders.csv",
        SAMPLE / "settlements.csv",
        SAMPLE / "returns.csv",
        (SAMPLE / "rate_card.json").read_text(encoding="utf-8"),
    )

if st.session_state.get("error"):
    st.error(st.session_state.error, title="The files could not be checked", icon=":material/error:")

result = st.session_state.result
if result is None:
    st.info(
        "The sample is one month of orders for a fictional seller on a fictional marketplace "
        "called DemoMart. Known problems are planted in it: missing payouts, weight-slab "
        "overcharges, duplicate fees, unexplained charges and returns that never came back.",
        title="Nothing checked yet",
        icon=":material/info:",
    )
    st.stop()

summary = result.summary
st.caption(
    f"Settlements up to {result.as_of:%d %b %Y}. {summary['orders_not_due']} of "
    f"{summary['orders_total']} orders are too recent to be due and are left out."
)

with st.container(horizontal=True):
    st.metric("Orders checked", summary["orders_checked"], border=True)
    st.metric("Expected payout", rupees(summary["expected_payout"]), border=True)
    st.metric("Actual payout", rupees(summary["actual_payout"]), border=True)
    st.metric("Short-paid", rupees(summary["short_paid"]), border=True)
    st.metric("Possible return claims", rupees(summary["possible_claims"]), border=True)

summary_tab, exceptions_tab, ledger_tab, card_tab = st.tabs(
    [
        ":material/summarize: Where the money went",
        f":material/report: Exceptions ({len(result.exceptions)})",
        ":material/receipt_long: Order ledger",
        ":material/sell: Rate card",
    ]
)

with summary_tab:
    by_reason = result.by_reason()
    if by_reason.empty:
        st.success("Every checked order matches the rate card.", icon=":material/check_circle:")
    else:
        chart_data = by_reason[by_reason["amount"] > 0]
        left, right = st.columns([3, 2])
        with left:
            st.dataframe(
                by_reason.rename(
                    columns={"reason": "Reason", "action": "What to do", "orders": "Orders", "amount": "Amount"}
                ),
                hide_index=True,
                column_config={"Amount": MONEY},
                alt="Number of orders and rupee total for each reason a settlement did not match",
            )
        with right:
            st.bar_chart(
                chart_data,
                x="reason",
                y="amount",
                horizontal=True,
                sort="-amount",
                x_label="Rupees",
                y_label="",
                height=380,
                alt="Bar chart of rupees by reason, largest first",
            )
        st.caption(
            "Dispute: charged against the rate card. Check: compare with your own records. "
            "Claim: the item was refunded but did not come back in good condition. "
            "This demo shows what is missing; raising disputes stays with the seller."
        )

with exceptions_tab:
    chosen = st.pills("Show", ACTIONS, selection_mode="multi", default=ACTIONS[:3])
    shown = result.exceptions[result.exceptions["action"].isin(chosen or ACTIONS)]
    st.dataframe(
        shown.rename(
            columns={
                "order_id": "Order", "sku": "SKU", "product": "Product", "reason": "Reason",
                "action": "What to do", "impact": "Amount", "expected": "Expected", "actual": "Settled",
                "detail": "Explanation",
            }
        ),
        hide_index=True,
        column_config={"Amount": MONEY, "Expected": MONEY, "Settled": MONEY},
        alt="Each exception with its order, reason, amount and explanation",
    )

with ledger_tab:
    st.dataframe(
        result.ledger.rename(
            columns={
                "order_id": "Order", "order_date": "Order date", "sku": "SKU", "product": "Product",
                "selling_price": "Selling price", "expected_net": "Expected net", "actual_net": "Settled net",
                "gap": "Gap", "status": "Status",
            }
        ),
        hide_index=True,
        column_config={
            "Selling price": MONEY, "Expected net": MONEY, "Settled net": MONEY, "Gap": MONEY,
        },
        alt="Every order with its expected payout, settled payout and status",
    )

with card_tab:
    card = st.session_state.card
    st.caption("What the check assumes the marketplace should charge. Fictional rates for the demo.")
    left, middle, right = st.columns(3)
    left.table(
        pd.DataFrame(card["commission_pct"].items(), columns=["Category", "Commission %"]),
        alt="Commission rate by category",
    )
    middle.table(
        pd.DataFrame(card["shipping_slabs"], columns=["Weight up to (g)", "Shipping fee (₹)"]),
        alt="Shipping fee by weight slab",
    )
    bands = [("and above" if limit is None else f"up to ₹{limit:,}", fee) for limit, fee in card["fixed_fee_bands"]]
    right.table(pd.DataFrame(bands, columns=["Selling price", "Fixed fee (₹)"]), alt="Fixed fee by price band")
    st.caption(f"Orders are expected to settle within {card['settlement_cycle_days']} days.")

st.download_button(
    "Download the full report (Excel)",
    data=export.to_excel(result),
    file_name="settlement-check.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    icon=":material/download:",
)
