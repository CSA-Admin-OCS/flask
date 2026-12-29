#!/usr/bin/env python3
"""Verify reading or voting for a joke id that does not exist is 404, and the jokes are left as they were.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_joke_unknown_id_404.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "joke-unknown-id-404")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="joke-unknown-id-404-")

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

    from hacks.jokes import initJokes
    with app.app_context():
        initJokes()
    c = client("zz_one")
    before = c.get("/api/jokes/").get_json()
    for method, path in (("get", "/api/jokes/999"), ("put", "/api/jokes/like/999"), ("put", "/api/jokes/jeer/999")):
        r = getattr(c, method)(path)
        check(f"{method.upper()} {path} is 404", r.status_code == 404, r.status_code)
    check("the jokes are unchanged", c.get("/api/jokes/").get_json() == before)
    r = c.put("/api/jokes/like/0")
    check("a vote for a real joke counts", r.status_code == 200 and r.get_json()["haha"] == before[0]["haha"] + 1, r.status_code)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
