#!/usr/bin/env python3
"""Verify who may delete a score with DELETE /api/events/ELEMENTARY_LEADERBOARD/<id>: the account that posted it, a
Teacher or an Admin. Anyone else is refused with 403 and the score stays.

Runs against a throwaway SQLite DB, and checksums the real dev DB before and after to prove it was never touched.

Usage:  python scripts/verify/verify_leaderboard_owner.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import hashlib, os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-leaderboard-owner")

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
    tmp = tempfile.mkdtemp(prefix="leaderboard-")

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(tmp, 'new.db')}")
    import main  # noqa: F401  registers every model and blueprint
    from model.user import User

    app.config["TESTING"] = True
    app.config["PROPAGATE_EXCEPTIONS"] = False  # an error in a route answers 500, as it does in production
    from model.leaderboard import ElementaryLeaderboardEvent
    url = "/api/events/ELEMENTARY_LEADERBOARD"
    with app.app_context():
        db.create_all()
        for uid, role in (("zz_admin", "Admin"), ("zz_teacher", "Teacher"), ("zz_student", "User"), ("zz_other", "User")):
            db.session.add(User(name=f"Name {uid}", uid=uid, password=PASSWORD, role=role))
        for u in User.query.all():
            u.activate()
        db.session.commit()

    def login(c, uid):
        r = c.post("/login", data={"username": uid, "password": PASSWORD})
        assert r.status_code in (200, 302), (uid, r.status_code)

    def exists(event_id):
        with app.app_context():
            return ElementaryLeaderboardEvent.get_by_id(event_id) is not None

    def post_score():
        with app.test_client() as c:
            login(c, "zz_student")
            r = c.post(url, json={"payload": {"user": "zz_student", "score": 10, "gameName": "verify"}})
            return r.get_json()["id"]

    score = post_score()
    with app.test_client() as c:
        r = c.delete(f"{url}/{score}")
        check("a caller with no account is refused with 401, and the score stays", r.status_code == 401 and exists(score), str(r.status_code))
    with app.test_client() as c:
        login(c, "zz_other")
        r = c.delete(f"{url}/{score}")
        check("another student is refused with 403, and the score stays", r.status_code == 403 and exists(score), str(r.status_code))
        check("a score that does not exist is 404", c.delete(f"{url}/999999").status_code == 404)
    for uid in ("zz_student", "zz_teacher", "zz_admin"):
        score = post_score()
        with app.test_client() as c:
            login(c, uid)
            r = c.delete(f"{url}/{score}")
            check(f"{uid} deletes the student's score", r.status_code == 200 and not exists(score), str(r.status_code))
    with app.app_context():
        unowned = ElementaryLeaderboardEvent(payload={"user": "old", "score": 1}).create().id
    with app.test_client() as c:
        login(c, "zz_student")
        check("a score with no owner is not a student's to delete", c.delete(f"{url}/{unowned}").status_code == 403 and exists(unowned))

    real_after = sha256(REAL_DB) if os.path.exists(REAL_DB) else None
    check("the real dev database was not touched", real_before == real_after)
    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
