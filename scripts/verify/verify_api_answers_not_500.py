#!/usr/bin/env python3
"""Verify two answers a Flask-RESTful route gives with a status: an out-of-date game save is 409 with the stored
profile to reconcile with, and the topic auto-create route answers for a page that has no topic.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_api_answers_not_500.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "api-answers-not-500")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="api-answers-not-500-")

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(tmp, 'new.db')}")
    app.config["DATA_FOLDER"] = tmp
    app.config["UPLOAD_FOLDER"] = os.path.join(tmp, "uploads")
    import main  # noqa: F401  registers every model and blueprint
    from model.user import User

    app.config["TESTING"] = True
    app.config["PROPAGATE_EXCEPTIONS"] = False
    with app.app_context():
        db.create_all()
        for uid, role in (("zz_one", "User"), ("zz_two", "User"), ("zz_admin", "Admin")):
            User(name=f"Name {uid}", uid=uid, password=PASSWORD, role=role).create().activate()

    def client(uid):
        """A client signed in the way the site's pages sign in: with the JWT cookie."""
        c = app.test_client()
        r = c.post("/api/authenticate", json={"uid": uid, "password": PASSWORD})
        assert r.status_code == 200, (uid, r.status_code)
        return c

    c = client("zz_one")
    c.post("/api/profile/game", json={"_game_profile": {"eventId": 5, "localId": "here"}})
    r = c.put("/api/profile/game", json={"_game_profile": {"eventId": 3}})
    check("an out-of-date save is 409", r.status_code == 409, f"{r.status_code} {r.data[:80]}")
    check("with the stored profile", (r.get_json() or {}).get("stale") is True and r.get_json().get("game_profile", {}).get("eventId") == 5, r.data[:80])
    r = c.put("/api/profile/game", json={"_game_profile": {"eventId": 6}})
    check("a newer save is accepted", r.status_code == 200 and r.get_json()["eventId"] == 6, r.status_code)
    r = c.post("/api/microblog/topics/auto-create?pagePath=/nowhere")
    check("a page with no topic is 200 with no posts", r.status_code == 200 and r.get_json()["microblogs"] == [], f"{r.status_code} {r.data[:80]}")

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
