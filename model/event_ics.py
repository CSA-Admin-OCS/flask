"""Events as an iCalendar file (RFC 5545), which Google Calendar, Apple Calendar and Outlook subscribe to or import."""
from datetime import date, timedelta

SITE = "https://pages.opencodingsociety.com"  # event pages are on Pages; page_path is the path there
MAX_LINE_BYTES = 75  # a longer line continues on the next, which starts with a space


def _text(value):
    """value as a TEXT property. A line break becomes the two characters \\n, so no value can add a line of its own."""
    text = str(value).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return "\\n".join(text.splitlines())


def _fold(line):
    parts, size = [""], 0
    for character in line:
        width = len(character.encode("utf-8"))
        if size + width > MAX_LINE_BYTES:
            parts.append(" ")
            size = 1
        parts[-1] += character
        size += width
    return "\r\n".join(parts)


def _utc(moment):
    """A naive UTC datetime as an iCalendar UTC time."""
    return moment.strftime("%Y%m%dT%H%M%SZ")


def _times(event, written):
    """An all-day event is a date, and an event with no end_time has only a start: the service keeps its end as the
    midnight after, which a calendar would draw as a block to the end of the day."""
    if not written["start_time"]:
        day = date.fromisoformat(written["date"])
        return [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
    lines = [f"DTSTART:{_utc(event.starts_at)}"]
    return lines + [f"DTEND:{_utc(event.ends_at)}"] if written["end_time"] else lines


def _event_lines(event):
    written = event.read(full=False, counts={})  # as anyone sees it
    place = written.get("location") or {}
    where = ", ".join(place[key] for key in ("name", "address") if place.get(key)) or place.get("url")
    about = "\n\n".join(text for text in (event.notice, written.get("description")) if text)
    changed = _utc(event.updated_at)
    # The UID is the event's id, so a calendar updates the event it has when the time or title changes
    lines = ["BEGIN:VEVENT", f"UID:event-{event.id}@flask.opencodingsociety.com", f"DTSTAMP:{changed}",
             f"LAST-MODIFIED:{changed}", *_times(event, written), f"SUMMARY:{_text(event.title)}"]
    if where:
        lines.append(f"LOCATION:{_text(where)}")
    if about:
        lines.append(f"DESCRIPTION:{_text(about)}")
    return lines + [f"URL:{SITE}{event.page_path}", "END:VEVENT"]


def calendar(events):
    """The events as one .ics document."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Open Coding Society//Event Service//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:Open Coding Society events"]
    for event in events:
        lines += _event_lines(event)
    return "\r\n".join(_fold(line) for line in lines + ["END:VCALENDAR"]) + "\r\n"
