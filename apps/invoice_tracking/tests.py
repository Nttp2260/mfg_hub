from datetime import datetime
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import AppRole, Member, ProductionArea, RoleLevel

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


class Base(TestCase):
    def setUp(self):
        self.n = 0
        self.area = ProductionArea.objects.get_or_create(app="invoice_tracking", name="CNBU4")[0]
        self.staff = self.client_for(RoleLevel.STAFF)

    def client_for(self, level, areas=None):
        self.n += 1
        m = Member.objects.create_user(f"user{self.n}", f"E{self.n}", name=f"User {self.n}")
        if level:
            role = AppRole.objects.create(member=m, app="invoice_tracking", role_level=level)
            role.areas.set(areas if areas is not None else [self.area])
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

class ImportTests(Base):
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


class ShipmentApiTests(Base):
    def setUp(self):
        super().setUp()
        self.first_import()
        self.support = self.client_for(RoleLevel.USER)
        self.sap = Shipment.objects.get(delivery_order="802")
        self.manual = Shipment.objects.get(source=Source.MANUAL)

    def patch(self, client, row, **body):
        return client.patch(f"{BASE}/shipments/{row.pk}", body, format="json")

    def test_no_role_no_access(self):
        self.assertEqual(self.client_for(None).get(f"{BASE}/shipments").status_code, 403)

    def test_list_uses_frontend_keys(self):
        r = self.support.get(f"{BASE}/shipments")
        self.assertEqual(len(r.data["rows"]), 3)
        row = next(x for x in r.data["rows"] if x["delivery"] == "801")
        self.assertEqual((row["status"], row["pallet"], row["planGi"], row["source"]), ("Done", "E.13", "2026-12-09", "sap"))

    def test_support_views_and_edits_note_only(self):
        self.assertEqual(len(self.support.get(f"{BASE}/shipments").data["rows"]), 3)
        self.assertEqual(self.patch(self.support, self.sap, note="call customer").status_code, 200)
        self.assertEqual(self.patch(self.support, self.manual, note="x").status_code, 200)
        self.assertEqual(self.patch(self.support, self.sap, status="Done").status_code, 403)
        self.assertEqual(self.patch(self.support, self.sap, pallet="E.1").status_code, 403)
        self.assertEqual(self.patch(self.support, self.manual, model="X").status_code, 403)
        self.assertEqual(self.support.delete(f"{BASE}/shipments/{self.manual.pk}").status_code, 403)
        self.assertEqual(self.support.post(f"{BASE}/shipments", {"model": "X"}, format="json").status_code, 403)

    def test_mfg_edits_and_history(self):
        r = self.patch(self.staff, self.sap, status="Hold", pallet="E.1 = 5 EA")
        self.assertEqual((r.status_code, r.data["status"]), (200, "Hold"))
        self.assertEqual(self.patch(self.staff, self.sap, status="No Invoice").status_code, 400)
        self.assertEqual(self.patch(self.staff, self.sap, model="hack").status_code, 403)  # SAP column
        self.assertEqual(self.patch(self.staff, self.manual, model="TDPS-2", mrp="C07").status_code, 200)
        h = self.staff.get(f"{BASE}/shipments/{self.sap.pk}/history").data
        self.assertEqual({(x["field"], x["new"]) for x in h}, {("status", "Hold"), ("pallet_qty", "E.1 = 5 EA")})

    def test_manual_rows_add_delete_and_polling(self):
        now = self.staff.get(f"{BASE}/shipments").data["now"]
        r = self.staff.post(f"{BASE}/shipments", {"mrp": "C03", "model": "TDPS-1", "pallet": "E.2"}, format="json")
        self.assertEqual((r.status_code, r.data["invoice"], r.data["status"]), (201, "No Invoice", "No Invoice"))
        self.assertEqual(self.staff.delete(f"{BASE}/shipments/{self.manual.pk}").status_code, 204)
        self.assertEqual(self.staff.delete(f"{BASE}/shipments/{self.sap.pk}").status_code, 403)
        changed = self.support.get(f"{BASE}/shipments", {"updated_since": now}).data
        self.assertFalse(changed["full"])
        self.assertEqual({(x["id"], x.get("deleted", False)) for x in changed["rows"]},
                         {(r.data["id"], False), (self.manual.pk, True)})
        self.assertEqual(len(self.support.get(f"{BASE}/shipments").data["rows"]), 3)  # deleted row hidden

    def test_export(self):
        from openpyxl import load_workbook
        r = self.support.get(f"{BASE}/export")
        self.assertEqual(r.status_code, 200)
        wb = load_workbook(BytesIO(r.content))
        rows = list(wb["CNBU4"].iter_rows(values_only=True))
        self.assertEqual(rows[0][13], "DELIVERY ORDER")
        self.assertEqual(len(rows), 4)  # header + 2 SAP + 1 manual
        self.assertEqual(rows[-1][2], "No Invoice")
        self.assertEqual([r[0] for r in wb["tMRP"].iter_rows(values_only=True)], ["MRP CONTROLLLER", "C03"])
        # The export can be uploaded again without changes.
        p = self.upload(SimpleUploadedFile("again.xlsx", r.content)).data["preview"]
        self.assertEqual(p["counts"]["unchanged"], 2)
        self.assertEqual(p["counts"]["conflicts"], 0)


