"""
Attendance over a range of dates, read from the presence events that are already stored.

    GET /api/presence/rooms/<id>/report   Teacher or Admin: everyone in the room, one state per period
    GET /api/presence/attendance/me       any signed-in person: their own states, in every room

Both take ?from=YYYY-MM-DD&to=YYYY-MM-DD, days in the room's time zone, and default to the last DEFAULT_DAYS days.
The room report also takes ?format=csv for a spreadsheet. api/presence.http walks through both.

Only periods that have ended are counted, with the states the live dashboard ends on (compute_state): PRESENT, TARDY,
LEFT_EARLY and ABSENT. Two things follow from what is stored:
- A scheduled period exists once someone taps in it, so a day when nobody tapped is not in a report. It is not a day
  when everyone was absent.
- A room keeps who its members are now, not since when, so someone who joined last week reads as ABSENT before that.
"""
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import g, request

from __init__ import db
from api.authorize import token_required
from api.csv_response import csv_response
from api.presence_api import STAFF, PresenceError, PresenceResource, api, compute_state, get_room
from model.presence import (PresenceEvent, PresencePeriod, PresenceRoom, membership_rows, presence_room_members,
                            to_iso_z, utc_now)
from model.presence_schedule import DEFAULT_TIMEZONE, parse_date
from model.user import User

DEFAULT_DAYS = 14
MAX_DAYS = 200  # a school term and a bit
STATES = ("PRESENT", "TARDY", "LEFT_EARLY", "ABSENT")


def room_zone(room):
    return room.schedule.zone if room.schedule else ZoneInfo(DEFAULT_TIMEZONE)


def date_range(zone, now):
    """(first, last) from ?from and ?to, both included. One left out is worked out from the other."""
    today = now.replace(tzinfo=timezone.utc).astimezone(zone).date()
    last = parse_date(request.args["to"], "to") if request.args.get("to") else None
    first = parse_date(request.args["from"], "from") if request.args.get("from") else None
    try:
        last = last or (min(first + timedelta(days=MAX_DAYS - 1), today) if first else today)
        first = first or last - timedelta(days=DEFAULT_DAYS - 1)
    except OverflowError:
        raise PresenceError("from and to must be dates in this century")
    if first > last:
        raise PresenceError("from must not be after to")
    if (last - first).days >= MAX_DAYS:
        raise PresenceError(f"a report covers at most {MAX_DAYS} days")
    return first, last


