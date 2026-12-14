"""Zeitfenster, in dem der Jetson fuer Paperless frei ist (z.B. '01:55-04:15', auch ueber Mitternacht)."""
import datetime as dt


def _minutes(clock):
    hour, minute = clock.split(':')
    return int(hour) * 60 + int(minute)


def parse(spec):
    """'01:55-04:15' -> (115, 255); leer -> None."""
    if not spec:
        return None
    start, end = spec.split('-')
    return _minutes(start), _minutes(end)


def inside(spec, now=None):
    span = parse(spec)
    if span is None:
        return True
    now = now or dt.datetime.now()
    value = now.hour * 60 + now.minute
    start, end = span
    return start <= value < end if start < end else value >= start or value < end


def contains_clock(spec, clock):
    hour, minute = (int(x) for x in clock.split(':'))
    return inside(spec, dt.datetime(2000, 1, 1, hour, minute))


def end(spec, now=None):
    """Ende des Fensters, in dem 'now' liegt (oder None ausserhalb / ohne Fenster)."""
    span = parse(spec)
    now = now or dt.datetime.now()
    if span is None or not inside(spec, now):
        return None
    finish = now.replace(hour=span[1] // 60, minute=span[1] % 60, second=0, microsecond=0)
    return finish if finish > now else finish + dt.timedelta(days=1)
