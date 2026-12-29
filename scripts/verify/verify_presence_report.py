#!/usr/bin/env python3
"""Verify the attendance reports (api/presence_report.py): the room report for a Teacher or Admin, as JSON and CSV,
and a person's own attendance.

Runs against a throwaway SQLite DB, and checksums the real dev DB before and after to prove it was never touched.

Usage:  python scripts/verify/verify_presence_report.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import csv, hashlib, io, os, secrets, sys, tempfile
from datetime import datetime, timedelta

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-presence-report-signing-key")

REAL_DB = os.path.join(REPO, "instance", "volumes", "user_management.db")
PASSWORD = "Aa1!" + secrets.token_urlsafe(16)  # new every run; the accounts live only in a throwaway database
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    real_before = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    tmp = tempfile.mkdtemp(prefix="presence-report-")

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(tmp, 'new.db')}")
    import main  # noqa: F401  registers every model and blueprint
    from model.presence import PresenceEvent, PresencePeriod, PresenceRoom, set_membership, utc_now
    from model.presence_schedule import PresenceSchedule
    from model.user import User

    app.config["TESTING"] = True
    app.config["PROPAGATE_EXCEPTIONS"] = False  # an error in a route answers 500, as it does in production
    with app.app_context():
        db.create_all()
        people = {}
        for uid, name, role in (("zz_teacher", "Terry Teacher", "Teacher"), ("zz_on_time", "Ana", "User"),
                                ("zz_late", "Ben", "User"), ("zz_absent", "=HYPERLINK(1)", "User"),
                                ("zz_other_period", "Dee", "User"), ("zz_visitor", "Eli", "User"),
                                ("zz_nobody", "Fay", "User")):
            people[uid] = User(name=name, uid=uid, password=PASSWORD, role=role).create({"email": f"{uid}@example.com"})
            people[uid].activate()

        schedule = PresenceSchedule(name="Bells", timezone="America/Los_Angeles", grace_seconds=300)
        schedule.set_blocks([{"name": "Period 1", "weekdays": "mon,tue,wed,thu,fri", "start": "08:30", "end": "09:40"},
                             {"name": "Period 2", "weekdays": "mon,tue,wed,thu,fri", "start": "09:45", "end": "10:55"}])
        db.session.add(schedule)
        db.session.flush()
        room = PresenceRoom(name="A101", schedule_id=schedule.id)
        other_room = PresenceRoom(name="B202")
        db.session.add_all([room, other_room])
        db.session.flush()
        for uid in ("zz_on_time", "zz_late", "zz_absent"):
            set_membership(room, people[uid], "Period 1")
        set_membership(room, people["zz_other_period"], "Period 2")

        def period(start, name="Period 1", source="scheduled", minutes=70, where=room):
            row = PresencePeriod(room_id=where.id, name=name, start_time=start, duration_seconds=minutes * 60,
                                 grace_seconds=300, source=source)
            db.session.add(row)
            db.session.flush()
            return row

        def tap(uid, row, minute, kind):
            when = row.start_time + timedelta(minutes=minute)
            db.session.add(PresenceEvent(event_id=secrets.token_hex(8), source="rfid", user_id=people[uid].id,
                                         room_id=row.room_id, period_id=row.id, type=kind, occurred_at=when,
                                         received_at=when, tag_uid=None, device_id=None))

        now = utc_now()
        # 04:00 UTC on the 2nd is still the evening of the 1st in Los Angeles
        first = period(datetime(2026, 11, 2, 16, 30))
        evening = period(datetime(2026, 11, 3, 4, 0), name="Club night", source="manual")
        running = period(now - timedelta(minutes=5), name="Period 1", minutes=60)
        tap("zz_on_time", first, 1, "enter")
        tap("zz_late", first, 20, "enter")
        tap("zz_late", first, 40, "exit")
        tap("zz_visitor", first, 2, "enter")
        tap("zz_on_time", evening, 1, "enter")
        tap("zz_on_time", running, 1, "enter")
        elsewhere = period(datetime(2026, 11, 2, 16, 30), where=other_room, source="manual")
        tap("zz_visitor", elsewhere, 30, "enter")
        db.session.commit()
        room_id, first_id, evening_id = room.id, first.id, evening.id

    def login(uid):
        client = app.test_client()
        r = client.post("/login", data={"username": uid, "password": PASSWORD})
        assert r.status_code in (200, 302), (uid, r.status_code)
        return client

    url = f"/api/presence/rooms/{room_id}/report"
    days = "?from=2026-11-02&to=2026-11-02"
    check("a caller with no account is refused", app.test_client().get(url).status_code == 401)
    check("a student can't read the room report", login("zz_late").get(url).status_code == 403)

    teacher = login("zz_teacher")
    r = teacher.get(url + days)
    report = r.get_json()
    states = {s["uid"]: s["states"] for s in report["students"]}
    one = str(first_id)
    check("the teacher gets both periods of that local day", r.status_code == 200
          and [p["id"] for p in report["periods"]] == [first_id, evening_id], str(report.get("periods")))
    check("a late-evening period is dated by the room's clock, not UTC",
          [p["date"] for p in report["periods"]] == ["2026-11-02", "2026-11-02"], str(report["periods"]))
    check("on time is PRESENT", states["zz_on_time"][one] == "PRESENT")
    check("late and then gone is LEFT_EARLY", states["zz_late"][one] == "LEFT_EARLY")
    check("no tap is ABSENT", states["zz_absent"][one] == "ABSENT")
    check("a student of another period has no state in this one", one not in states["zz_other_period"])
    check("a manual period is for every member", states["zz_other_period"][str(evening_id)] == "ABSENT")
    check("someone who tapped in without being a member is listed", states["zz_visitor"] == {one: "PRESENT"}, str(states["zz_visitor"]))
    check("someone who is neither a member nor tapped in is not", "zz_nobody" not in states)
    by_uid = {s["uid"]: s for s in report["students"]}
    check("totals add up", by_uid["zz_on_time"]["totals"] == {"PRESENT": 2, "TARDY": 0, "LEFT_EARLY": 0, "ABSENT": 0},
          str(by_uid["zz_on_time"]["totals"]))

    recent = teacher.get(url).get_json()
    check("a period that is still running is left out", recent["periods"] == [], str(recent["periods"]))
    check("the default range is 14 days",
          (datetime.fromisoformat(recent["to"]) - datetime.fromisoformat(recent["from"])).days == 13, str(recent["from"]))

    r = teacher.get(url + days + "&format=csv")
    rows = list(csv.reader(io.StringIO(r.data.decode("utf-8-sig"))))
    check("format=csv is a CSV download", r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"])
    check("the CSV has a column for each period", rows[0][-2:] == ["2026-11-02 Period 1", "2026-11-02 Club night"], str(rows[0]))
    line = {row[1]: row for row in rows[1:]}
    check("a row reads name, uid, period, totals, states",
          line["zz_late"] == ["Ben", "zz_late", "Period 1", "0", "0", "1", "1", "LEFT_EARLY", "ABSENT"], str(line["zz_late"]))
    check("a name that starts like a formula is text", line["zz_absent"][0] == "'=HYPERLINK(1)", line["zz_absent"][0])

    for query in ("?from=soon", "?from=2026-11-03&to=2026-11-02", "?from=2025-01-01&to=2026-01-01", "?format=xml",
                  "?to=0001-01-01", "?from=9999-12-31&to=9999-12-31"):
        r = teacher.get(url + query)
        check(f"{query} is a 400 with a message", r.status_code == 400 and r.get_json().get("message"), f"{r.status_code} {r.data[:200]}")
    check("an unknown room is a 404", teacher.get("/api/presence/rooms/9999/report").status_code == 404)

    mine = "/api/presence/attendance/me"
    check("my attendance needs an account", app.test_client().get(mine).status_code == 401)
    body = login("zz_late").get(mine + days).get_json()
    check("a student sees their own periods, newest first",
          [(p["name"], p["state"]) for p in body["rooms"][0]["periods"]] == [("Club night", "ABSENT"), ("Period 1", "LEFT_EARLY")], str(body))
    check("and nobody else in the answer", b"zz_on_time" not in login("zz_late").get(mine + days).data)
    body = login("zz_visitor").get(mine + days).get_json()
    check("rooms you only tapped in are there too, without absences",
          [(r["room"], r["totals"]["ABSENT"], len(r["periods"])) for r in body["rooms"]] == [("A101", 0, 1), ("B202", 0, 1)], str(body))
    check("being in no room is an empty list", login("zz_nobody").get(mine).get_json()["rooms"] == [])
    check("a bad date is a 400 there too", login("zz_nobody").get(mine + "?from=x").status_code == 400)

    from api.csv_response import csv_cell, csv_text
    starts = ["=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20", "  =", "\u00a0@", " \uff1d"]
    check("every way to start a formula is neutralized", all(csv_cell(s + "1") == "'" + s + "1" for s in starts),
          str([s for s in starts if csv_cell(s + "1") != "'" + s + "1"]))
    check("numbers and ordinary text are not", [csv_cell(v) for v in (-1.5, 0, None, "a-b=c", " Ana")] == ["-1.5", "0", "", "a-b=c", " Ana"])
    check("every cell is quoted, so ; can't split one", csv_text([["x;=1+1", -2, 'say "hi"', None]]) == '"x;=1+1","-2","say ""hi""",""\r\n',
          csv_text([["x;=1+1", -2, 'say "hi"', None]]))

    real_after = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    check("the real dev database was not touched", real_before == real_after)
    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
