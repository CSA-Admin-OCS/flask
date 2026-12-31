#!/usr/bin/env python3
"""Verify changing a uid to one another account has is refused with 409, from the API and from /update_user, and
nothing sent with it is saved. A free uid still works.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_taken_uid_409.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "taken-uid-409")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="taken-uid-409-")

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

    from model.github import GitHubUser
    GitHubUser.get = lambda self, uid: ({}, 200)  # every uid is a GitHub account here; no network

    def name(uid):
        with app.app_context():
            user = User.query.filter_by(_uid=uid).first()
            return user.name if user else None

    r = client("zz_one").put("/api/user", json={"uid": "zz_two", "name": "Changed"})
    check("API: a taken uid is 409 with a message", r.status_code == 409 and "message" in (r.get_json() or {}), f"{r.status_code} {r.data[:80]}")
    check("and the name sent with it was not saved", name("zz_one") == "Name zz_one", name("zz_one"))
    r = client("zz_one").put("/api/user", json={"uid": "zz_two", "password": PASSWORD + "x"})
    check("a password sent with a taken uid is not changed", client("zz_one") is not None and r.status_code == 409, r.status_code)
    admin = app.test_client()
    admin.post("/login", data={"username": "zz_admin", "password": PASSWORD})
    r = admin.put("/update_user/zz_one", json={"uid": "zz_two"})
    check("/update_user: a taken uid is 409", r.status_code == 409, r.status_code)
    r = client("zz_one").put("/api/user", json={"uid": "zz_free"})
    check("a free uid is accepted", r.status_code == 200 and name("zz_free") == "Name zz_one", r.status_code)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
