#!/usr/bin/env python3
"""Verify the staff-issued password reset codes: who may issue one for whom, and that a code works once, expires,
and is dropped after too many wrong guesses.

Runs the real app against a throwaway SQLite database and code file, and checksums the real dev DB before and after
to prove it was never touched. Every account is made up (fake-test-...).

Usage:  python scripts/verify/verify_reset_code.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import base64, hashlib, hmac, json, os, secrets, sys, tempfile
from unittest.mock import patch

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-reset-code")

REAL_DB = os.path.join(REPO, "instance", "volumes", "user_management.db")
OLD = "Aa1!" + secrets.token_urlsafe(16)
NEW = "Bb2@" + secrets.token_urlsafe(16)
SECRET = secrets.token_urlsafe(32)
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

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    scratch = tempfile.mkdtemp(prefix="resetcode-")
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(scratch, 'new.db')}")
    import main  # noqa: F401  registers every model and blueprint
    from model import reset_code
    from model.user import User
    from api import rate_limit
    app.config.update(TESTING=True, RESET_TOKEN_SECRET=SECRET, RESET_CODE_FILE=os.path.join(scratch, "codes.json"))

    accounts = {"fake-test-student": "User", "fake-test-mentor": "Mentor", "fake-test-guest": "Guest",
                "fake-test-teacher": "Teacher", "fake-test-teacher2": "Teacher",
                "fake-test-admin": "Admin", "fake-test-admin2": "Admin"}
    # Requests are made outside any app context of ours: inside one, they would share g and so share a caller
    with app.app_context():
        db.create_all()
        for uid, role in accounts.items():
            db.session.add(User(name=uid, uid=uid, password=OLD, role=role))
        db.session.commit()
        for uid in accounts:
            User.query.filter_by(_uid=uid).first().activate()

    def password_is(uid, password):
        with app.app_context():
            return User.query.filter_by(_uid=uid).first().is_password(password)

    def signed_in(uid):
        client = app.test_client()
        assert client.post("/api/authenticate", json={"uid": uid, "password": OLD}).status_code == 200, uid
        return client

    def issue(client, uid):
        r = client.post("/api/reset-code", json={"uid": uid})
        if os.environ.get("DEBUG_VERIFY"):
            print("ISSUE", uid, r.status_code, r.get_json())
        return r

    visitor = app.test_client()

    def redeem(uid, code, password=NEW):
        rate_limit._recent.clear()  # the limit is checked on its own below
        return visitor.post("/api/reset-code/redeem", json={"uid": uid, "code": code, "newPassword": password})

    teacher, admin = signed_in("fake-test-teacher"), signed_in("fake-test-admin")
    student, mentor = signed_in("fake-test-student"), signed_in("fake-test-mentor")

    check("a visitor can not issue a code", issue(visitor, "fake-test-mentor").status_code == 401)
    for name, client in (("student", student), ("mentor", mentor)):
        check(f"a {name} can not issue a code", issue(client, "fake-test-guest").status_code == 403)
    for uid in ("fake-test-teacher2", "fake-test-admin"):
        check(f"a teacher can not issue a code for {uid}", issue(teacher, uid).status_code == 403)
    check("nobody issues a code for themselves", issue(admin, "fake-test-admin").status_code == 403)
    check("an unknown user id is a 404", issue(admin, "fake-test-nobody").status_code == 404)

    for issuer, uid, by_admin in ((teacher, "fake-test-mentor", False), (teacher, "fake-test-guest", False),
                                  (teacher, "fake-test-student", False), (admin, "fake-test-teacher2", True),
                                  (admin, "fake-test-admin2", True)):
        r = issue(issuer, uid)
        code = (r.get_json() or {}).get("code", "")
        check(f"a code is issued for {uid}", r.status_code == 200 and len(code) == 14, str(r.status_code))
        r = redeem(uid, code.lower().replace("-", " "))
        check(f"{uid} sets a new password with it", r.status_code == 200 and password_is(uid, NEW), str(r.status_code))
        body, signature = r.get_json()["statement"].split(".")
        expected = hmac.new(SECRET.encode(), ("staff-reset-v1:" + body).encode(), hashlib.sha256).digest()
        payload = json.loads(base64.urlsafe_b64decode(body + "=="))
        check(f"the statement for {uid} is signed and says who issued it",
              base64.urlsafe_b64decode(signature + "==") == expected
              and payload["uid"] == uid and payload["by_admin"] is by_admin)
        check(f"the code for {uid} works only once", redeem(uid, code, OLD).status_code == 403)

    code = issue(admin, "fake-test-teacher").get_json()["code"]
    check("a weak password is refused", redeem("fake-test-teacher", code, "password123").status_code == 400)
    check("another account's code is refused", redeem("fake-test-admin", code).status_code == 403)
    for _ in range(reset_code.MOST_TRIES):
        redeem("fake-test-teacher", "AAAA-AAAA-AAAA")
    check("too many wrong guesses drop the code", redeem("fake-test-teacher", code).status_code == 403)
    check("the password is unchanged", password_is("fake-test-teacher", OLD))

    code = issue(admin, "fake-test-teacher").get_json()["code"]
    with patch("model.reset_code.time.time", return_value=__import__("time").time() + reset_code.CODE_SECONDS + 1):
        check("an expired code is refused", redeem("fake-test-teacher", code).status_code == 403)

    with open(app.config["RESET_CODE_FILE"]) as fh:
        stored = fh.read()
    code = issue(admin, "fake-test-teacher").get_json()["code"]
    with open(app.config["RESET_CODE_FILE"]) as fh:
        stored += fh.read()
    check("the code itself is never stored", code not in stored and code.replace("-", "") not in stored)

    out = app.test_cli_runner().invoke(args=["custom", "reset_code", "fake-test-admin"])
    check("the server command issues a code for an admin", out.exit_code == 0, out.output)
    check("and it works", redeem("fake-test-admin", out.output.split()[-1]).status_code == 200)

    rate_limit._recent.clear()
    codes = [visitor.post("/api/reset-code/redeem", json={"uid": "fake-test-nobody", "code": "x",
                                                          "newPassword": NEW}).status_code for _ in range(11)]
    check("guessing is rate limited", codes[-1] == 429 and codes[0] == 403, str(codes))

    real_after = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    check("the real dev database was not touched", real_before == real_after)

    print(f"\n{'ALL PASSED' if not _failures else f'{len(_failures)} FAILED'}")
    sys.exit(1 if _failures else 0)


if __name__ == "__main__":
    main()