class AreaTests(Base):
    def setUp(self):
        super().setUp()
        self.first_import()
        self.other = ProductionArea.objects.create(app="invoice_tracking", name="CNBU5")
        self.cnbu5 = self.client_for(RoleLevel.STAFF, [self.other])
        self.both = self.client_for(RoleLevel.STAFF, [self.area, self.other])

    def test_rows_stay_in_their_area(self):
        self.assertEqual(len(self.cnbu5.get(f"{BASE}/shipments").data["rows"]), 0)
        r = self.cnbu5.post(f"{BASE}/imports", {"file": xlsx([row("801")]), "area": "CNBU5"}, format="multipart")
        p = r.data["preview"]
        self.assertTrue(p["first_import"])  # CNBU4 rows do not count
        self.assertEqual(p["counts"]["missing"], 0)
        self.assertTrue(any("sheet" in w for w in p["warnings"]))  # sheet CNBU4 uploaded to CNBU5
        self.cnbu5.post(f"{BASE}/imports/{r.data['id']}/confirm", {"useFile": []}, format="json")
        self.assertEqual(Shipment.objects.filter(delivery_order="801").count(), 2)
        self.assertEqual(Shipment.objects.get(delivery_order="802").area, self.area)  # CNBU4 left alone

    def test_other_area_is_refused(self):
        self.assertEqual(self.cnbu5.get(f"{BASE}/shipments?area=CNBU4").status_code, 403)
        row_id = Shipment.objects.get(delivery_order="802").pk
        self.assertEqual(self.cnbu5.patch(f"{BASE}/shipments/{row_id}", {"note": "x"}, format="json").status_code, 404)
        self.assertEqual(self.cnbu5.get(f"{BASE}/shipments/{row_id}/history").status_code, 404)

    def test_several_areas_must_pick_one(self):
        self.assertEqual(self.both.get(f"{BASE}/shipments").status_code, 400)
        self.assertEqual(len(self.both.get(f"{BASE}/shipments?area=CNBU4").data["rows"]), 3)
        r = self.both.post(f"{BASE}/shipments", {"area": "CNBU5", "model": "M1"}, format="json")
        self.assertEqual(Shipment.objects.get(pk=r.data["id"]).area, self.other)
        self.assertEqual(self.both.get(f"{BASE}/mrps?area=CNBU5").data["mrps"], [])


class AutoJoinTests(Base):
    """settings.HUB_APP_MEMBERS["invoice_tracking"]["auto_join_role"]: signing in from the app gives User, no area."""

    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        cache.clear()  # the login throttle counts across tests

    def login(self, username):
        return APIClient().post("/api/accounts/login", {"username": username, "password": "pw-123", "app": "invoice_tracking"},
                                format="json")

    def test_sign_in_adds_user_without_area_and_remove_sticks(self):
        m = Member.objects.create_user("local9", "L009", "pw-123", is_local=True)
        r = self.login("local9")
        self.assertEqual(r.data["member"]["roles"]["invoice_tracking"]["role"], RoleLevel.USER)
        self.assertEqual(r.data["member"]["roles"]["invoice_tracking"]["areas"], [])
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {r.data['token']}")
        self.assertEqual(c.get(f"{BASE}/shipments").status_code, 400)  # no area yet: nothing to open

        boss = Member.objects.create_user("boss", "B1", name="Boss")
        AppRole.objects.create(member=boss, app="invoice_tracking", role_level=RoleLevel.SUPERVISOR).areas.set([self.area])
        b = APIClient()
        b.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=boss)[0].key}")
        self.assertIn(m.pk, [x["id"] for x in b.get("/api/accounts/apps/invoice_tracking/members").data["members"]])
        self.assertEqual(b.delete(f"/api/accounts/apps/invoice_tracking/members/{m.pk}").status_code, 204)
        self.assertNotIn("invoice_tracking", self.login("local9").data["member"]["roles"])  # removed stays removed
        b.put(f"/api/accounts/apps/invoice_tracking/members/{m.pk}", {"role": RoleLevel.USER, "areas": ["CNBU4"]}, format="json")
        b.delete(f"/api/accounts/apps/invoice_tracking/members/{m.pk}")
        AppRole.objects.filter(member=m).delete()
        from apps.accounts.models import AppAccessBlock
        AppAccessBlock.objects.all().delete()
        self.assertIn("invoice_tracking", self.login("local9").data["member"]["roles"])

    def test_only_the_app_signed_in_to_is_joined(self):
        Member.objects.create_user("local8", "L008", "pw-123", is_local=True)
        r = APIClient().post("/api/accounts/login", {"username": "local8", "password": "pw-123"}, format="json")
        self.assertEqual(r.data["member"]["roles"], {})  # no app named: nothing given
        r = APIClient().post("/api/accounts/login", {"username": "local8", "password": "pw-123", "app": "executive_mfg_dashboard"},
                             format="json")
        self.assertEqual(list(r.data["member"]["roles"]), ["executive_mfg_dashboard"])
        self.assertEqual(r.data["member"]["roles"]["executive_mfg_dashboard"]["areas"], [])
