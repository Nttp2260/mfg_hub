import shutil
import tempfile
import threading
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from PIL import Image

from apps.jit.calculations.stock import stock_by_part
from apps.jit.models import AuditLog, Issue, Part, PlanLine, Receipt, StockAdjustment

from .base import BASE, JitData, at


def photo(image_format="PNG"):
    out = BytesIO()
    Image.new("RGB", (4, 4), "red").save(out, image_format)
    return SimpleUploadedFile("photo.bin", out.getvalue())


class ApiCase(JitData, TestCase):
    """The clock stands at 16 Dec 2026 14:00, the afternoon of production day 16 Dec."""

    def setUp(self):
        super().setUp()
        clock = at("2026-12-16 14:00")
        clock.start()
        self.addCleanup(clock.stop)

    def stock(self, part):
        return stock_by_part([part.pk])[part.pk]

    def assertFails(self, response, text, code=400):
        self.assertEqual(response.status_code, code, response.content)
        self.assertIn(text, response.data["detail"])


class PlanAndReceivingTests(ApiCase):
    def plan(self, qty, **extra):
        body = {"model": self.model.pk, "date": "2026-12-16", "items": [{"part": self.pallet.pk, "qty": qty}], **extra}
        return self.supervisor.post(f"{BASE}/plan", body, format="json")

    def test_plan_is_saved_then_replaced(self):
        self.assertEqual(self.plan(100).status_code, 201)
        self.assertEqual(self.plan(80).status_code, 201)
        self.assertEqual(PlanLine.objects.get().qty, 80)
        self.assertEqual(AuditLog.objects.get().detail, "2026-12-16: qty 100 to 80")

    def test_receiving_against_the_plan_and_unplanned(self):
        self.plan(100)
        self.assertEqual(self.receive(self.pallet, 60).data["time"], "14:00")
        self.receive(self.unit, 5)
        rows = {row["pn"]: row for row in self.staff.get(f"{BASE}/receipts?day=2026-12-16").data}
        self.assertFalse(rows["P1"]["unplanned"])
        self.assertTrue(rows["U1"]["unplanned"])
        sheet = self.staff.get(f"{BASE}/receiving-sheet?model={self.model.pk}&date=2026-12-16").data
        self.assertEqual([(r["pn"], r["planned"], r["received"]) for r in sheet], [("P1", 100, 60), ("U1", None, 0)])

    def test_plan_line_with_receipts_cannot_be_deleted(self):
        self.plan(100)
        self.receive(self.pallet, 60)
        self.assertFails(self.manager.delete(f"{BASE}/plan/{PlanLine.objects.get().pk}"), "has receipts")

    def test_wrong_input_gives_one_readable_message(self):
        self.assertFails(self.receive(self.pallet, 0), "Enter a whole quantity above zero.")
        self.assertFails(self.receive(self.pallet, "abc"), "Enter a whole quantity above zero.")
        self.assertFails(self.receive(self.pallet, 5, time="15:00"), "later than now")
        self.assertFails(self.receive(self.pallet, 5, plan_date="nope"), "plan_date")
        twice = [{"part": self.pallet.pk, "qty": 1}, {"part": self.pallet.pk, "qty": 2}]
        self.assertFails(self.receive(self.pallet, 1, items=twice), "twice")
        self.assertFails(self.staff.get(f"{BASE}/history?from=2026-99-99"), "valid date")
        self.assertEqual(Receipt.objects.count(), 0)

    def test_yesterday_can_be_chosen_after_the_cutoff(self):
        with at("2026-12-17 07:45"):
            self.assertFails(self.receive(self.pallet, 100, time="07:30"), "choose yesterday")
            self.assertEqual(self.receive(self.pallet, 100, time="07:30", day="2026-12-16").status_code, 201)
        receipt = Receipt.objects.get()
        self.assertEqual((str(receipt.day), receipt.time), ("2026-12-16", "07:30"))


