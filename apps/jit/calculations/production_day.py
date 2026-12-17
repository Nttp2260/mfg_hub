"""Area settings, the current production day, and checking the day and time an operator enters."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import AreaSetting, ShiftPeriod
from .schedule import Schedule, is_time, tm

DEFAULT_SHIFTS = [
    ("Day", "07:40", "10:00", "Work"), ("Day", "10:00", "10:10", "Break"), ("Day", "10:10", "11:30", "Work"),
    ("Day", "11:30", "12:10", "Break"), ("Day", "12:10", "15:00", "Work"), ("Day", "15:00", "15:10", "Break"),
    ("Day", "15:10", "16:40", "Work"), ("Day", "16:40", "17:10", "Break"), ("Day", "17:10", "19:10", "Work"),
    ("Night", "19:50", "24:00", "Work"), ("Night", "00:00", "00:50", "Break"), ("Night", "00:50", "04:40", "Work"),
    ("Night", "04:40", "05:10", "Break"), ("Night", "05:10", "07:10", "Work"),
]


def get_settings(area):
    """The area's settings. The first use of an area creates them, together with the default shift table."""
    with transaction.atomic():
        settings, created = AreaSetting.objects.get_or_create(area=area)
        if created:
            ShiftPeriod.objects.bulk_create([
                ShiftPeriod(area=area, shift=shift, start=start, end=end, status=status, position=i)
                for i, (shift, start, end, status) in enumerate(DEFAULT_SHIFTS)
            ])
    return settings


def get_schedule(area):
    settings = get_settings(area)
    periods = list(ShiftPeriod.objects.filter(area=area).values("shift", "start", "end", "status"))
    return settings, Schedule(settings.cutoff, settings.day_shift_end, periods)


def now_local():
    return timezone.localtime(timezone.now())


def production_day(settings, when=None):
    """The date whose cut-off started the current production day: 07:30 still belongs to yesterday."""
    when = when or now_local()
    return (when - timedelta(minutes=tm(settings.cutoff))).date()


def check_time(settings, day, time):
    """A clock time must be valid and, on the current production day, not later than now."""
    if not is_time(time):
        raise ValidationError({"detail": "Enter the time as 24-hour HH:MM, for example 14:30."})
    now = now_local()
    schedule = Schedule(settings.cutoff, settings.day_shift_end, [])
    if day == production_day(settings, now) and schedule.pmin(time) > schedule.pmin(now.strftime("%H:%M")):
        raise ValidationError({"detail": f"{time} is later than now ({now:%H:%M}). "
                                         "If it happened before the daily cut-off, choose yesterday."})


def entry_day_and_time(settings, day, time):
    """Where a new receipt or issue belongs. Only today and yesterday (production days) are accepted.
    A blank time means now, so it is only allowed for today."""
    now = now_local()
    today = production_day(settings, now)
    day = day or today
    if day not in (today, today - timedelta(days=1)):
        raise ValidationError({"detail": "Choose today or yesterday as the production day."})
    if not time:
        if day != today:
            raise ValidationError({"detail": "Enter the time it happened yesterday."})
        return day, now.strftime("%H:%M")
    check_time(settings, day, time)
    return day, time