def ended_periods(room, zone, first, last, now):
    """The room's finished periods that started on a day from first to last, oldest first."""
    def midnight(day):
        return datetime.combine(day, time(0), tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
    try:
        start, end = midnight(first), midnight(last + timedelta(days=1))
    except OverflowError:
        raise PresenceError("from and to must be dates in this century")
    periods = (PresencePeriod.query.filter(PresencePeriod._room_id == room.id, PresencePeriod._start_time >= start,
                                           PresencePeriod._start_time < end)
               .order_by(PresencePeriod._start_time, PresencePeriod.id).all())
    return [period for period in periods if period.end_time <= now]


def counted_events(periods, user=None):
    """{(period id, user id): [enter and exit events in order]} for these periods."""
    if not periods:
        return {}
    query = PresenceEvent.query.filter(PresenceEvent._period_id.in_([p.id for p in periods]),
                                       PresenceEvent._type.in_(["enter", "exit"]))
    if user is not None:
        query = query.filter(PresenceEvent._user_id == user.id)
    found = {}
    for event in query.order_by(PresenceEvent._occurred_at, PresenceEvent.id):
        found.setdefault((event._period_id, event.user_id), []).append(event)
    return found


def state_in(period, user_id, enrolled, events, now):
    """One person's state in a finished period, or None when it was not theirs. enrolled is {user id: period name,
    or None for every period}; as on the dashboard, a manual period is for every member. Someone who tapped in
    counts whether or not they are enrolled."""
    taps = events.get((period.id, user_id), [])
    expected = user_id in enrolled and (period.source == "manual" or enrolled[user_id] in (None, period.name))
    return compute_state(taps, period, now) if taps or expected else None


def period_view(period, zone):
    local = period.start_time.replace(tzinfo=timezone.utc).astimezone(zone)
    return {"id": period.id, "name": period.name, "date": local.date().isoformat(), "source": period.source,
            "start_time": to_iso_z(period.start_time), "end_time": to_iso_z(period.end_time)}


def totals(states):
    counted = Counter(states)
    return {state: counted[state] for state in STATES}


def room_report(room, first, last, zone, now):
    periods = ended_periods(room, zone, first, last, now)
    events = counted_events(periods)
    rows = membership_rows(room)
    enrolled = {user.id: name for user, name in rows}
    people = {user.id: user for user, _ in rows}
    visitors = {user_id for _, user_id in events} - people.keys()
    if visitors:
        people.update({user.id: user for user in User.query.filter(User.id.in_(visitors))})

    students = []
    for user in sorted(people.values(), key=lambda u: (u.name or "").lower()):
        states = {p.id: state_in(p, user.id, enrolled, events, now) for p in periods}
        states = {period_id: state for period_id, state in states.items() if state}
        students.append({"uid": user.uid, "name": user.name, "member": user.id in enrolled,
                         "period_name": enrolled.get(user.id), "totals": totals(states.values()), "states": states})
    return {"room": {"id": room.id, "name": room.name}, "from": first.isoformat(), "to": last.isoformat(),
            "timezone": str(zone), "periods": [period_view(p, zone) for p in periods], "students": students}


def report_csv(report):
    header = ["Name", "UID", "Enrolled in", "Present", "Tardy", "Left early", "Absent"]
    header += [f"{period['date']} {period['name']}" for period in report["periods"]]
    rows = [header]
    for student in report["students"]:
        enrolled = (student["period_name"] or "Every period") if student["member"] else "Not a member"
        rows.append([student["name"], student["uid"], enrolled, *(student["totals"][state] for state in STATES),
                     *(student["states"].get(period["id"], "") for period in report["periods"])])
    name = f"attendance-room-{report['room']['id']}-{report['from']}-to-{report['to']}.csv"
    return csv_response(name, rows)


def my_attendance(user, now):
    """The person's own finished periods in every room they belong to or have tapped in. Never anyone else's."""
    joined = dict(db.session.query(presence_room_members.c.room_id, presence_room_members.c.period_name)
                  .filter(presence_room_members.c.user_id == user.id).all())
    tapped = {row[0] for row in db.session.query(PresenceEvent._room_id)
              .filter(PresenceEvent._user_id == user.id).distinct()}
    rooms = PresenceRoom.query.filter(PresenceRoom.id.in_(joined.keys() | tapped)).order_by(PresenceRoom._name).all()
    answer = []
    for room in rooms:
        zone = room_zone(room)
        first, last = date_range(zone, now)
        enrolled = {user.id: joined[room.id]} if room.id in joined else {}
        periods = ended_periods(room, zone, first, last, now)
        events = counted_events(periods, user)
        records = [{**period_view(p, zone), "state": state_in(p, user.id, enrolled, events, now)} for p in periods]
        records = [record for record in reversed(records) if record["state"]]  # newest first
        answer.append({"room_id": room.id, "room": room.name, "from": first.isoformat(), "to": last.isoformat(),
                       "timezone": str(zone), "totals": totals(r["state"] for r in records), "periods": records})
    return {"uid": user.uid, "name": user.name, "rooms": answer}


class PresenceReport:
    class _RoomReport(PresenceResource):
        @token_required(STAFF)
        def get(self, room_id):
            """Everyone's attendance in this room: ?from, ?to, and ?format=csv for a spreadsheet."""
            room, now = get_room(room_id), utc_now()
            wanted = request.args.get("format", "json").lower()
            if wanted not in ("json", "csv"):
                raise PresenceError("format must be json or csv")
            zone = room_zone(room)
            report = room_report(room, *date_range(zone, now), zone, now)
            return report_csv(report) if wanted == "csv" else report

    class _MyAttendance(PresenceResource):
        @token_required()
        def get(self):
            """The caller's own attendance: ?from, ?to."""
            now = utc_now()
            date_range(ZoneInfo(DEFAULT_TIMEZONE), now)  # a bad date is refused even for someone in no room
            return my_attendance(g.current_user, now)

    api.add_resource(_RoomReport, '/rooms/<int:room_id>/report')
    api.add_resource(_MyAttendance, '/attendance/me')
