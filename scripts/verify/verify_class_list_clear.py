#!/usr/bin/env python3
"""Verify /api/user/class can empty the class list: removing the last class, action "clear", and PUT with an
empty list all save an empty list, and an update that does not name the classes leaves them alone.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_class_list_clear.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "class-list-clear")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="class-list-clear-")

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
    url = "/api/user/class"

    def saved():
        return c.get(url).get_json()["class"]

    def reset():
        c.put(url, json={"class": ["CSA"]})

    reset()
    check("PUT saves a list", saved() == ["CSA"], saved())
    r = c.post(url, json={"action": "remove", "class": ["CSA"]})
    check("removing the last class leaves none", r.status_code == 200 and saved() == [], f"{r.status_code} {saved()}")
    reset()
    r = c.post(url, json={"action": "clear"})
    check("clear leaves none", r.status_code == 200 and saved() == [], f"{r.status_code} {saved()}")
    reset()
    r = c.put(url, json={"class": []})
    check("PUT [] leaves none", r.status_code == 200 and saved() == [], f"{r.status_code} {saved()}")
    r = c.put(url, json={})
    check("PUT without a list is still 400", r.status_code == 400, r.status_code)
    reset()
    c.put("/api/user", json={"name": "New Name"})
    check("an update that does not name the classes keeps them", saved() == ["CSA"], saved())

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
