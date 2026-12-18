from datetime import date

from django.test import TestCase
from rest_framework.exceptions import ValidationError

from apps.jit.calculations.production_day import entry_day_and_time, get_settings, production_day
from apps.jit.calculations.stock import stock_by_part
from apps.jit.models import Issue, Receipt, ShiftPeriod, StockAdjustment

from .base import JitData, at


class ProductionDayTests(JitData, TestCase):
    def test_first_use_creates_settings_and_shifts_once(self):
        get_settings(self.area)
        get_settings(self.area)
        self.assertEqual(ShiftPeriod.objects.filter(area=self.area).count(), 14)

    def test_day_changes_at_the_cutoff(self):
        settings = get_settings(self.area)
        with at("2026-12-17 07:39"):
            self.assertEqual(production_day(settings), date(2026, 12, 16))
        with at("2026-12-17 07:40"):
            self.assertEqual(production_day(settings), date(2026, 12, 17))

    def test_late_entry_after_the_cutoff(self):
        settings = get_settings(self.area)
        with at("2026-12-17 07:45"):
            self.assertEqual(entry_day_and_time(settings, date(2026, 12, 16), "07:30"), (date(2026, 12, 16), "07:30"))
            self.assertEqual(entry_day_and_time(settings, None, ""), (date(2026, 12, 17), "07:45"))
            for day, time in [(date(2026, 12, 17), "07:30"), (date(2026, 12, 16), ""),
                              (date(2026, 12, 15), "08:00"), (date(2026, 12, 18), "08:00"), (None, "25:00")]:
                with self.subTest(day=day, time=time), self.assertRaises(ValidationError):
                    entry_day_and_time(settings, day, time)


class StockTests(JitData, TestCase):
    def test_received_minus_issued_plus_adjustments(self):
        day = date(2026, 12, 16)
        common = {"part": self.pallet, "time": "08:00", "user": self.member}
        Receipt.objects.create(qty=60, day=day, plan_day=day, **common)
        Receipt.objects.create(qty=40, day=day, plan_day=day, **common)
        Issue.objects.create(qty=30, day=day, line="L", issue_type="Pallet", count=1, **common)
        StockAdjustment.objects.create(system_qty=70, counted_qty=65, difference=-5, reason="count",
                                       day=date(2026, 12, 17), **common)
        ids = [self.pallet.pk, self.unit.pk]
        self.assertEqual(stock_by_part(ids), {self.pallet.pk: 65, self.unit.pk: 0})
        self.assertEqual(stock_by_part(ids, before_day=date(2026, 12, 17))[self.pallet.pk], 70)
        self.assertEqual(stock_by_part(ids, before_day=day)[self.pallet.pk], 0)
