#!/usr/bin/env python3
"""Verify feedback can be restored and keeps its date: what db_restore-sqlite2prod.py reads can be sent as JSON, and
the API and db_migrate-prod2sqlite.py's loader both read the date back.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_restore_feedback_dates.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "restore-feedback-dates")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="restore-feedback-dates-")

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

    import json
    from datetime import datetime
    from model.feedback import Feedback

    def script(name):
        """One of the scripts/ tools, whose file name is not a module name."""
        import importlib.util
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(REPO, "scripts", name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    WHEN = datetime(2025, 9, 2, 8, 30)
    with app.app_context():
        feedback = Feedback("Title", "Body", "Bug", "someone")
        feedback.created_at = WHEN
        feedback.create()
    admin = client("zz_admin")
    exported = admin.get("/api/export/feedback").get_json()["feedback"]
    local, error = script("db_restore-sqlite2prod").read_local_data_from_db()
    try:
        local = json.loads(json.dumps(local["feedback"]))
        check("the restore script's feedback can be sent as JSON", True)
    except TypeError as e:
        check("the restore script's feedback can be sent as JSON", False, e)
        local = []

    def restored(how, load):
        with app.app_context():
            Feedback.query.delete()
            db.session.commit()
        load()
        with app.app_context():
            got = [(f.title, f.created_at) for f in Feedback.query.all()]
            check(f"{how}: the date is kept", got == [("Title", WHEN)], got)

    restored("API, from the restore script", lambda: admin.post("/api/export/import/feedback", json={"feedback": local}))
    restored("API, from an export", lambda: admin.post("/api/export/import/feedback", json={"feedback": exported}))

    def migrate():
        with app.app_context():
            script("db_migrate-prod2sqlite").load_feedback(exported)

    restored("migrate script", migrate)
    with app.app_context():
        Feedback.query.delete()
        db.session.commit()
    admin.post("/api/export/import/feedback", json={"feedback": [{"title": "No date", "body": "b"}]})
    with app.app_context():
        check("feedback with no date gets one", Feedback.query.one().created_at is not None)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
