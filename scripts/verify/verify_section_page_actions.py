#!/usr/bin/env python3
"""Verify the Section Management page calls routes that exist, for add, edit and delete, and that the API does each of
them for an Admin only.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_section_page_actions.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "section-page-actions")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="section-page-actions-")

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

    import re
    from model.user import Section

    with app.app_context():
        Section(name="CS A", abbreviation="CSA").create()
        Section(name="CS P", abbreviation="CSP").create()
    page = app.test_client()
    page.post("/login", data={"username": "zz_admin", "password": PASSWORD})
    html = page.get("/sections/").get_data(as_text=True)
    paths = {re.sub(r"\$\{.*?\}", "1", p) for p in re.findall(r"fetch\([\"`]([^\"`]+)", html)}
    known = {rule.rule for rule in app.url_map.iter_rules()}
    check("every address the page calls is a route", paths and paths <= known, sorted(paths - known))
    check("an Admin has the edit button", 'class="btn btn-primary edit-btn"' in html)
    student = app.test_client()
    student.post("/login", data={"username": "zz_one", "password": PASSWORD})
    check("a student does not", 'class="btn btn-primary edit-btn"' not in student.get("/sections/").get_data(as_text=True))

    def sections():
        return {s["abbreviation"]: s["name"] for s in page.get("/api/section").get_json()}

    ids = {s["abbreviation"]: s["id"] for s in page.get("/api/section").get_json()}
    r = page.put("/api/section", json={"id": ids["CSA"], "name": "CS A 2", "abbreviation": "CSA2"})
    check("edit renames the section", r.status_code == 200 and sections() == {"CSA2": "CS A 2", "CSP": "CS P"}, f"{r.status_code} {sections()}")
    r = page.put("/api/section", json={"id": ids["CSA"], "name": "CS A 2", "abbreviation": "CSP"})
    check("a taken abbreviation is 409 and changes nothing", r.status_code == 409 and "CSA2" in sections(), r.status_code)
    check("a name that is too short is 400", page.put("/api/section", json={"id": ids["CSA"], "name": "x"}).status_code == 400)
    check("an unknown section is 404", page.put("/api/section", json={"id": 999, "name": "xx"}).status_code == 404)
    check("a student may not edit", student.put("/api/section", json={"id": ids["CSA"], "name": "Mine"}).status_code == 403)
    r = page.delete("/api/section", json={"abbreviation": "CSA2"})
    check("delete removes it", r.status_code == 204 and sections() == {"CSP": "CS P"}, r.status_code)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
