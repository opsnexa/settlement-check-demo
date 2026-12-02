"""Excel workbook: summary, exceptions and the per-order ledger."""

from __future__ import annotations

import io

import pandas as pd

from .engine import Result

SUMMARY_LABELS = {
    "orders_total": "Orders in the report",
    "orders_checked": "Orders checked",
    "orders_not_due": "Orders not yet due for settlement",
    "orders_matching": "Orders that match the rate card",
    "orders_with_exceptions": "Orders with at least one exception",
    "expected_payout": "Expected payout (Rs)",
    "actual_payout": "Actual payout (Rs)",
    "short_paid": "Short-paid: to dispute or check (Rs)",
    "possible_claims": "Possible return claims (Rs)",
    "in_your_favour": "Paid in your favour (Rs)",
}


def to_excel(result: Result) -> bytes:
    summary = pd.DataFrame(
        [{"Item": label, "Value": result.summary[key]} for key, label in SUMMARY_LABELS.items()]
    )
    by_reason = result.by_reason().rename(
        columns={"reason": "Reason", "action": "Action", "orders": "Orders", "amount": "Amount (Rs)"}
    )
    exceptions = result.exceptions.rename(columns=lambda c: c.replace("_", " ").capitalize())
    ledger = result.ledger.rename(columns=lambda c: c.replace("_", " ").capitalize())

    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        summary.to_excel(writer, sheet_name="Summary", index=False)
        by_reason.to_excel(writer, sheet_name="By reason", index=False)
        exceptions.to_excel(writer, sheet_name="Exceptions", index=False)
        ledger.to_excel(writer, sheet_name="Order ledger", index=False)
        for sheet in writer.sheets.values():
            for cells in sheet.columns:
                width = max(len(str(cell.value or "")) for cell in cells)
                sheet.column_dimensions[cells[0].column_letter].width = min(width + 2, 70)
    return buffer.getvalue()
