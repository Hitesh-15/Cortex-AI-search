"""US Eastern time & NYSE trading calendar helpers (weekend, holiday, and Sunday self-review checks)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone, tzinfo

try:
    from zoneinfo import ZoneInfo
    _ET_ZONE: tzinfo | None = ZoneInfo("America/New_York")
except Exception:
    _ET_ZONE = None


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """Return the n-th occurrence (1-indexed) of weekday (0=Mon..6=Sun) in month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    cur = nxt - timedelta(days=1)
    offset = (cur.weekday() - weekday) % 7
    return cur - timedelta(days=offset)


def _observed_fixed(d: date) -> date:
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian Easter Sunday algorithm (for NYSE Good Friday)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


class _FallbackUSEastern(tzinfo):
    """Deterministic US Eastern DST fallback if system tzdata is unavailable."""

    def _is_dst(self, dt_utc_naive: datetime) -> bool:
        yr = dt_utc_naive.year
        dst_start = datetime.combine(_nth_weekday(yr, 3, 6, 2), time(7, 0))  # 2AM EST = 7AM UTC
        dst_end = datetime.combine(_nth_weekday(yr, 11, 6, 1), time(6, 0))   # 2AM EDT = 6AM UTC
        return dst_start <= dt_utc_naive < dst_end

    def utcoffset(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(hours=-5)
        naive_utc = dt.replace(tzinfo=None) + timedelta(hours=5)
        return timedelta(hours=-4 if self._is_dst(naive_utc) else -5)

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=1) if self.utcoffset(dt) == timedelta(hours=-4) else timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return "EDT" if self.utcoffset(dt) == timedelta(hours=-4) else "EST"


ET_TZ: tzinfo = _ET_ZONE if _ET_ZONE is not None else _FallbackUSEastern()


def to_et(dt: datetime | None = None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc).astimezone(ET_TZ)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ET_TZ)


def now_et() -> datetime:
    return to_et(None)


def today_et_str(dt: datetime | None = None) -> str:
    return to_et(dt).strftime("%Y-%m-%d")


def nyse_holidays(year: int) -> set[date]:
    """Return observed NYSE market holiday dates for a given calendar year."""
    holidays = {
        _observed_fixed(date(year, 1, 1)),          # New Year's Day
        _nth_weekday(year, 1, 0, 3),                # MLK Jr. Day (3rd Mon Jan)
        _nth_weekday(year, 2, 0, 3),                # Presidents' Day (3rd Mon Feb)
        _easter_sunday(year) - timedelta(days=2),   # Good Friday
        _last_weekday(year, 5, 0),                  # Memorial Day (last Mon May)
        _observed_fixed(date(year, 7, 4)),          # Independence Day
        _nth_weekday(year, 9, 0, 1),                # Labor Day (1st Mon Sep)
        _nth_weekday(year, 11, 3, 4),               # Thanksgiving (4th Thu Nov)
        _observed_fixed(date(year, 12, 25)),        # Christmas Day
    }
    if year >= 2022:
        holidays.add(_observed_fixed(date(year, 6, 19)))  # Juneteenth
    return holidays


def is_nyse_trading_day(dt_or_date: datetime | date) -> bool:
    d = to_et(dt_or_date).date() if isinstance(dt_or_date, datetime) else dt_or_date
    if d.weekday() >= 5:
        return False
    return d not in nyse_holidays(d.year)


def is_market_hours_et(dt: datetime | None = None) -> bool:
    cur = to_et(dt)
    if not is_nyse_trading_day(cur):
        return False
    t = cur.time()
    return time(9, 30) <= t <= time(16, 0)


def next_nyse_trading_day(d: date) -> date:
    cur = d + timedelta(days=1)
    while not is_nyse_trading_day(cur):
        cur += timedelta(days=1)
    return cur


def is_sunday_self_review_due(dt: datetime | None = None, hour_et: int = 18) -> bool:
    cur = to_et(dt)
    return cur.weekday() == 6 and cur.hour >= hour_et
