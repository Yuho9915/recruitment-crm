import hashlib
from datetime import datetime, timedelta


def md5_text(text):
    return hashlib.md5(text.encode('utf-8')).hexdigest()


def now_text():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def mask_text(value):
    if not value:
        return ''
    if len(value) <= 4:
        return '*' * len(value)
    return value[:2] + '*' * (len(value) - 4) + value[-2:]


def parse_dt(value):
    if not value:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def fmt_dt(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S') if dt else ''


def period_range(period):
    now = datetime.now()
    start = None
    if period == 'today':
        start = datetime(now.year, now.month, now.day)
    elif period == 'week':
        start = datetime(now.year, now.month, now.day) - timedelta(days=now.weekday())
    elif period == 'month':
        start = datetime(now.year, now.month, 1)
    return start, now
