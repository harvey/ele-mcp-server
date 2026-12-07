"""Classes and exams from the student's personal timetable feed (an iCalendar subscription URL).

ELE doesn't hold the exam timetable. MyTimetable gives every student a personal iCal subscription link, which
includes exams once they are published. Each event's description carries "Type: Exam" and "Name or code: ECM2426"
lines; other feeds still work, just without those two fields.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import recurring_ical_events
from icalendar import Calendar


class TimetableError(Exception):
    pass


def _fields(description: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in re.split(r"\n\s*\n", description):
        key, sep, value = part.partition(":")
        if sep:
            out[key.strip().lower()] = value.strip()
    return out


def _local(value: datetime | date, tz: ZoneInfo) -> dict:
    if isinstance(value, datetime):
        dt = value.astimezone(tz) if value.tzinfo else value.replace(tzinfo=tz)
        return {"local": dt.strftime("%a %d %b %Y, %H:%M"), "iso": dt.isoformat()}
    return {"local": value.strftime("%a %d %b %Y"), "iso": value.isoformat()}


async def events(http: httpx.AsyncClient, url: str, start: date, end: date, tz: ZoneInfo) -> list[dict]:
    try:
        resp = await http.get(url)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise TimetableError(f"The timetable feed could not be read ({type(exc).__name__}).") from exc
    try:
        cal = Calendar.from_ical(resp.content)
    except ValueError as exc:
        raise TimetableError("The timetable feed is not a valid calendar.") from exc
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end):
        f = _fields(str(ev.get("DESCRIPTION", "")))
        starts = ev.decoded("DTSTART")
        ends = ev.decoded("DTEND") if ev.get("DTEND") else None
        out.append(
            {
                "title": str(ev.get("SUMMARY", "")).strip(),
                "type": f.get("type") or None,
                "module": f.get("name or code") or None,
                "start": _local(starts, tz),
                "end": _local(ends, tz) if ends else None,
                "location": str(ev.get("LOCATION", "")).strip() or None,
                "staff": f.get("staff member(s)") or None,
            }
        )
    out.sort(key=lambda e: e["start"]["iso"])
    return out


def window(start_date: str | None, days: int, today: date) -> tuple[date, date]:
    try:
        start = date.fromisoformat(start_date) if start_date else today
    except ValueError as exc:
        raise TimetableError("start_date must look like 2027-01-05.") from exc
    return start, start + timedelta(days=days)
