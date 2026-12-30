#!/usr/bin/env python3
"""Verify a leaderboard asked for one game answers with that game's scores, however many newer scores other
games have, and that limit still limits.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_leaderboard_game_filter.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "leaderboard-game-filter")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="leaderboard-game-filter-")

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

    from model.leaderboard import ElementaryLeaderboardEvent, ScoreCounterEvent

    for model, url in ((ScoreCounterEvent, "/api/dynamic/leaderboard"),
                       (ElementaryLeaderboardEvent, "/api/events/ELEMENTARY_LEADERBOARD")):
        with app.app_context():
            for score in (1, 2, 3):
                model({"gameName": "old", "user": "x", "score": score}).create()
            db.session.add_all([model({"gameName": "new", "user": "x", "score": n}) for n in range(200)])
            db.session.commit()

        def scores(query):
            return [e["payload"]["score"] for e in app.test_client().get(url + query).get_json()]

        check(f"{url}: a game's older scores are returned", scores("?gameName=old") == [3, 2, 1], scores("?gameName=old"))
        check(f"{url}: limit counts that game's scores", scores("?gameName=old&limit=2") == [3, 2], scores("?gameName=old&limit=2"))
        check(f"{url}: a game with no scores is empty", scores("?gameName=none") == [])
        check(f"{url}: without a game, the newest 200", len(scores("")) == 200, len(scores("")))

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
