"""Zeitfenster, in dem der Jetson fuer Paperless frei ist (z.B. '01:55-04:15', auch ueber Mitternacht).

Alle Uhrzeiten gelten in der konfigurierten Zeitzone (Standard Europe/Berlin), nicht in der Systemzeit:
Der Raspberry laeuft auf GMT, das Paperless-Fenster des Jetson ist aber deutsche Zeit.
"""
import datetime as dt
from zoneinfo import ZoneInfo

DEFAULT_TZ = 'Europe/Berlin'


def _minutes(clock):
    hour, minute = clock.split(':')
    return int(hour) * 60 + int(minute)


def parse(spec):
    """'01:55-04:15' -> (115, 255); leer -> None."""
    if not spec:
        return None
    start, end = spec.split('-')
    return _minutes(start), _minutes(end)


def now(tz=DEFAULT_TZ):
    return dt.datetime.now(ZoneInfo(tz or DEFAULT_TZ))


def _local(current, tz):
    if current is None:
        return now(tz)
    if current.tzinfo is None:
        return current
    return current.astimezone(ZoneInfo(tz or DEFAULT_TZ))


def inside(spec, current=None, tz=DEFAULT_TZ):
    span = parse(spec)
    if span is None:
        return True
    local = _local(current, tz)
    value = local.hour * 60 + local.minute
    start, end = span
    return start <= value < end if start < end else value >= start or value < end


def contains_clock(spec, clock):
    hour, minute = (int(x) for x in clock.split(':'))
    return inside(spec, dt.datetime(2000, 1, 1, hour, minute))


def end(spec, current=None, tz=DEFAULT_TZ):
    """Ende des Fensters, in dem 'current' liegt (oder None ausserhalb / ohne Fenster)."""
    span = parse(spec)
    local = _local(current, tz)
    if span is None or not inside(spec, local, tz):
        return None
    finish = local.replace(hour=span[1] // 60, minute=span[1] % 60, second=0, microsecond=0)
    return finish if finish > local else finish + dt.timedelta(days=1)
