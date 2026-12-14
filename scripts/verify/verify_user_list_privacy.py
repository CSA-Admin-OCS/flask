#!/usr/bin/env python3
"""Verify what GET /api/user shows one account about another: an account sees its own private fields (email, sid,
grades, AP exam, game profile), a Teacher or an Admin sees everyone's, and nobody else sees another account's. Both
the full list and the paginated one.

Runs against a throwaway SQLite DB, and checksums the real dev DB before and after to prove it was never touched.

Usage:  python scripts/verify/verify_user_list_privacy.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import hashlib, os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-user-list-privacy")

REAL_DB = os.path.join(REPO, "instance", "volumes", "user_management.db")
PASSWORD = "Aa1!" + secrets.token_urlsafe(16)  # new every run; the accounts live only in a throwaway database
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def main():
    real_before = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    tmp = tempfile.mkdtemp(prefix="user-list-")

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(tmp, 'new.db')}")
    import main  # noqa: F401  registers every model and blueprint
    from model.user import User

    app.config["TESTING"] = True
    app.config["PROPAGATE_EXCEPTIONS"] = False  # an error in a route answers 500, as it does in production
    private = ("email", "sid", "grade_data", "ap_exam", "game_profile")
    with app.app_context():
        db.create_all()
        for uid, role in (("zz_admin", "Admin"), ("zz_teacher", "Teacher"), ("zz_student", "User"), ("zz_other", "User")):
            user = User(name=f"Name {uid}", uid=uid, password=PASSWORD, role=role).create(
                {"email": f"{uid}@example.com", "sid": "1234567", "grade_data": {"grade": 88}, "ap_exam": {"score": 4},
                 "game_profile": {"version": "1.0"}})
            user.activate()

    def login(c, uid):
        r = c.post("/login", data={"username": uid, "password": PASSWORD})
        assert r.status_code in (200, 302), (uid, r.status_code)

    def rows(response, paginated):
        body = response.get_json()
        return {row["uid"]: row for row in (body["users"] if paginated else body)}

    for path, paginated in (("/api/user", False), ("/api/user?page=1", True)):
        with app.test_client() as c:
            check(f"{path}: a caller with no account is refused with 401", c.get(path).status_code == 401)
        with app.test_client() as c:
            login(c, "zz_student")
            r = c.get(path)
            seen = rows(r, paginated)
            shown = [f for uid, row in seen.items() if uid != "zz_student" for f in private if f in row]
            check(f"{path}: a student sees no private field of another account", r.status_code == 200 and not shown, str(shown))
            check(f"{path}: and no other account's email anywhere in the answer", b"zz_other@example.com" not in r.data)
            check(f"{path}: a student still sees who everyone is", len(seen) == 4 and all(row["name"] and row["role"] for row in seen.values()))
            check(f"{path}: a student sees their own", all(f in seen["zz_student"] for f in private))
        for uid in ("zz_teacher", "zz_admin"):
            with app.test_client() as c:
                login(c, uid)
                r = c.get(path)
                check(f"{path}: {uid} sees every field", all(f in row for row in rows(r, paginated).values() for f in private))
                check(f"{path}: {uid} is never sent a password", all("password" not in row for row in rows(r, paginated).values()))

    real_after = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    check("the real dev database was not touched", real_before == real_after)
    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
