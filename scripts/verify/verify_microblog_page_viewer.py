#!/usr/bin/env python3
"""Verify GET /api/microblog/page/<key> knows who is signed in: they can read a topic closed to anonymous
viewers and get their own canPost and userPostCount, while anonymous and inactive callers are still refused.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_microblog_page_viewer.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "microblog-page-viewer")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="microblog-page-viewer-")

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

    from model.microblog import MicroBlog, Topic

    with app.app_context():
        topic = Topic("/closed", "Closed", allow_anonymous=False, max_posts_per_user=2).create()
        Topic("/open", "Open", allow_anonymous=True).create()
        MicroBlog(User.query.filter_by(_uid="zz_one").first().id, "hello", topic.id).create()
    one, two = client("zz_one"), client("zz_two")
    url = "/api/microblog/page/closed"
    r = one.get(url)
    data = r.get_json()
    check("a signed-in user reads a closed topic", r.status_code == 200 and data.get("count") == 1, f"{r.status_code} {r.data[:80]}")
    check("with their own count and canPost", data.get("userPostCount") == 1 and data.get("canPost") is True, data)
    with app.app_context():
        MicroBlog(User.query.filter_by(_uid="zz_one").first().id, "again", topic_id=1).create()
    check("canPost is false at the topic's limit", one.get(url).get_json().get("canPost") is False)
    session = app.test_client()
    session.post("/login", data={"username": "zz_two", "password": PASSWORD})
    check("a page session counts as signed in too", session.get(url).status_code == 200)
    check("an anonymous caller is refused", app.test_client().get(url).status_code == 401)
    check("an anonymous caller reads an open topic", app.test_client().get("/api/microblog/page/open").status_code == 200)
    with app.app_context():
        User.query.filter_by(_uid="zz_two").first().deactivate()
    check("an inactive account is refused", two.get(url).status_code == 401)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
