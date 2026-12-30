#!/usr/bin/env python3
"""Verify posting from two addresses that make the same topic key works: with and without a trailing slash is one
topic, and two different pages (/a/b and /a_b, or long paths that start alike) each get their own.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_topic_same_page_key.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "topic-same-page-key")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="topic-same-page-key-")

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

    def post(path):
        r = c.post("/api/microblog", json={"content": path[-40:], "topicPath": path})
        return r.status_code, (r.get_json() or {}).get("topicId")

    def count(path):
        return c.get("/api/microblog", query_string={"pagePath": path}).get_json()["count"]

    first, slash = post("/unit/one"), post("/unit/one/")
    check("a trailing slash is the same topic", slash == first and first[0] == 200, (first, slash))
    check("and both addresses read both posts", (count("/unit/one"), count("/unit/one/")) == (2, 2))
    other = post("/unit_one")
    check("a different page with the same key gets its own topic", other[0] == 200 and other[1] != first[1], other)
    check("and its posts stay apart", count("/unit_one") == 1 and count("/unit/one") == 2)
    check("a second post there finds it again", post("/unit_one") == other)
    long = "/" + "x" * 110
    a, b = post(long + "a"), post(long + "b")
    check("long paths that start alike get their own topics", a[0] == b[0] == 200 and a[1] != b[1], (a, b))

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