class IssueTests(ApiCase):
    def test_quantities_and_short_stock(self):
        self.receive(self.pallet, 20)
        self.receive(self.unit, 7)
        self.assertFails(self.issue(self.pallet, 6), "P1 (need 24, have 20)")
        self.assertEqual(self.issue(self.pallet, 3).status_code, 201)  # 3 pallets x 4
        self.assertEqual(self.issue(self.unit, 3).status_code, 201)    # 3 units x QPA 2
        self.assertEqual((self.stock(self.pallet), self.stock(self.unit)), (8, 1))

    def test_one_short_part_saves_nothing(self):
        second = Part.objects.create(product_model=self.model, pn="P2", qpa=1, issue_type="Pallet", qty_per_pallet=4)
        self.receive(self.pallet, 20)
        self.assertFails(self.issue(self.pallet, 1, part_ids=[self.pallet.pk, second.pk]), "P2")
        self.assertEqual(Issue.objects.count(), 0)

    def test_unknown_line_and_wrong_type(self):
        self.receive(self.pallet, 20)
        self.assertFails(self.issue(self.pallet, 1, line="Nowhere"), "production line")
        self.assertFails(self.issue(self.pallet, 1, issue_type="Unit"), "not issued by unit")

    def test_edit_or_delete_may_not_make_stock_negative(self):
        self.receive(self.pallet, 20)
        self.issue(self.pallet, 3)
        receipt, issue = Receipt.objects.get(), Issue.objects.get()
        self.assertFails(self.manager.delete(f"{BASE}/receipts/{receipt.pk}"), "stock of -12")
        self.assertFails(self.manager.patch(f"{BASE}/receipts/{receipt.pk}", {"qty": 11}, format="json"), "stock of -1")
        self.assertFails(self.manager.patch(f"{BASE}/issues/{issue.pk}", {"qty": 21}, format="json"), "stock of -1")
        self.assertEqual(self.stock(self.pallet), 8)
        self.assertEqual(AuditLog.objects.count(), 0)
        self.assertEqual(self.manager.patch(f"{BASE}/receipts/{receipt.pk}", {"qty": 12}, format="json").status_code, 200)
        self.assertEqual(self.manager.delete(f"{BASE}/issues/{issue.pk}").status_code, 204)
        self.assertEqual(self.stock(self.pallet), 12)
        self.assertEqual(AuditLog.objects.count(), 2)


class AdjustmentTests(ApiCase):
    def test_up_down_and_opening_stock(self):
        self.assertEqual(self.adjust(self.pallet, 120, 0, reason="opening").status_code, 201)
        self.assertEqual(self.adjust(self.pallet, 112, 120, reason="damaged").status_code, 201)
        self.assertEqual(self.stock(self.pallet), 112)
        self.assertEqual(StockAdjustment.objects.first().difference, -8)
        self.assertFalse(Receipt.objects.exists())

    def test_rejected(self):
        self.receive(self.pallet, 20)
        self.assertFails(self.adjust(self.pallet, 5, 0), "P1 (now 20)")
        self.assertFails(self.adjust(self.pallet, 20, 20), "Nothing to adjust")
        self.assertFails(self.adjust(self.pallet, 5, 20, reason="other"), "Write a note")
        self.assertFails(self.adjust(self.pallet, -1, 20), "greater than or equal to 0")
        self.assertEqual(self.stock(self.pallet), 20)


