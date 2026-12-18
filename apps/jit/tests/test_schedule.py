"""Working-time maths. The expected values come from the JIT prototype."""
import unittest

from apps.jit.calculations.schedule import Schedule, hours_left, is_time, pieces_for

P = lambda sh, s, e, st: {"shift": sh, "start": s, "end": e, "status": st}
PERIODS = [
    P("Day", "07:40", "10:00", "Work"), P("Day", "10:00", "10:10", "Break"), P("Day", "10:10", "11:30", "Work"),
    P("Day", "11:30", "12:10", "Break"), P("Day", "12:10", "15:00", "Work"), P("Day", "15:00", "15:10", "Break"),
    P("Day", "15:10", "16:40", "Work"), P("Day", "16:40", "17:10", "Break"), P("Day", "17:10", "19:10", "Work"),
    P("Night", "19:50", "24:00", "Work"), P("Night", "00:00", "00:50", "Break"), P("Night", "00:50", "04:40", "Work"),
    P("Night", "04:40", "05:10", "Break"), P("Night", "05:10", "07:10", "Work"),
]


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.s = Schedule("07:40", "19:50", PERIODS)

    def test_ten_work_hours_per_shift(self):
        self.assertEqual(self.s.shift_work_minutes("Day"), 600)
        self.assertEqual(self.s.shift_work_minutes("Night"), 600)

    def test_no_overlap(self):
        self.assertFalse(self.s.overlaps())

    def test_shift_of(self):
        self.assertEqual(self.s.shift_of("08:00"), "Day")
        self.assertEqual(self.s.shift_of("19:49"), "Day")
        self.assertEqual(self.s.shift_of("19:50"), "Night")
        self.assertEqual(self.s.shift_of("03:00"), "Night")
        self.assertEqual(self.s.shift_of("07:39"), "Night")

    def test_end_after_work_matches_prototype(self):
        # same expectations as the HTML prototype
        self.assertEqual(self.s.end_after_work(260, 1), 330)
        self.assertEqual(self.s.end_after_work(0, 10), 690)
        self.assertEqual(self.s.end_after_work(700, 1), 790)

    def test_skips_break_at_noon(self):
        off = self.s.pmin("12:00")
        end = self.s.end_after_work(off, 1)
        self.assertEqual(self.s.clock_of(end)[0], "13:10")

    def test_runs_into_next_cycle(self):
        end = self.s.end_after_work(self.s.pmin("07:00"), 3)  # 30 min left in night, then next production day
        clock, days = self.s.clock_of(end)
        self.assertEqual(days, 1)

    def test_no_work_periods(self):
        self.assertIsNone(Schedule("07:40", "19:50", []).end_after_work(0, 1))

    def test_overlap_detected(self):
        bad = PERIODS + [P("Day", "09:00", "09:30", "Break")]
        self.assertTrue(Schedule("07:40", "19:50", bad).overlaps())

    def test_period_crossing_the_cutoff_detected(self):
        self.assertFalse(self.s.crosses_cutoff())
        self.assertTrue(Schedule("07:40", "19:50", [P("Night", "07:30", "08:00", "Work")]).crosses_cutoff())

    def test_helpers(self):
        self.assertTrue(is_time("00:00") and is_time("23:59") and not is_time("24:00"))
        self.assertTrue(is_time("24:00", allow_24=True))
        self.assertFalse(is_time("7:5"))
        self.assertEqual(hours_left(60, 30), 2.0)
        self.assertEqual(hours_left(-5, 30), 0.0)
        self.assertEqual(pieces_for("Pallet", 3, 4, 1), 12)
        self.assertEqual(pieces_for("Unit", 10, 4, 0.25), 3)  # 2.5 rounds up
