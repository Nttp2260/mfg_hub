"""Reads the CNBU4 Shipment Status workbook (SAP export plus hand-kept columns).

The invoice table is the first sheet with a header row holding INVOICE and MODEL NAME. Every SAP column must be
there, or the whole file is refused. Status, Pallet/QTY and Note are optional. Rows whose Invoice is "No Invoice"
or that have no Delivery Order are manual rows. The "Update" date above the header is the snapshot time.
"""
import re
from datetime import date, datetime, timedelta

from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel

# field -> normalized Excel header ("Model Name" and "MODEL_NAME" both become "MODELNAME").
HEADERS = {
    "model": "MODELNAME", "invoice": "INVOICE", "ship_mode": "SHIPMODE", "plan_qty": "PLANSHIPQTY",
    "plan_gi": "PLANGIDATE", "stock": "STOCK", "balance": "BALANCESTOCK", "sh_code": "SHCODE", "plt_inv": "PLTINV",
    "ctn_plt": "CTNPLT", "sales_order": "SALESORDER", "so_type": "SALESORDERTYPE", "delivery_order": "DELIVERYORDER",
    "purchase_order": "PURCHASEORDER", "destination": "DESTINATION", "sh_name": "SHNAME",
    "sales_employee": "SALESEMPLOYEE", "credit_blocked": "CREDITBLOCKED", "ship_point": "SHIPPOINT",
    "actual_gi": "ACTUALGIDATE", "status": "STATUS", "pallet_qty": "PALLETQTY", "note": "NOTE",
}
OPTIONAL = {"status", "pallet_qty", "note"}
INT_FIELDS = {"plan_qty", "stock", "balance", "plt_inv", "ctn_plt"}
DATE_FIELDS = {"plan_gi", "actual_gi"}
HEADER_ROWS_TO_SCAN = 20


class ParseError(Exception):
    pass


def normalize_header(value):
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def to_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, datetime):
        value = to_date(value)
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def to_int(value):
    if value is None or isinstance(value, (datetime, date)):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    text = str(value).strip().replace(",", "")
    try:
        return int(round(float(text))) if text else None
    except ValueError:
        return None


def to_date(value):
    # Excel dates sit a few seconds either side of midnight, so add 12 hours before taking the day.
    if isinstance(value, datetime):
        return (value + timedelta(hours=12)).date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and value > 0:
        return (from_excel(value) + timedelta(hours=12)).date()
    text = str(value or "").strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def convert(field, value):
    if field in INT_FIELDS:
        return to_int(value)
    if field in DATE_FIELDS:
        d = to_date(value)
        return d.isoformat() if d else None
    if field == "delivery_order":
        return to_text(value) or None
    return to_text(value)


def find_invoice_table(workbook):
    for ws in workbook.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        for h, row in enumerate(rows[:HEADER_ROWS_TO_SCAN]):
            names = [normalize_header(c) for c in row]
            if "INVOICE" in names and "MODELNAME" in names:
                return ws.title, rows, h
    raise ParseError("No header row with INVOICE and MODEL NAME was found in this file.")


def map_columns(header):
    names = [normalize_header(c) for c in header]
    index = {}
    for i, name in enumerate(names):
        if name.startswith("MRP") and "mrp" not in index:
            index["mrp"] = i
    for field, wanted in HEADERS.items():
        if wanted in names:
            index[field] = names.index(wanted)
    missing = [f for f in ["mrp", *HEADERS] if f not in index and f not in OPTIONAL]
    if missing:
        labels = ["MRP CONTROLLER" if f == "mrp" else HEADERS[f] for f in missing]
        raise ParseError("This file does not match the CNBU4 Shipment Status layout. Missing columns: " + ", ".join(labels))
    return index


def find_snapshot(rows, header_row):
    for row in rows[:header_row]:
        for cell in row:
            if isinstance(cell, datetime):
                return cell
    return None


def find_mrp_list(workbook, invoice_sheet, invoice_rows, header_row):
    """The one-column tMRP table: a header starting with MRP alone on its row (same rule as the frontend)."""
    sheets = [(invoice_sheet, invoice_rows, header_row + 1)]
    sheets += [(ws.title, list(ws.iter_rows(values_only=True)), 0) for ws in workbook.worksheets if ws.title != invoice_sheet]
    for _, rows, start in sheets:
        for r in range(start, len(rows)):
            filled = [i for i, c in enumerate(rows[r]) if normalize_header(c) not in ("", "TMRP", "TABLE", "TINVOICE")]
            if len(filled) != 1 or not normalize_header(rows[r][filled[0]]).startswith("MRP"):
                continue
            col, values = filled[0], []
            for k in range(r + 1, len(rows)):
                value = to_text(rows[k][col] if col < len(rows[k]) else None)
                if not value:
                    break
                if value not in values:
                    values.append(value)
            if values:
                return values
    return None


def parse_workbook(file):
    """Returns {sheet, snapshot_at, sap_rows, manual_rows, has, mrp_list}. Values are JSON-safe."""
    try:
        workbook = load_workbook(file, read_only=True, data_only=True)
    except Exception as error:  # openpyxl raises many kinds for a file that is not .xlsx
        raise ParseError(f"This is not an Excel (.xlsx) file: {error}") from error

    sheet, rows, header_row = find_invoice_table(workbook)
    index = map_columns(rows[header_row])
    sap_rows, manual_rows, seen = [], [], {}

    for line, row in enumerate(rows[header_row + 1:], start=header_row + 2):
        raw = {f: (row[i] if i < len(row) else None) for f, i in index.items()}
        values = {f: convert(f, v) for f, v in raw.items()}
        if not values["model"] and not values["invoice"]:
            continue
        if values["invoice"].upper() == "NO INVOICE" or not values["delivery_order"]:
            manual_rows.append({"line": line, **{f: values.get(f, "") for f in ("mrp", "model", "pallet_qty", "note")}})
            continue
        do = values["delivery_order"]
        if do in seen:
            raise ParseError(f"Delivery Order {do} appears twice (rows {seen[do]} and {line}).")
        seen[do] = line
        sap_rows.append({"line": line, **values})

    if not sap_rows:
        raise ParseError("The file has no invoice rows with a Delivery Order.")
    return {
        "sheet": sheet,
        "snapshot_at": find_snapshot(rows, header_row),
        "sap_rows": sap_rows,
        "manual_rows": manual_rows,
        "has": sorted(f for f in OPTIONAL if f in index),
        "mrp_list": find_mrp_list(workbook, sheet, rows, header_row),
    }
