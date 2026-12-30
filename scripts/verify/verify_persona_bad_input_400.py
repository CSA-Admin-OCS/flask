#!/usr/bin/env python3
"""Verify creating or changing a persona with an alias another has, or a category that does not exist, is 400 with a
message the page can show, and saves nothing.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_persona_bad_input_400.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "persona-bad-input-400")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="persona-bad-input-400-")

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

    from model.persona import Persona

    admin = client("zz_admin")
    body = {"alias": "zz_a", "category": "student", "bio_map": {"title": "T", "description": "D"}}
    first = admin.post("/api/persona/create", json=body)
    check("a persona is created", first.status_code == 200, first.status_code)
    second_id = admin.post("/api/persona/create", json={**body, "alias": "zz_b"}).get_json()["id"]

    def refused(label, r):
        check(label, r.status_code == 400 and (r.get_json() or {}).get("message", "") != "Internal Server Error", f"{r.status_code} {r.data[:80]}")

    refused("create with a taken alias", admin.post("/api/persona/create", json=body))
    refused("create with an unknown category", admin.post("/api/persona/create", json={**body, "alias": "zz_c", "category": "nope"}))
    refused("update to a taken alias", admin.put(f"/api/persona/update/{second_id}", json={"alias": "zz_a"}))
    refused("update to an unknown category", admin.put(f"/api/persona/update/{second_id}", json={"alias": "zz_x", "category": "nope"}))
    with app.app_context():
        check("nothing refused was saved", sorted(p.alias for p in Persona.query.all()) == ["zz_a", "zz_b"])
    r = admin.put(f"/api/persona/update/{second_id}", json={"category": "social"})
    check("a good update is saved", r.status_code == 200 and r.get_json()["category"] == "social", r.status_code)

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