class SettingsTests(ApiCase):
    def settings(self, **changes):
        now = self.manager.get(f"{BASE}/settings").data
        keys = ["alert_hours", "cutoff", "day_shift_end", "refresh_minutes", "lines", "shifts"]
        return self.manager.put(f"{BASE}/settings", {**{k: now[k] for k in keys}, **changes}, format="json")

    def test_saved_and_checked(self):
        self.assertEqual(self.settings(alert_hours=5, lines=["L1"]).data["alert_hours"], 5)
        self.assertFails(self.settings(cutoff="08:00"), "across the cut-off")
        self.assertFails(self.settings(alert_hours=0), "alert_hours")
        self.assertFails(self.settings(lines=[]), "lines")
        period = {"shift": "Day", "start": "08:00", "end": "10:00", "status": "Work"}
        self.assertFails(self.settings(shifts=[period, {**period, "start": "09:00", "end": "11:00"}]), "overlaps")
        self.assertFails(self.settings(shifts=[{**period, "end": "25:00"}]), "24-hour")
        self.assertEqual(len(self.manager.get(f"{BASE}/settings").data["shifts"]), 14)

    def test_area_description_for_every_role(self):
        self.area.description = "CNBU BBU & POWER SHELF"
        self.area.save()
        user = self.client_for(RoleLevel.USER)
        self.assertEqual(user.get(f"{BASE}/settings").data["area_description"], "CNBU BBU & POWER SHELF")

    def test_models_and_parts(self):
        created = self.manager.post(f"{BASE}/models", {"name": "M2"}, format="json")
        self.assertIsNone(created.data["units_per_hour"])
        self.assertFails(self.manager.post(f"{BASE}/models", {"name": "M1"}, format="json"), "already a model")
        self.assertFails(self.manager.patch(f"{BASE}/models/{self.model.pk}", {"units_per_hour": 0}, format="json"), "above zero")
        part = {"model": created.data["id"], "pn": "X1", "qpa": 0.25, "issue_type": "Pallet", "qty_per_pallet": 0}
        self.assertFails(self.manager.post(f"{BASE}/parts", part, format="json"), "quantity per pallet")
        self.assertEqual(self.manager.post(f"{BASE}/parts", {**part, "qty_per_pallet": 1}, format="json").data["qpa"], 0.25)
        self.assertEqual(self.manager.delete(f"{BASE}/models/{created.data['id']}").status_code, 204)

    def test_used_part_cannot_be_deleted(self):
        self.receive(self.pallet, 1)
        self.assertFails(self.manager.delete(f"{BASE}/parts/{self.pallet.pk}"), "Cannot delete")
        self.assertFails(self.manager.delete(f"{BASE}/models/{self.model.pk}"), "Cannot delete")

    def test_delete_preview_then_delete_with_records(self):
        self.supervisor.post(f"{BASE}/plan", {"model": self.model.pk, "date": "2026-12-16",
                                              "items": [{"part": self.pallet.pk, "qty": 10}]}, format="json")
        self.receive(self.pallet, 4)
        self.receive(self.unit, 2)
        preview = self.manager.get(f"{BASE}/parts/{self.pallet.pk}/delete-preview").data
        self.assertEqual(preview["total"], {"receipts": 1, "issues": 0, "plan_lines": 1, "adjustments": 0})
        model_preview = self.manager.get(f"{BASE}/models/{self.model.pk}/delete-preview").data
        self.assertEqual(model_preview["total"]["receipts"], 2)
        self.assertEqual(len(model_preview["parts"]), 2)

        self.assertEqual(self.manager.delete(f"{BASE}/parts/{self.pallet.pk}?with_records=1").status_code, 204)
        self.assertFalse(Part.objects.filter(pk=self.pallet.pk).exists())
        self.assertFalse(PlanLine.objects.exists())
        self.assertEqual(Receipt.objects.count(), 1)  # the other part keeps its receipt
        self.assertEqual(AuditLog.objects.filter(kind="Deleted part").get().detail, "with 1 receipts, 1 plan lines")

        self.assertEqual(self.manager.delete(f"{BASE}/models/{self.model.pk}?with_records=1").status_code, 204)
        self.assertFalse(Receipt.objects.exists())


class PhotoTests(ApiCase):
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.url = f"{BASE}/parts/{self.pallet.pk}/image"

    def test_upload_replace_view_remove(self):
        first = self.manager.post(self.url, {"file": photo()}, format="multipart").data["image"]
        second = self.manager.post(self.url, {"file": photo("JPEG")}, format="multipart").data["image"]
        self.assertNotEqual(first, second)
        response = self.staff.get(self.url)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        response.close()
        self.assertEqual(self.client_for(1, areas=[self.other_area]).get(self.url).status_code, 404)
        self.assertEqual(self.manager.delete(self.url).data["image"], "")
        self.assertEqual(self.staff.get(self.url).status_code, 404)

    def test_only_real_photos(self):
        html = SimpleUploadedFile("photo.png", b"<script>alert(1)</script>", content_type="image/png")
        self.assertFails(self.manager.post(self.url, {"file": html}, format="multipart"), "not a photo")
        self.assertFails(self.manager.post(self.url, {"file": photo("GIF")}, format="multipart"), "JPEG, PNG or WebP")
        self.assertFails(self.manager.post(self.url, {}, format="multipart"), "Choose a photo")


class TwoPeopleIssueTests(JitData, TransactionTestCase):
    """Needs real row locks, so it runs on PostgreSQL and is skipped on SQLite."""

    @skipUnlessDBFeature("has_select_for_update")
    def test_stock_never_goes_below_zero(self):
        self.receive(self.pallet, 4)
        second = self.client_for(2)
        codes = []

        def issue(client):
            try:
                codes.append(self.issue(self.pallet, 1, client=client).status_code)
            finally:
                connection.close()

        threads = [threading.Thread(target=issue, args=[client]) for client in (self.staff, second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(codes), [201, 400])
        self.assertEqual(stock_by_part([self.pallet.pk])[self.pallet.pk], 0)
