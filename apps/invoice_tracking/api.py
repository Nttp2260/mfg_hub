"""Shipment rows as the frontend sees them, and who may change what.

Keys match the frontend's column model (src/features/invoices/columns.js), so its tables need no renaming.
"""
from datetime import date

from apps.accounts.models import RoleLevel

from .models import Source, Status

# frontend key -> (model field, Excel header used by export)
COLUMNS = [
    ("mrp", "mrp", "MRP CONTROLLLER"), ("model", "model", "MODEL NAME"), ("invoice", "invoice", "INVOICE"),
    ("shipMode", "ship_mode", "SHIP MODE"), ("planQty", "plan_qty", "PLAN SHIP QTY"),
    ("planGi", "plan_gi", "PLAN GI DATE"), ("stock", "stock", "STOCK"), ("balance", "balance", "BALANCE STOCK"),
    ("shCode", "sh_code", "SH Code"), ("pltInv", "plt_inv", "PLT/INV"), ("ctnPlt", "ctn_plt", "CTN/PLT"),
    ("so", "sales_order", "SALES ORDER"), ("soType", "so_type", "SALES ORDER TYPE"),
    ("delivery", "delivery_order", "DELIVERY ORDER"), ("po", "purchase_order", "PURCHASE ORDER"),
    ("dest", "destination", "DESTINATION"), ("shName", "sh_name", "SH Name"), ("emp", "sales_employee", "Sales Employee"),
    ("credit", "credit_blocked", "Credit Blocked"), ("shipPoint", "ship_point", "Ship.Point"),
    ("actualGi", "actual_gi", "ACTUAL GI DATE"), ("status", "status", "Status"), ("pallet", "pallet_qty", "Pallet/QTY"),
    ("note", "note", "Note"),
]
KEY_TO_FIELD = {k: f for k, f, _ in COLUMNS}
# Statuses a user can pick (No Invoice belongs to manual rows only).
PICKABLE_STATUSES = [s.value for s in Status if s != Status.NO_INVOICE]


def to_api(s):
    out = {"id": s.pk, "source": s.source, "isActive": s.is_active,
           "updatedAt": s.updated_at.isoformat(), "updatedBy": s.updated_by.get_username() if s.updated_by else None}
    for key, field, _ in COLUMNS:
        value = getattr(s, field)
        out[key] = value.isoformat() if isinstance(value, date) else value
    if s.deleted_at:
        out["deleted"] = True
    return out


def editable_fields(level, shipment):
    """Model fields this role level may change on this row (User = Support, Staff = MFG)."""
    if shipment.source == Source.MANUAL:
        return {"mrp", "model", "pallet_qty", "note"} if level >= RoleLevel.STAFF else set()
    if level >= RoleLevel.STAFF:
        return {"status", "pallet_qty", "note"}
    if level >= RoleLevel.USER:
        return {"note"}
    return set()
