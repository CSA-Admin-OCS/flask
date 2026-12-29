#!/usr/bin/env python3
"""Verify a microblog post keeps its replies, reactions, other data and dates through export and import, by the API
and by db_migrate-prod2sqlite.py's loader.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_import_microblog_data.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "import-microblog-data")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="import-microblog-data-")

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

    from datetime import datetime
    from model.microblog import MicroBlog

    def script(name):
        """One of the scripts/ tools, whose file name is not a module name."""
        import importlib.util
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(REPO, "scripts", name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    WHEN = datetime(2025, 9, 1, 8, 30)
    DATA = {"mood": "ok"}
    with app.app_context():
        post = MicroBlog(User.query.filter_by(_uid="zz_one").first().id, "hello", data=dict(DATA)).create()
        post.add_reply(post._user_id, "a reply")
        post.add_reaction(post._user_id, "like")
        post._timestamp = post._updated_at = WHEN
        db.session.commit()
        before = post._data
    admin = client("zz_admin")
    exported = admin.get("/api/export/microblogs").get_json()["microblogs"]

    def restored(how, load):
        with app.app_context():
            MicroBlog.query.delete()
            db.session.commit()
        load()
        with app.app_context():
            posts = MicroBlog.query.all()
            check(f"{how}: replies, reactions and data are kept", len(posts) == 1 and posts[0]._data == before, [p._data for p in posts])
            check(f"{how}: the dates are kept", len(posts) == 1 and (posts[0]._timestamp, posts[0]._updated_at) == (WHEN, WHEN), [p._timestamp for p in posts])

    restored("API", lambda: admin.post("/api/export/import/microblogs", json={"microblogs": exported}))
    restored("API, data under one key", lambda: admin.post("/api/export/import/microblogs", json={"microblogs": [
        {"userUid": "zz_one", "content": "hello", "data": before, "timestamp": WHEN.isoformat(), "updatedAt": WHEN.isoformat()}]}))

    def migrate():
        with app.app_context():
            script("db_migrate-prod2sqlite").load_microblogs(exported)

    restored("migrate script", migrate)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
