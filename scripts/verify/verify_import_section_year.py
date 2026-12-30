#!/usr/bin/env python3
"""Verify a user's sections keep their enrollment year through export and import, by the API and by
db_migrate-prod2sqlite.py's loader, and that every export carries the year.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_import_section_year.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "import-section-year")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="import-section-year-")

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

    from model.user import Section, UserSection

    def script(name):
        """One of the scripts/ tools, whose file name is not a module name."""
        import importlib.util
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(REPO, "scripts", name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    with app.app_context():
        user = User.query.filter_by(_uid="zz_one").first()
        for name, abbreviation, year in (("CS A", "CSA", 2024), ("CS P", "CSP", 2025)):
            user.add_section(Section(name=name, abbreviation=abbreviation).create())
            user.update_section({"abbreviation": abbreviation, "year": year})
    admin = client("zz_admin")
    WANT = {"CSA": 2024, "CSP": 2025}

    def years(users):
        one = next(u for u in users if u["uid"] == "zz_one")
        return {s["abbreviation"]: s.get("year") for s in one["sections"]}

    exported = admin.get("/api/export/users").get_json()["users"]
    check("the paged export has the years", years(exported) == WANT, years(exported))
    check("the full export has the years", years(admin.get("/api/export/all").get_json()["users"]) == WANT)
    local, error = script("db_restore-sqlite2prod").read_local_data_from_db()
    check("the restore script's data has the years", local and years(local["users"]) == WANT, error or years(local["users"]))
    dump = [dict(u) for u in exported if u["uid"] == "zz_one"]
    dump[0]["sections"] = [{"abbreviation": a, "year": y} for a, y in WANT.items()]

    def restored(how, load):
        with app.app_context():
            db.session.delete(User.query.filter_by(_uid="zz_one").first())
            db.session.commit()
        load()
        with app.app_context():
            user = User.query.filter_by(_uid="zz_one").first()
            got = {row.section.abbreviation: row.year for row in UserSection.query.filter_by(user_id=user.id)}
            check(f"{how}: the years are kept", got == WANT, got)

    restored("API", lambda: admin.post("/api/export/import/users", json={"users": dump}))

    def migrate():
        with app.app_context():
            script("db_migrate-prod2sqlite").load_users(dump)

    restored("migrate script", migrate)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
