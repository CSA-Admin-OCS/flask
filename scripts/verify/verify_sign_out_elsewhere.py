#!/usr/bin/env python3
"""Verify POST /api/user/sessions/revoke, Sign out everywhere else on the profile's Security card.

Runs the real app against a throwaway SQLite database, and checksums the real dev DB before and after to
prove it was never touched. Two test clients stand for two browsers signed in to one account.

Usage:  python scripts/verify/verify_sign_out_elsewhere.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import hashlib, os, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-sign-out-elsewhere")

REAL_DB = os.path.join(REPO, "instance", "volumes", "user_management.db")
PASSWORD = "Aa1!TestPass9"
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    real_before = sha256(REAL_DB) if os.path.exists(REAL_DB) else None

    from sqlalchemy import create_engine
    from main import app, db
    from model.user import User
    engine = create_engine(f"sqlite:///{os.path.join(tempfile.mkdtemp(prefix='signout-'), 'new.db')}")
    with app.app_context():
        db.engines[None] = engine
    app.config["TESTING"] = True
    cookie = app.config["JWT_TOKEN_NAME"]

    with app.app_context():
        db.create_all()
        for uid in ("toby", "hop"):
            u = User(name=uid.title() + " Person", uid=uid, password=PASSWORD, role="User")
            u.create()
            u.activate()

    def browser(uid):
        c = app.test_client()
        r = c.post("/api/authenticate", json={"uid": uid, "password": PASSWORD})
        check(f"{uid} signs in", r.status_code == 200, str(r.status_code))
        return c

    def signed_in(c):
        return c.get("/api/id").status_code == 200

    school, home, other = browser("toby"), browser("toby"), browser("hop")
    check("both of toby's browsers are signed in", signed_in(school) and signed_in(home))

    r = home.post("/api/user/sessions/revoke")
    check("sign out everywhere else answers 200", r.status_code == 200, f"{r.status_code} {r.get_data(as_text=True)[:200]}")
    check("it says what it did", (r.get_json() or {}).get("message") == "Signed out everywhere else.", str(r.get_json()))
    fresh = [h for h in r.headers.getlist("Set-Cookie") if h.startswith(cookie + "=")]
    check("it sets a fresh login cookie on this browser", len(fresh) == 1 and "Max-Age=0" not in fresh[0], str(fresh))
    check("this browser stays signed in", signed_in(home))
    check("the other browser is signed out", not signed_in(school))
    check("another account is not touched", signed_in(other))

    again = home.post("/api/user/sessions/revoke")
    check("it can be used again, and this browser still stays in", again.status_code == 200 and signed_in(home), str(again.status_code))

    anonymous = app.test_client().post("/api/user/sessions/revoke")
    check("no login is refused", anonymous.status_code == 401, str(anonymous.status_code))

    # a password sign-in on the signed-out browser works again
    r = school.post("/api/authenticate", json={"uid": "toby", "password": PASSWORD})
    check("the signed-out browser can sign in again", r.status_code == 200 and signed_in(school), str(r.status_code))

    # logout still deletes the cookie the shared helper writes
    r = home.delete("/api/authenticate")
    gone = [h for h in r.headers.getlist("Set-Cookie") if h.startswith(cookie + "=")]
    check("logout still expires the login cookie", r.status_code == 200 and len(gone) == 1 and "Max-Age=0" in gone[0], str(gone))

    real_after = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    check("the real dev database was not touched", real_before == real_after)

    print()
    if _failures:
        print(f"{len(_failures)} check(s) failed")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
