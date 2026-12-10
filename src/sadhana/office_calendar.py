"""The office calendar: opening hours, holidays, who works which day, and which minutes are booked.

Besides lunch, an office's schedule has blockouts, as practice software keeps them on each provider's column:
- `lunch_by_provider`: staggered lunches (one provider eats while another keeps working), else the office lunch
- `blockouts`: recurring time off the schedule, for everyone, a column or named providers, on some or all days:
  end-of-day charting, a meeting, a standing break. A start is a clock time, or "open+N" / "close-N"
- `time_off`: dated days away for a provider (vacation, continuing education); they do not work those days

Used by the optimizer to find open slots in a real schedule, and by the simulator to book its history.
"""

from __future__ import annotations

from bisect import insort
from datetime import date, timedelta
from typing import Any

Row = dict[str, Any]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WINDOWS = {
    "early_morning": (0, 600),
    "midday": (600, 900),
    "evening": (960, 1440),
    "after_school": (900, 1440),
    "saturday": (0, 1440),
    "any": (0, 1440),
}
DOCTOR_ROLES = {"owner_dentist", "associate_dentist"}


def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, 28))


def age_at(birth: date, d: date) -> int:
    return d.year - birth.year - ((d.month, d.day) < (birth.month, birth.day))


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def holidays(years: range) -> set[date]:
    """Days most dental offices are closed: New Year's Day, Memorial Day, July 4, Labor Day, Thanksgiving and
    Christmas Day. A fixed-date holiday on a Saturday also closes the Friday before, and one on a Sunday the Monday
    after (observed). Christmas Eve and New Year's Eve are half days (see half_days); holidays most offices stay open
    on (Presidents' Day, MLK Day, Columbus Day, Veterans Day, Juneteenth, Good Friday) are open unless the office
    lists them (`holidays` in its settings, see office_closures)."""
    out: set[date] = set()
    for y in years:
        thanksgiving = nth_weekday(y, 11, 3, 4)
        for fixed in (date(y, 1, 1), date(y, 7, 4), date(y, 12, 25)):
            out.add(fixed)
            if fixed.weekday() == 5:
                out.add(fixed - timedelta(days=1))
            elif fixed.weekday() == 6:
                out.add(fixed + timedelta(days=1))
        out |= {
            nth_weekday(y, 5, 0, -1),  # Memorial Day
            nth_weekday(y, 9, 0, 1),  # Labor Day
            thanksgiving,
        }
    return out


HALF_DAYS_DEFAULT = ["christmas_eve", "new_years_eve"]


def _easter(y: int) -> date:
    """Western Easter (the anonymous Gregorian computus)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    return date(y, month, (h + l_ - 7 * m + 114) % 31 + 1)


# dates that follow other calendars, through 2028 (add a year each January)
LUNAR_NEW_YEAR = {2023: date(2023, 1, 22), 2024: date(2024, 2, 10), 2025: date(2025, 1, 29), 2026: date(2026, 2, 17),
                  2027: date(2027, 2, 6), 2028: date(2028, 1, 26)}  # fmt: skip
ROSH_HASHANAH = {2023: date(2023, 9, 16), 2024: date(2024, 10, 3), 2025: date(2025, 9, 23), 2026: date(2026, 9, 12),
                 2027: date(2027, 10, 2), 2028: date(2028, 9, 21)}  # fmt: skip
YOM_KIPPUR = {2023: date(2023, 9, 25), 2024: date(2024, 10, 12), 2025: date(2025, 10, 2), 2026: date(2026, 9, 21),
              2027: date(2027, 10, 11), 2028: date(2028, 9, 30)}  # fmt: skip


def office_closures(office: Row, years: set[int]) -> set[date]:
    """An office's own closed days beyond the usual list: named holidays it closes for, and set dates."""
    h = office.get("holidays", {})
    named = _named()
    out = {date.fromisoformat(d) for d in h.get("dates", [])}
    for name in h.get("also_closed", []):
        for y in years:
            d = named[name](y)
            if d is not None:
                out.add(d)
    return out


def half_days(office: Row, years: set[int]) -> set[date]:
    """Days the office opens as usual and closes early (Christmas Eve and New Year's Eve unless it says otherwise)."""
    h = office.get("holidays", {})
    named = _named()
    return {d for name in h.get("half_days", HALF_DAYS_DEFAULT) for y in years if (d := named[name](y)) is not None}


def _named() -> dict:
    return {
        "christmas_eve": lambda y: date(y, 12, 24),
        "new_years_eve": lambda y: date(y, 12, 31),
        "day_after_thanksgiving": lambda y: nth_weekday(y, 11, 3, 4) + timedelta(days=1),
        "good_friday": lambda y: _easter(y) - timedelta(days=2),
        "lunar_new_year": LUNAR_NEW_YEAR.get,
        "rosh_hashanah": ROSH_HASHANAH.get,
        "yom_kippur": YOM_KIPPUR.get,
    }


