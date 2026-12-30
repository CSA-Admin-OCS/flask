#!/usr/bin/env python3
"""Verify /api/gemini and /api/gemini/debug answer in development, where they ask for no login. No request leaves
this machine.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_gemini_development_user.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "gemini-development-user")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="gemini-development-user-")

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

    import api.gemini_api as gemini

    app.config["GEMINI_API_KEY"] = "verify"
    app.config["GEMINI_SERVER"] = "https://gemini.invalid/v1/generate"

    class Answer:
        status_code, headers, text = 200, {}, "{}"

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "an answer"}]}}]}

    real_post = gemini.requests.post
    gemini.requests.post = lambda *args, **kwargs: Answer()
    try:
        for who, c in (("no login", app.test_client()), ("a login", client("zz_one"))):
            r = c.post("/api/gemini", json={"text": "hi"})
            check(f"/api/gemini with {who}", r.status_code == 200 and r.get_json()["text"] == "an answer", f"{r.status_code} {r.data[:80]}")
            r = c.post("/api/gemini/debug", json={"text": "hi"})
            check(f"/api/gemini/debug with {who}", r.status_code == 200, f"{r.status_code} {r.data[:80]}")
    finally:
        gemini.requests.post = real_post

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
