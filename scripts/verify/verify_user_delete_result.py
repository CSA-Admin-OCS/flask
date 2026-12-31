#!/usr/bin/env python3
"""Verify deleting a user the database will not let go of (they have posts) says so with 409, from the API and from
the User Management page, and that a user with nothing attached is still deleted.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_user_delete_result.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "user-delete-result")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="user-delete-result-")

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

    from model.post import Post

    def user_id(uid):
        with app.app_context():
            user = User.query.filter_by(_uid=uid).first()
            return user.id if user else None

    with app.app_context():
        Post(user_id=user_id("zz_one"), content="mine").create()
    admin = client("zz_admin")
    page = app.test_client()
    page.post("/login", data={"username": "zz_admin", "password": PASSWORD})

    r = admin.delete("/api/user", json={"uid": "zz_one"})
    check("API: a user with a post is 409", r.status_code == 409, r.status_code)
    r = page.delete(f"/users/delete/{user_id('zz_one')}")
    check("page: a user with a post is 409 with an error to show", r.status_code == 409 and "error" in r.get_json(), f"{r.status_code} {r.data[:80]}")
    check("and the user is still there", user_id("zz_one") is not None)
    r = admin.delete("/api/user", json={"uid": "zz_two"})
    check("API: a user with nothing attached is deleted", r.status_code == 204 and user_id("zz_two") is None, r.status_code)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
