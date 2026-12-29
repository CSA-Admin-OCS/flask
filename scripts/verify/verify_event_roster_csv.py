#!/usr/bin/env python3
"""Verify the roster download (GET /api/event/participants?format=csv: api/event.py, api/csv_response.py).

Runs against a throwaway SQLite DB, and checksums the real dev DB before and after to prove it was never touched.

Usage:  python scripts/verify/verify_event_roster_csv.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import csv, hashlib, io, os, secrets, sys, tempfile
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-event-roster-signing-key")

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
    tmp = tempfile.mkdtemp(prefix="event-roster-")

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(tmp, 'new.db')}")
    import main  # noqa: F401  registers every model and blueprint
    from model.user import User

    app.config["TESTING"] = True
    app.config["PROPAGATE_EXCEPTIONS"] = False  # an error in a route answers 500, as it does in production
    with app.app_context():
        db.create_all()
        for uid, name, role in (("zz_teacher", "Terry", "Teacher"), ("zz_ana", "Aña, B", "User"), ("zz_ben", "=1+1", "User")):
            User(name=name, uid=uid, password=PASSWORD, role=role).create({"email": f"{uid}@example.com"}).activate()

    def login(uid):
        client = app.test_client()
        r = client.post("/login", data={"username": uid, "password": PASSWORD})
        assert r.status_code in (200, 302), (uid, r.status_code)
        return client

    teacher, ana, ben = login("zz_teacher"), login("zz_ana"), login("zz_ben")
    r = teacher.post("/api/event", json={"page_path": "/events/verify-roster/", "title": "Workshop", "date": "2037-07-01",
                                         "start_time": "10:00", "timezone": "America/Los_Angeles",
                                         "registration": {"enabled": True, "capacity": 1},
                                         "features": {"registration": True, "attendance": True}})
    event_id = r.get_json()["event"]["id"]
    url = f"/api/event/participants?event_id={event_id}"
    header = ["Name", "User ID", "Role", "RSVP", "RSVP at (America/Los_Angeles)", "Checked in at (America/Los_Angeles)"]

    def rows(response):
        return list(csv.reader(io.StringIO(response.get_data(as_text=True).lstrip("\ufeff"))))

    r = teacher.get(url + "&format=csv")
    check("an event with nobody in it is just the header", r.status_code == 200 and rows(r) == [header], str(rows(r)))
    for status in ("published", "registration"):
        assert teacher.put("/api/event/status", json={"id": event_id, "status": status}).status_code == 200
    for person in (ana, ben):
        assert person.put("/api/event/rsvp", json={"event_id": event_id}).status_code == 200
    from model.event import Event, EventParticipant
    with app.app_context():  # fixed times: 02:30 UTC is the evening before in Los Angeles
        for row in EventParticipant.query.filter_by(_event_id=event_id):
            row._rsvp_at = datetime(2037, 6, 2, 2, 30 + (row.user.uid == "zz_ben"))
            if row.user.uid == "zz_ana":
                row._checked_in_at = datetime(2037, 7, 1, 17, 5)
        db.session.commit()
        attendee = Event.by_id(event_id).participants.first().role

    r = teacher.get(url + "&format=csv")
    check("it is a download that is not cached", r.mimetype == "text/csv" and r.headers["Cache-Control"] == "no-store"
          and f'filename="event-{event_id}-participants.csv"' in r.headers["Content-Disposition"], str(r.headers))
    found = rows(r)
    check("a row has the person, their RSVP and times on the event's clock",
          found[1] == ["Aña, B", "zz_ana", attendee, "going", "2037-06-01 19:30", "2037-07-01 10:05"], str(found))
    check("the waitlist is there, not checked in, and a name that starts like a formula is text",
          found[2] == ["'=1+1", "zz_ben", attendee, "waitlist", "2037-06-01 19:31", ""], str(found))
    check("without format=csv the answer is the JSON it was",
          [p["uid"] for p in teacher.get(url).get_json()["participants"]] == ["zz_ana", "zz_ben"])
    check("someone who doesn't manage the event is refused", ana.get(url + "&format=csv").status_code == 403)
    check("so is a caller with no account", app.test_client().get(url + "&format=csv").status_code == 401)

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
