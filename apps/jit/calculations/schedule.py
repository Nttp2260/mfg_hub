"""Pure scheduling maths (no Django imports so it can be unit-tested on its own).

Times are "HH:MM" strings in factory local time. A production day starts at the cut-off time, so minutes are
counted from the cut-off ("offset" minutes): 00:30 comes after 23:00 when the cut-off is 07:40.
"""
import math
import re

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def is_time(value, allow_24=False):
    return bool(TIME_RE.match(value or "")) or (allow_24 and value == "24:00")


def tm(t):
    """Minutes since midnight. "24:00" is 1440."""
    return int(t[:2]) * 60 + int(t[3:5])


class Schedule:
    def __init__(self, cut, day_end, periods):
        """periods: list of dicts {shift, start, end, status} where status is "Work" or "Break"."""
        self.cut = cut
        self.day_end = day_end
        self.periods = list(periods)

    # offset of a clock time, in minutes from the cut-off (0..1439)
    def pmin(self, t):
        return (tm(t) - tm(self.cut) + 1440) % 1440

    def shift_of(self, t):
        return "Day" if self.pmin(t) < self.pmin(self.day_end) else "Night"

    def _off(self, t):
        return ((tm(t) - tm(self.cut)) % 1440 + 1440) % 1440

    def seg_of(self, p):
        s = self._off(p["start"])
        e = self._off(p["end"])
        if e <= s:
            e += 1440
        return {"s": s, "e": e, "w": p["status"] == "Work", "shift": p["shift"]}

    def segs(self):
        return sorted((self.seg_of(p) for p in self.periods), key=lambda g: g["s"])

    def work_segs(self):
        return [g for g in self.segs() if g["w"]]

    def shift_work_minutes(self, shift):
        return sum(g["e"] - g["s"] for g in (self.seg_of(p) for p in self.periods if p["shift"] == shift) if g["w"])

    def overlaps(self):
        g = self.segs()
        return any(g[i]["s"] < g[i - 1]["e"] for i in range(1, len(g)))

    def crosses_cutoff(self):
        """True when a period starts before the cut-off and ends after it."""
        return any(g["e"] > 1440 for g in self.segs())

    def end_after_work(self, now_off, hours):
        """Offset (minutes from the cut-off) at which `hours` of working time, starting at offset now_off, are used up.
        Breaks and gaps are skipped. Returns None when no work period exists."""
        remaining = hours * 60.0
        t = float(now_off)
        ws = self.work_segs()
        if not ws:
            return None
        for k in range(60):
            for g in ws:
                a, b = g["s"] + 1440 * k, g["e"] + 1440 * k
                if b <= t:
                    continue
                start = max(t, a)
                avail = b - start
                if remaining <= avail:
                    return start + remaining
                remaining -= avail
                t = b
        return None

    def clock_of(self, offset):
        """(HH:MM, days_after_production_day_start) for an offset in minutes from the cut-off."""
        absolute = int(round(tm(self.cut) + offset))
        return "%02d:%02d" % ((absolute // 60) % 24, absolute % 60), absolute // 1440


def hours_left(stock, per_hour):
    if stock <= 0 or per_hour <= 0:
        return 0.0
    return stock / per_hour


def pieces_for(issue_type, n, qty_per_pallet, qpa):
    """Quantity to issue for one part: pallets x qty per pallet, or units x QPA, rounded up."""
    base = qty_per_pallet if issue_type == "Pallet" else qpa
    return int(math.ceil(float(n) * float(base) - 1e-9))
