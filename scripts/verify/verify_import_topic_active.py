#!/usr/bin/env python3
"""Verify a topic an Admin switched off is still off after export and import, by the API and by
db_migrate-prod2sqlite.py's loader.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_import_topic_active.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "import-topic-active")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="import-topic-active-")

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

    def script(name):
        """One of the scripts/ tools, whose file name is not a module name."""
        import importlib.util
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(REPO, "scripts", name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    with app.app_context():
        Topic("/off", "Off").create()._is_active = False
        db.session.commit()
        Topic("/on", "On").create()
    admin = client("zz_admin")
    exported = admin.get("/api/export/topics").get_json()["topics"]

    def restored(how, load):
        with app.app_context():
            Topic.query.delete()
            db.session.commit()
        load()
        with app.app_context():
            got = {t._page_path: t._is_active for t in Topic.query.all()}
            check(f"{how}: on stays on and off stays off", got == {"/off": False, "/on": True}, got)

    restored("API", lambda: admin.post("/api/export/import/topics", json={"topics": exported}))

    def migrate():
        with app.app_context():
            script("db_migrate-prod2sqlite").load_topics(exported)

    restored("migrate script", migrate)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
