from io import BytesIO, StringIO

from django.core.management import call_command
from django.test import TestCase
from openpyxl import load_workbook

from apps.accounts.models import ProductionArea
from apps.jit.models import Part, ProductModel

from .base import BASE, JitData, at


class ReportCase(JitData, TestCase):
    def dashboard(self):
        return self.staff.get(f"{BASE}/dashboard").data


class DashboardTests(ReportCase):
    def test_hours_units_and_run_out(self):
        with at("2026-12-16 12:00"):
            self.adjust(self.pallet, 10, 0)  # 10 / (10 per hour x 1) = 1 h
            self.adjust(self.unit, 100, 0)   # 100 / (10 per hour x 2) = 5 h
            data = self.dashboard()
        self.assertEqual([(r["pn"], r["hours_left"], r["status"]) for r in data["rows"]], [("P1", 1.0, "Low"), ("U1", 5.0, "OK")])
        run = data["models"][0]["run"]
        self.assertEqual((run["hours"], run["units"], run["limited_by"]["pn"]), (1.0, 10, "P1"))
        self.assertEqual(run["runs_out"]["clock"], "13:10")  # the lunch break until 12:10 is skipped

    def test_without_a_rate(self):
        ProductModel.objects.update(units_per_hour=None)
        with at("2026-12-16 12:00"):
            self.adjust(self.pallet, 10, 0)
            self.adjust(self.unit, 8, 0)
            data = self.dashboard()
            self.assertEqual({(r["hours_left"], r["status"]) for r in data["rows"]}, {(None, "Rate not set")})
            run = data["models"][0]["run"]
            self.assertEqual((run["hours"], run["runs_out"], run["units"], run["limited_by"]["pn"]), (None, None, 4, "U1"))
            self.assertEqual(data["alerts"], [])
            self.adjust(self.unit, 0, 8)
            data = self.dashboard()
            self.assertEqual([r["status"] for r in data["rows"]], ["Out of stock", "Rate not set"])
            self.assertEqual(data["models"][0]["run"]["hours"], 0)
            self.assertEqual(self.staff.get(f"{BASE}/export").status_code, 200)

    def test_plan_numbers_and_alerts(self):
        with at("2026-12-16 12:00"):
            body = {"model": self.model.pk, "date": "2026-12-16", "items": [{"part": self.pallet.pk, "qty": 50}]}
            self.supervisor.post(f"{BASE}/plan", body, format="json")
            self.receive(self.pallet, 60)
            self.receive(self.unit, 200)
            data = self.dashboard()
        self.assertEqual((data["plan_lines"], data["plan_lines_done"]), (1, 1))
        texts = " | ".join(alert["text"] for alert in data["alerts"])
        self.assertIn("Over delivery: M1 P/N P1, received 60 of 50", texts)
        self.assertIn("Unplanned receiving: M1 P/N U1, 200 PCS at 12:00", texts)

    def test_empty_area(self):
        user = self.client_for(1, areas=[self.other_area])
        for path in ("dashboard", "history", "export", "settings", "models", "plan", "receipts", "issues", "adjustments"):
            with self.subTest(path=path):
                self.assertEqual(user.get(f"{BASE}/{path}").status_code, 200)


class HistoryTests(ReportCase):
    def test_remain_starts_from_the_stock_before_the_period(self):
        with at("2026-12-15 12:00"):
            self.receive(self.pallet, 100)
        with at("2026-12-16 12:00"):
            self.issue(self.pallet, 5)
            self.adjust(self.pallet, 70, 80, reason="lost")
            data = self.staff.get(f"{BASE}/history?from=2026-12-16").data
            self.assertEqual([(r["kind"], r["qty"], r["remain"]) for r in data["rows"]],
                             [("Adjustment", -10, 70), ("Issue", -20, 80)])
            self.assertEqual(len(self.staff.get(f"{BASE}/history").data["rows"]), 3)


class ExcelTests(ReportCase):
    def test_text_never_becomes_a_formula(self):
        with at("2026-12-16 12:00"):
            self.receive(self.pallet, 5, remark="=1+1")
            response = self.staff.get(f"{BASE}/export")
        workbook = load_workbook(BytesIO(response.content))
        cell = workbook["Receiving"]["H2"]
        self.assertEqual((cell.value, cell.data_type), ("=1+1", "s"))
        self.assertEqual(workbook["Inventory"]["B2"].value, "U1")  # out of stock first


class SeedTests(TestCase):
    def test_runs_twice_without_changing_anything(self):
        for _ in range(2):
            call_command("seed_jit", area="BP10_CNBU4", stdout=StringIO())
        self.assertEqual(ProductionArea.objects.filter(app="jit").count(), 1)
        self.assertEqual(Part.objects.count(), 20)
        self.assertEqual(set(ProductModel.objects.values_list("units_per_hour", flat=True)), {None})
