"""Pickup date rules.

The owner opens pickup dates in the dashboard, each with its own cutoff.
A date takes orders while it is today or later and `now` is before its cutoff.

The rule functions take `now` and the opened dates as arguments so they are easy to test.
`upcoming_pickup_dates` is the one place that loads dates from the database.
"""
import datetime

from django.utils import timezone
from django.utils.formats import date_format

from .models import PickupDate


def is_closed(pickup_date, now):
    """True once `now` reaches the cutoff. The only definition of 'closed'."""
    return now >= pickup_date.cutoff


def open_pickup_dates(now, pickup_dates):
    """Opened dates (objects with .date and .cutoff) that still take orders, sorted by date."""
    today = timezone.localtime(now).date()
    return sorted((p for p in pickup_dates if p.date >= today and not is_closed(p, now)), key=lambda p: p.date)


def is_open_pickup_date(day, now, pickup_dates):
    return any(p.date == day for p in open_pickup_dates(now, pickup_dates))


def end_of_day(day):
    """Midnight (local time) at the end of `day`; a cutoff must be before this."""
    return timezone.make_aware(datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time()))


def cutoff_label(cutoff):
    """e.g. 'Fri 5 Dec, 9:00pm'"""
    local = timezone.localtime(cutoff)
    return f"{date_format(local, 'D j M')}, {local.strftime('%I:%M').lstrip('0')}{local.strftime('%p').lower()}"


def upcoming_pickup_dates(now):
    """PickupDates from today onwards (open or closed), sorted by date.

    Each has `.is_closed` and `.cutoff_text` set for templates.
    Pass the result to `open_pickup_dates` to keep only those still taking orders.
    """
    today = timezone.localtime(now).date()
    dates = list(PickupDate.objects.filter(date__gte=today).order_by('date'))
    for p in dates:
        p.is_closed = is_closed(p, now)
        p.cutoff_text = cutoff_label(p.cutoff)
    return dates
