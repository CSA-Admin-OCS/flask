#!/usr/bin/env python3
"""Verify a thread of posts survives export and import, by the API and by db_migrate-prod2sqlite.py's loader: replies
to replies are kept, attached to the right parent, with their dates, and db_restore-sqlite2prod.py never puts a
reply in another batch than its parent.

Runs against a throwaway SQLite DB; the real dev DB is not opened.

Usage:  python scripts/verify/verify_import_post_threads.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "import-post-threads")

PASSWORD = "Aa1!" + secrets.token_urlsafe(16)
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def main():
    tmp = tempfile.mkdtemp(prefix="import-post-threads-")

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

    from datetime import datetime, timedelta
    from model.post import Post

    def script(name):
        """One of the scripts/ tools, whose file name is not a module name."""
        import importlib.util
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(REPO, "scripts", name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    WHEN = datetime(2025, 9, 1, 8, 30)
    with app.app_context():
        user_id = User.query.filter_by(_uid="zz_one").first().id
        parent = None
        for n, text in enumerate(("top", "reply", "reply to reply")):
            post = Post(user_id, text, parent_id=parent)
            post._timestamp = post._updated_at = WHEN + timedelta(days=n)
            parent = post.create().id
    admin = client("zz_admin")
    exported = admin.get("/api/export/posts").get_json()["posts"]

    def threads():
        with app.app_context():
            return [(p._content, p.parent._content if p.parent else None, p._timestamp, p._updated_at) for p in Post.query.order_by(Post.id)]

    before = threads()

    def restored(how, load):
        with app.app_context():
            for post in Post.query.filter_by(_parent_id=None):
                post.delete()
        load()
        check(f"{how}: every reply is kept, under its parent", [t[:2] for t in threads()] == [t[:2] for t in before], [t[:2] for t in threads()])
        check(f"{how}: the dates are kept", [t[2:] for t in threads()] == [t[2:] for t in before], [t[2] for t in threads()])

    restored("API", lambda: admin.post("/api/export/import/posts", json={"posts": exported}))

    def migrate():
        with app.app_context():
            loader = script("db_migrate-prod2sqlite")
            loader.load_posts(exported, {user_id: "zz_one"})

    restored("migrate script", migrate)

    restore = script("db_restore-sqlite2prod")
    posts = [{"id": n, "parentId": None} for n in range(1, 61)]
    posts += [{"id": 60 + n, "parentId": n} for n in range(1, 61)] + [{"id": 120 + n, "parentId": 60 + n} for n in range(1, 61)]
    sent = []
    restore._upload_batch = lambda url, kind, batch, *rest: (sent.append(batch), (len(batch), 0, []))[1]
    restore.import_all_data({"posts": posts}, None)
    check("restore script: every post is sent once", sorted(p["id"] for b in sent for p in b) == list(range(1, 181)))
    check("restore script: every reply is sent with its parent",
          all(p["parentId"] is None or p["parentId"] in {q["id"] for q in b} for b in sent for p in b))
    check("restore script: batches keep to the size", all(len(b) <= restore.BATCH_SIZE for b in sent), [len(b) for b in sent])

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
