"""Read and validate the four input files.

The column layout is this demo's own. Each real marketplace names and arranges
its reports differently, so a client project starts by mapping their reports
onto these columns.
"""

from __future__ import annotations

import json

import pandas as pd

ORDER_COLUMNS = ["order_id", "order_date", "sku", "product", "category", "qty", "selling_price", "weight_g"]
SETTLEMENT_COLUMNS = ["settlement_id", "settlement_date", "order_id", "type", "amount"]
RETURN_COLUMNS = ["order_id", "return_date", "return_type", "received_condition"]


class InputError(ValueError):
    """A problem with an uploaded file, worded for the person who uploaded it."""


def _read_csv(source, name: str, required: list[str]) -> pd.DataFrame:
    try:
        frame = pd.read_csv(source, dtype=str, keep_default_na=False)
    except Exception as exc:
        raise InputError(f"{name}: could not be read as a CSV file ({type(exc).__name__}).") from None
    frame.columns = [c.strip().lower() for c in frame.columns]
    missing = [c for c in required if c not in frame.columns]
    if missing:
        raise InputError(f"{name}: missing column(s): {', '.join(missing)}.")
    for column in frame.columns:
        frame[column] = frame[column].str.strip()
    return frame


def _numbers(frame: pd.DataFrame, columns: list[str], name: str) -> None:
    for column in columns:
        values = pd.to_numeric(frame[column], errors="coerce")
        bad = frame.index[values.isna() & (frame[column] != "")]
        if len(bad) or (frame[column] == "").any():
            row = int((bad[0] if len(bad) else frame.index[frame[column] == ""][0]) + 2)
            raise InputError(f"{name}: '{column}' is not a number on row {row}.")
        frame[column] = values


def _dates(frame: pd.DataFrame, column: str, name: str) -> None:
    values = pd.to_datetime(frame[column], format="%Y-%m-%d", errors="coerce")
    if values.isna().any():
        row = int(frame.index[values.isna()][0] + 2)
        raise InputError(f"{name}: '{column}' on row {row} is not a date like 2026-11-30.")
    frame[column] = values


def load_orders(source) -> pd.DataFrame:
    frame = _read_csv(source, "Orders", ORDER_COLUMNS)
    if frame.empty:
        raise InputError("Orders: the file has no rows.")
    _numbers(frame, ["qty", "selling_price", "weight_g"], "Orders")
    _dates(frame, "order_date", "Orders")
    if frame["order_id"].duplicated().any():
        duplicate = frame.loc[frame["order_id"].duplicated(), "order_id"].iloc[0]
        raise InputError(f"Orders: order {duplicate} appears more than once.")
    return frame


def load_settlements(source) -> pd.DataFrame:
    frame = _read_csv(source, "Settlements", SETTLEMENT_COLUMNS)
    if frame.empty:
        raise InputError("Settlements: the file has no rows.")
    _numbers(frame, ["amount"], "Settlements")
    _dates(frame, "settlement_date", "Settlements")
    if "billed_weight_g" not in frame.columns:
        frame["billed_weight_g"] = ""
    frame["billed_weight_g"] = pd.to_numeric(frame["billed_weight_g"], errors="coerce")
    if "note" not in frame.columns:
        frame["note"] = ""
    return frame


def load_returns(source) -> pd.DataFrame:
    frame = _read_csv(source, "Returns", RETURN_COLUMNS)
    if not frame.empty:
        _dates(frame, "return_date", "Returns")
    return frame


def load_rate_card(source) -> dict:
    try:
        card = json.load(source) if hasattr(source, "read") else json.loads(source)
    except Exception:
        raise InputError("Rate card: could not be read as JSON.") from None
    for key in ("commission_pct", "shipping_slabs", "fixed_fee_bands", "settlement_cycle_days"):
        if key not in card:
            raise InputError(f"Rate card: missing '{key}'.")
    return card
