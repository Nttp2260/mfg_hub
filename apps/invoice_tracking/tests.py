from datetime import datetime
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import AppRole, Member, RoleLevel

from .models import ChangeLog, ImportBatch, Mrp, Shipment, Source

BASE = "/api/invoice-tracking"
HEADER = ["MRP CONTROLLLER", "MODEL NAME", "INVOICE", "SHIP MODE", "PLAN SHIP QTY", "PLAN GI DATE", "STOCK",
          "BALANCE STOCK", "SH Code", "PLT/INV", "CTN/PLT", "SALES ORDER", "SALES ORDER TYPE", "DELIVERY ORDER",
          "PURCHASE ORDER", "DESTINATION", "SH Name", "Sales Employee", "Credit Blocked", "Ship.Point",
          "ACTUAL GI DATE", "Status", "Pallet/QTY", "Note"]


def row(do, model="DPS-1", qty=10, status="Pending", pallet="", note="", invoice=None, mrp="C03"):
    return [mrp, model, invoice or f"94{do}", "SEA", qty, datetime(2026, 12, 8, 23, 59, 56), 0, -qty, "F01", 2, 89,
            "514", "ZORA", do, "J21", "US", "FLEX", "BOON", "A", "PSBS", None, status, pallet, note]


def xlsx(rows, snapshot=datetime(2026, 12, 8, 23, 59), header=HEADER, name="CNBU4.xlsx"):
    wb = Workbook()
    ws = wb.active
    ws.title = "CNBU4"
    ws.append([None] * 7 + ["Update"] + [None] * 13 + [snapshot])
    ws.append(header)
    for r in rows:
        ws.append(r)
    out = BytesIO()
    wb.save(out)
    return SimpleUploadedFile(name, out.getvalue())


class ImportTests(TestCase):
    def setUp(self):
        self.n = 0
        self.staff = self.client_for(RoleLevel.STAFF)

    def client_for(self, level):
        self.n += 1
        m = Member.objects.create_user(f"user{self.n}", f"E{self.n}", name=f"User {self.n}")
        if level:
            AppRole.objects.create(member=m, app="invoice_tracking", role_level=level)
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=m)[0].key}")
        return c

    def upload(self, file, client=None):
        return (client or self.staff).post(f"{BASE}/imports", {"file": file}, format="multipart")

    def confirm(self, pk, use_file=None):
        return self.staff.post(f"{BASE}/imports/{pk}/confirm", {"useFile": use_file or []}, format="json")

    def first_import(self):
        r = self.upload(xlsx([row("801", status="Done", pallet="E.13", note="hi"), row("802"),
                              row(None, model="TDPS-9", invoice="No Invoice", status="No Invoice", pallet="E.96 = 119 EA")]))
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(self.confirm(r.data["id"]).status_code, 200)

    def test_user_cannot_upload(self):
        self.assertEqual(self.upload(xlsx([row("801")]), self.client_for(RoleLevel.USER)).status_code, 403)

    def test_first_import_takes_everything(self):
        r = self.upload(xlsx([row("801", status="Done", note="hi"), row(None, invoice="No Invoice")]))
        p = r.data["preview"]
        self.assertTrue(p["first_import"])
        self.assertEqual(p["counts"]["new"], 1)
        self.assertEqual(p["counts"]["manual"], 1)
        self.assertEqual(Shipment.objects.count(), 0)  # preview writes nothing
        self.confirm(r.data["id"])
        s = Shipment.objects.get(delivery_order="801")
        self.assertEqual((s.status, s.note, str(s.plan_gi)), ("Done", "hi", "2026-12-09"))
        self.assertEqual(Shipment.objects.filter(source=Source.MANUAL).count(), 1)
        self.assertEqual(list(Mrp.objects.values_list("code", flat=True)), ["C03"])

    def test_daily_upload_overwrites_sap_keeps_app_values(self):
        self.first_import()
        s = Shipment.objects.get(delivery_order="802")
        s.status, s.note = "Hold", "from app"
        s.save()
        r = self.upload(xlsx([row("801", qty=99, status="Done", pallet="E.13", note="hi"), row("802", status="Pending"),
                              row("803"), row(None, invoice="No Invoice", model="X")]))
        p = r.data["preview"]
        self.assertFalse(p["first_import"])
        self.assertEqual(p["counts"], {"new": 1, "changed": 1, "unchanged": 1, "conflicts": 2, "missing": 0, "manual": 0})
        self.assertEqual(p["changed"][0]["fields"]["plan_qty"], [10, 99])
        self.confirm(r.data["id"], [{"deliveryOrder": "802", "field": "note"}])
        s.refresh_from_db()
        self.assertEqual((s.status, s.note), ("Hold", ""))  # status kept, note taken from the file
        self.assertEqual(Shipment.objects.get(delivery_order="801").plan_qty, 99)
        self.assertEqual(Shipment.objects.filter(source=Source.MANUAL).count(), 1)  # manual rows untouched
        self.assertTrue(ChangeLog.objects.filter(field="plan_qty", new_value="99").exists())

    def test_missing_rows_become_inactive_and_come_back(self):
        self.first_import()
        self.confirm(self.upload(xlsx([row("801", status="Done", pallet="E.13", note="hi")])).data["id"])
        self.assertFalse(Shipment.objects.get(delivery_order="802").is_active)
        r = self.upload(xlsx([row("801", status="Done", pallet="E.13", note="hi"), row("802")]))
        self.assertIn("is_active", r.data["preview"]["changed"][0]["fields"])
        self.confirm(r.data["id"])
        self.assertTrue(Shipment.objects.get(delivery_order="802").is_active)

    def test_wrong_layout_is_refused(self):
        r = self.upload(xlsx([row("801")], header=HEADER[:13] + ["DO NUMBER"] + HEADER[14:]))
        self.assertEqual(r.status_code, 400)
        self.assertIn("DELIVERYORDER", r.data["detail"])

    def test_duplicate_delivery_order_is_refused(self):
        r = self.upload(xlsx([row("801"), row("801")]))
        self.assertEqual(r.status_code, 400)
        self.assertIn("801", r.data["detail"])

    def test_older_snapshot_warns(self):
        self.first_import()
        r = self.upload(xlsx([row("801")], snapshot=datetime(2026, 12, 1)))
        self.assertTrue(any("older" in w for w in r.data["preview"]["warnings"]))

    def test_stale_preview_is_rejected(self):
        self.first_import()
        a = self.upload(xlsx([row("801")])).data["id"]
        b = self.upload(xlsx([row("802")])).data["id"]
        self.assertEqual(self.confirm(b).status_code, 200)
        self.assertEqual(self.confirm(a).status_code, 409)
        self.assertEqual(ImportBatch.objects.get(pk=a).state, "expired")
