#!/usr/bin/env python3
"""Verify the calendar feed of events (GET /api/event/calendar.ics: api/event_calendar.py, model/event_ics.py).

Runs against a throwaway SQLite DB, and checksums the real dev DB before and after to prove it was never touched.

Usage:  python scripts/verify/verify_event_calendar.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import hashlib, os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-event-calendar-signing-key")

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
    tmp = tempfile.mkdtemp(prefix="event-calendar-")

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
        for uid, role in (("zz_teacher", "Teacher"), ("zz_student", "User")):
            User(name=uid, uid=uid, password=PASSWORD, role=role).create({"email": f"{uid}@example.com"}).activate()

    def login(uid):
        client = app.test_client()
        r = client.post("/login", data={"username": uid, "password": PASSWORD})
        assert r.status_code in (200, 302), (uid, r.status_code)
        return client

    teacher, anyone = login("zz_teacher"), app.test_client()
    url = "/api/event/calendar.ics"

    def make(path, publish=True, **keys):
        r = teacher.post("/api/event", json={"page_path": path, "timezone": "America/Los_Angeles", **keys})
        assert r.status_code == 201, r.data
        event_id = r.get_json()["event"]["id"]
        if publish:
            assert teacher.put("/api/event/status", json={"id": event_id, "status": "published"}).status_code == 200
        return event_id

    def unfolded(response):
        return response.get_data(as_text=True).replace("\r\n ", "").split("\r\n")

    def block(lines, event_id):
        start = lines.index(f"UID:event-{event_id}@flask.opencodingsociety.com")
        return lines[start:lines.index("END:VEVENT", start)]

    r = anyone.get(url)
    check("with no events it is an empty calendar", r.status_code == 200 and "BEGIN:VEVENT" not in unfolded(r)
          and unfolded(r)[0] == "BEGIN:VCALENDAR", str(r.status_code))

    long_title = "📅 Community fair " * 6
    timed = make("/events/workshop/", title="Demo, night; part 1", date="2027-07-01", start_time="10:00", end_time="13:00",
                 description="Line one\r\nEND:VEVENT", location={"name": "Library", "address": "Poway, CA"})
    open_ended = make("/events/open/", title="Drop in", date="2027-07-02", start_time="09:00")
    all_day = make("/events/fair/", title=long_title, date="2027-12-31")
    draft = make("/events/secret/", publish=False, title="Secret plan", date="2027-07-03")

    r = anyone.get(url)
    lines = unfolded(r)
    check("anyone gets the feed as text/calendar", r.status_code == 200 and r.mimetype == "text/calendar", r.mimetype)
    check("it holds each public event once", lines.count("BEGIN:VEVENT") == lines.count("END:VEVENT") == 3, str(lines))
    check("a draft is not in it", "Secret plan" not in r.get_data(as_text=True))
    one = block(lines, timed)
    check("local times become UTC", "DTSTART:20270701T170000Z" in one and "DTEND:20270701T200000Z" in one, str(one))
    check("commas and semicolons are escaped", r"SUMMARY:Demo\, night\; part 1" in one, str(one))
    check("the place is name, address", r"LOCATION:Library\, Poway\, CA" in one, str(one))
    check("a line break in the text can't end the event", r"DESCRIPTION:Line one\nEND:VEVENT" in one, str(one))
    check("it links to the event page", "URL:https://pages.opencodingsociety.com/events/workshop/" in one, str(one))
    one = block(lines, open_ended)
    check("no end_time means only a start", "DTSTART:20270702T160000Z" in one and not any(x.startswith("DTEND") for x in one), str(one))
    one = block(lines, all_day)
    check("all day is a date, ending the next day", "DTSTART;VALUE=DATE:20271231" in one and "DTEND;VALUE=DATE:20280101" in one, str(one))
    check("no line is over 75 bytes", max(len(x) for x in r.data.split(b"\r\n")) <= 75)
    check("folding keeps every character", "SUMMARY:" + long_title.strip() in [x.strip() for x in one], str(one))

    r = anyone.get(f"{url}?id={timed}")
    check("?id= is that event alone", unfolded(r).count("BEGIN:VEVENT") == 1 and len(block(unfolded(r), timed)) > 5)
    check("a draft by id is a 404 to a student and to anyone",
          {c.get(f"{url}?id={draft}").status_code for c in (anyone, login("zz_student"))} == {404})
    check("and its manager gets it", "SUMMARY:Secret plan" in unfolded(teacher.get(f"{url}?id={draft}")))
    check("a bad id is a 400", anyone.get(url + "?id=x").status_code == 400)

    changed = teacher.put("/api/event", json={"id": timed, "title": "New title", "notice": "Moved to room 5"})
    after = block(unfolded(anyone.get(url)), timed)
    check("a changed event keeps its UID and leads with the notice", changed.status_code == 200 and "SUMMARY:New title" in after
          and any(x.startswith("DESCRIPTION:Moved to room 5") for x in after), str(after))

    real_after = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    check("the real dev database was not touched", real_before == real_after)
    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
