#!/usr/bin/env python3
"""Verify PUT /api/microblog/topics saves the fields by the names the API itself uses (isActive, pageTitle and so
on), so an Admin can rename a topic or switch it off.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_topic_update_fields.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "topic-update-fields")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="topic-update-fields-")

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

    from model.microblog import Topic

    admin = client("zz_admin")
    topic_id = admin.post("/api/microblog/topics", json={"pagePath": "/t", "pageTitle": "Old", "allowAnonymous": True,
                                                        "settings": {"kept": 1}}).get_json()["id"]
    new = {"pageTitle": "New", "pageDescription": "About", "displayName": "Shown", "allowAnonymous": False, "maxPostsPerUser": 3}
    r = admin.put("/api/microblog/topics", json={"id": topic_id, **new})
    got = admin.get("/api/microblog/topics?pagePath=/t").get_json()
    check("each field is saved", r.status_code == 200 and {k: got[k] for k in new} == new, got)
    check("and none of them is put in settings", got["settings"] == {"kept": 1}, got["settings"])
    admin.put("/api/microblog/topics", json={"id": topic_id, "theme": "dark"})
    with app.app_context():
        check("a name that is not a field is saved in settings", Topic.query.get(topic_id)._settings == {"kept": 1, "theme": "dark"})
    admin.put("/api/microblog/topics", json={"id": topic_id, "color": "#000000"})
    check("a field with one name still works", admin.get("/api/microblog/topics?pagePath=/t").get_json()["color"] == "#000000")
    admin.put("/api/microblog/topics", json={"id": topic_id, "isActive": False})
    check("a topic switched off is 403", app.test_client().get("/api/microblog/page/t").status_code == 403)
    check("only an Admin may do this", client("zz_one").put("/api/microblog/topics", json={"id": topic_id, "isActive": True}).status_code == 403)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
