#!/usr/bin/env python3
"""Verify PUT /api/microblog saves the data it is sent, merged into what the post already has.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_microblog_edit_data.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "microblog-edit-data")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="microblog-edit-data-")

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

    from model.microblog import MicroBlog

    c = client("zz_one")
    post_id = c.post("/api/microblog", json={"content": "hi", "data": {"mood": "ok", "tags": ["a"]}}).get_json()["id"]
    r = c.put("/api/microblog", json={"id": post_id, "data": {"mood": "great", "rating": 5}})
    with app.app_context():
        saved = MicroBlog.query.get(post_id)._data
    check("the new data is in the database", r.status_code == 200 and saved == {"mood": "great", "tags": ["a"], "rating": 5}, f"{r.status_code} {saved}")
    c.put("/api/microblog", json={"id": post_id, "content": "edited"})
    with app.app_context():
        post = MicroBlog.query.get(post_id)
        check("editing the text keeps the data", post._content == "edited" and post._data == saved, post._data)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
