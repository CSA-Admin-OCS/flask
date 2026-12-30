#!/usr/bin/env python3
"""Verify that the reset token from the student check can only reset an account of a type that is checked that way.

POST /api/reset-password trusts a token Spring signs after its student check. The token names only a user id, so
Flask decides from its own record whether that account is one the check is for.

Runs the real app against a throwaway SQLite database and checksums the real dev DB
before and after to prove it was never touched. Every account is made up (fake-test-...).

Usage:  python scripts/verify/verify_reset_token_roles.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import base64, hashlib, hmac, os, secrets, sys, tempfile, time

# api/user.py compares expiry with datetime.utcnow().timestamp(), which is right only where the clock is UTC
os.environ["TZ"] = "UTC"
time.tzset()

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-reset-token-roles")

REAL_DB = os.path.join(REPO, "instance", "volumes", "user_management.db")
OLD = "Aa1!" + secrets.token_urlsafe(16)
NEW = "Bb2@" + secrets.token_urlsafe(16)
SECRET = secrets.token_urlsafe(32)  # this run only
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def reset_token(uid):
    """A token in the format of Spring's ResetCode, signed with this run's secret."""
    exp, nonce = int(time.time()) + 300, secrets.token_urlsafe(12)
    signature = b64(hmac.new(SECRET.encode(), f"{uid}.{exp}.{nonce}".encode(), hashlib.sha256).digest())
    return f"{b64(uid.encode())}.{exp}.{nonce}.{signature}"


def main():
    real_before = sha256(REAL_DB) if os.path.exists(REAL_DB) else None

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    engine = create_engine(f"sqlite:///{os.path.join(tempfile.mkdtemp(prefix='resetroles-'), 'new.db')}")
    with app.app_context():
        db.engines[None] = engine
    import main  # noqa: F401  registers every model and blueprint
    from model.user import User
    app.config["TESTING"] = True
    app.config["RESET_TOKEN_SECRET"] = SECRET

    accounts = {"fake-test-student": "User", "fake-test-mentor": "Mentor", "fake-test-guest": "Guest",
                "fake-test-teacher": "Teacher", "fake-test-admin": "Admin"}
    with app.app_context():
        db.create_all()
        for uid, role in accounts.items():
            db.session.add(User(name=uid, uid=uid, password=OLD, role=role))
        db.session.commit()

        def password_is(uid, password):
            db.session.expire_all()
            return User.query.filter_by(_uid=uid).first().is_password(password)

        with app.test_client() as c:
            for uid, role in accounts.items():
                r = c.post("/api/reset-password", json={"uid": uid, "resetToken": reset_token(uid), "newPassword": NEW})
                if role == "User":
                    check("a student account is reset", r.status_code == 200 and password_is(uid, NEW), str(r.status_code))
                else:
                    check(f"a {role} account is refused", r.status_code == 403, str(r.status_code))
                    check(f"a {role} account keeps its password", password_is(uid, OLD))

            r = c.post("/api/reset-password",
                       json={"uid": "fake-test-nobody", "resetToken": reset_token("fake-test-nobody"), "newPassword": NEW})
            check("an unknown user id is still a 404", r.status_code == 404, str(r.status_code))

    real_after = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    check("the real dev database was not touched", real_before == real_after)

    print(f"\n{'ALL PASSED' if not _failures else f'{len(_failures)} FAILED'}")
    sys.exit(1 if _failures else 0)


if __name__ == "__main__":
    main()