def holiday_week(d: date) -> bool:
    thanksgiving = nth_weekday(d.year, 11, 3, 4)
    return (
        (d.month == 12 and d.day >= 20)
        or (d.month == 1 and d.day <= 2)
        or (d.month == 7 and d.day <= 7)
        or abs((d - thanksgiving).days) <= 3
    )


def works_on(staff: Row, d: date) -> bool:
    """Weekly staff work their listed days; visiting specialists come on set weeks of the month."""
    if DAYS[d.weekday()] not in staff["days"]:
        return False
    week = (d.day - 1) // 7
    freq = staff.get("frequency", "")
    if freq.startswith("2"):
        return week in (0, 2)
    if freq.startswith("1"):
        return week == 1
    return True


class Calendar:
    """Hygiene, doctor and specialist columns: who works which day and which minutes are booked."""

    def __init__(self, office: Row, closed: set[date]) -> None:
        self.office = office
        # the usual closures for the years asked for, plus this office's own; half days close early
        years = {d.year for d in closed}
        self.closed = set(closed) | office_closures(office, years)
        self.half = half_days(office, years) - self.closed
        self.half_close = to_min(office.get("holidays", {}).get("half_day_close", "13:00"))
        staff = office["staff"]
        self.columns: dict[str, list[Row]] = {
            "hygiene": [s for s in staff if s["role"] == "hygienist"],
            "doctor": [s for s in staff if s["role"] in DOCTOR_ROLES],
            "specialist": [s for s in staff if s["role"] == "specialist"],
        }
        self.speed = {s["id"]: float(s.get("speed", 1.0)) for s in staff}
        lunch = office.get("lunch")
        self.lunch = (to_min(lunch[0]), to_min(lunch[1])) if lunch else None
        self.lunch_by = {p: (to_min(a), to_min(b)) for p, (a, b) in office.get("lunch_by_provider", {}).items()}
        self.rules = office.get("blockouts", [])
        self.time_off: dict[str, list[tuple[date, date]]] = {}
        for t in office.get("time_off", []):
            span = (date.fromisoformat(t["from"]), date.fromisoformat(t["to"]))
            self.time_off.setdefault(t["provider"], []).append(span)
        self.turnover = int(office.get("turnover_min", 10))
        self.booked: dict[tuple[date, str], list[tuple[int, int]]] = {}
        self.free_min: dict[tuple[date, str], int] = {}
        self._day: dict[date, tuple[tuple[int, int] | None, dict[str, list[str]]]] = {}

    def _info(self, d: date) -> tuple[tuple[int, int] | None, dict[str, list[str]]]:
        if d not in self._day:
            h = self.office["hours"].get(DAYS[d.weekday()])
            hrs = None if d in self.closed or not h else (to_min(h[0]), to_min(h[1]))
            if hrs and d in self.half:
                hrs = (hrs[0], min(hrs[1], self.half_close)) if self.half_close > hrs[0] else None
            cols = {
                c: [s["id"] for s in staff if works_on(s, d) and not self.away(s["id"], d)] if hrs else []
                for c, staff in self.columns.items()
            }
            self._day[d] = (hrs, cols)
        return self._day[d]

    def hours(self, d: date) -> tuple[int, int] | None:
        return self._info(d)[0]

    def providers(self, d: date, column: str = "hygiene") -> list[str]:
        return self._info(d)[1][column]

    def away(self, pid: str, d: date) -> bool:
        """On vacation or continuing education that day."""
        return any(a <= d <= b for a, b in self.time_off.get(pid, []))

    def _clock(self, v: str, hrs: tuple[int, int]) -> int:
        if v.startswith("open"):
            return hrs[0] + int(v[4:] or 0)
        if v.startswith("close"):
            return hrs[1] + int(v[5:] or 0)
        return to_min(v)

    def blocked(self, d: date, pid: str) -> list[tuple[int, int]]:
        """Time off the schedule for one provider on one day: their lunch and the office's blockouts."""
        hrs = self.hours(d)
        if hrs is None:
            return []
        lunch = self.lunch_by.get(pid, self.lunch)
        out = [lunch] if lunch else []
        column = self._column_of(pid)
        for r in self.rules:
            if "days" in r and DAYS[d.weekday()] not in r["days"]:
                continue
            who = r.get("who", "all")
            if not (who == "all" or who == column or (isinstance(who, list) and pid in who)):
                continue
            s = self._clock(r["start"], hrs)
            s, e = max(s, hrs[0]), min(s + int(r["minutes"]), hrs[1])
            if e > s:
                out.append((s, e))
        return sorted(out)

    def available(self, d: date, pid: str) -> int:
        """Minutes one provider can see patients that day: open hours less lunch and blockouts."""
        hrs = self.hours(d)
        if hrs is None:
            return 0
        total, t = 0, hrs[0]
        for s, e in self.blocked(d, pid):  # merged, so overlapping blockouts count once
            s, e = max(s, t), min(e, hrs[1])
            if e > s:
                total += e - s
                t = e
        return hrs[1] - hrs[0] - total

    def day_minutes(self, d: date) -> int:
        hrs = self.hours(d)
        if not hrs:
            return 0
        return hrs[1] - hrs[0] - (self.lunch[1] - self.lunch[0] if self.lunch else 0)

    def capacity(self, d: date, column: str = "hygiene") -> int:
        return sum(self.available(d, p) for p in self.providers(d, column))

    def duration(self, pid: str, minutes: int) -> int:
        """Slower providers (a junior dentist) take longer; rounded up to 10-minute blocks."""
        m = round(minutes * self.speed.get(pid, 1.0))
        return m + (-m % 10)

    def _busy(self, d: date, pid: str) -> list[tuple[int, int]]:
        key = (d, pid)
        if key not in self.booked:
            self.booked[key] = self.blocked(d, pid)
            self.free_min[key] = self.available(d, pid)
        return self.booked[key]

    def _fit(
        self, d: date, pid: str, minutes: int, window: tuple[int, int], extra: list[tuple[int, int]] | None
    ) -> int | None:
        hrs = self.hours(d)
        if hrs is None:
            return None
        busy = self._busy(d, pid)
        if self.free_min[(d, pid)] < minutes:
            return None
        if extra:
            busy = sorted(busy + extra)
        open_, close = hrs
        t = max(open_, window[0])
        t += -t % 10
        for b_start, b_end in busy:
            if t + minutes + self.turnover <= b_start:
                break
            t = max(t, b_end)
        if t + minutes <= close and t < window[1]:
            return t
        return None

    def find(
        self,
        earliest: date,
        minutes: int,
        pref: str,
        column: str = "hygiene",
        allowed: set[str] | None = None,
        patient_busy: dict[date, list[tuple[int, int]]] | None = None,
        horizon: int = 180,
    ) -> tuple[date, str, int, int] | None:
        """First opening on or after `earliest`: (day, provider, start minute, length). Tries the patient's
        preferred time for five weeks first, then any time."""
        passes = [True, False] if pref != "any" and horizon > 35 else [False]
        for strict in passes:
            for i in range(35 if strict else horizon):
                d = earliest + timedelta(days=i)
                hrs, cols = self._info(d)
                if hrs is None:
                    continue
                window = WINDOWS["any"]
                if strict:
                    if pref == "saturday" and d.weekday() != 5:
                        continue
                    if not (pref == "after_school" and d.weekday() == 5):
                        window = WINDOWS.get(pref, WINDOWS["any"])
                    if window[0] >= hrs[1] - minutes:
                        continue
                provs = [p for p in cols[column] if allowed is None or p in allowed]
                extra = patient_busy.get(d) if patient_busy else None
                for pid in sorted(provs, key=lambda x: (-self.free_min.get((d, x), 10_000), x)):
                    length = self.duration(pid, minutes)
                    t = self._fit(d, pid, length, window, extra)
                    if t is not None:
                        return d, pid, t, length
        return None

    def gaps(self, d: date, pid: str, min_minutes: int = 30) -> list[tuple[int, int]]:
        """Open stretches in one provider's day: (start minute, usable minutes), turnover already allowed for."""
        hrs = self.hours(d)
        if hrs is None or pid not in self.providers(d, self._column_of(pid)):
            return []
        open_, close = hrs
        out, t = [], open_
        for b_start, b_end in self._busy(d, pid):
            usable = b_start - t - self.turnover
            if usable >= min_minutes:
                out.append((t, usable))
            t = max(t, b_end)
        if close - t >= min_minutes:
            out.append((t, close - t))
        return out

    def _column_of(self, pid: str) -> str:
        for column, staff in self.columns.items():
            if any(s["id"] == pid for s in staff):
                return column
        return ""

    def take_out(self, d: date, pid: str) -> None:
        """A provider out unplanned ("all": the office closed): nothing more is booked with them that day."""
        hrs = self.hours(d)
        if hrs is None:
            return
        for p in [x for c in self.columns for x in self.providers(d, c)] if pid == "all" else [pid]:
            self._busy(d, p)
            insort(self.booked[(d, p)], (hrs[0], hrs[1]))
            self.free_min[(d, p)] = 0

    def book(self, d: date, pid: str, start: int, minutes: int) -> None:
        insort(self._busy(d, pid), (start, start + minutes + self.turnover))
        self.free_min[(d, pid)] -= minutes + self.turnover

    def free(self, d: date, pid: str, start: int, minutes: int) -> None:
        self.booked[(d, pid)].remove((start, start + minutes + self.turnover))
        self.free_min[(d, pid)] += minutes + self.turnover
