"""One-time codes a Teacher or Admin issues so a person can set a new password.

For accounts the student check can not reset: mentors, guests, teachers and admins (and students who can not use
it). Who may issue for whom is may_issue(). A code works once, for CODE_SECONDS, and is dropped after MOST_TRIES
wrong guesses. Only its hash is kept, in a small file in the instance folder shared by every worker, so no database
table is needed.

Redeeming sets the Flask password. It also gives the page a short signed statement, which Spring accepts
(POST /mvc/person/reset/staff) to set the same password there. The label in what is signed means a signature made
for another purpose can never be accepted:

    statement = base64url(json) + "." + base64url(HMAC-SHA256(secret, "staff-reset-v1:" + base64url(json)))
    json      = {"by_admin": <bool>, "exp": <seconds>, "id": <once>, "uid": <uid>}
"""
import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time

from flask import current_app

from model import account_types

CODE_SECONDS = 15 * 60
STATEMENT_SECONDS = 300
MOST_TRIES = 5
PURPOSE = "staff-reset-v1:"
_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I, since people type these


def may_issue(issuer, target):
    """Why issuer may not give target a code, or None when they may."""
    if issuer.role not in account_types.staff_roles():
        return "Only a teacher or admin can issue a reset code."
    if issuer.uid == target.uid:
        return "Change your own password from your profile."
    if target.role in account_types.staff_roles() and not issuer.is_admin():
        return "Only an admin can issue a reset code for a teacher or admin."
    return None


def _path():
    return current_app.config.get("RESET_CODE_FILE") or os.path.join(current_app.instance_path, "reset_codes.json")


@contextlib.contextmanager
def _codes():
    """The stored codes, locked against the other workers, and saved if the block finishes."""
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path) as fh:
                codes = json.load(fh)
        except (OSError, ValueError):
            codes = {}
        codes = {uid: entry for uid, entry in codes.items() if entry["exp"] > time.time()}
        yield codes
        handle, temp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        with os.fdopen(handle, "w") as fh:
            json.dump(codes, fh)
        os.replace(temp, path)


def _hash(code):
    plain = "".join(ch for ch in str(code).upper() if ch.isalnum())
    return hashlib.sha256(plain.encode()).hexdigest()


def issue(uid, by_admin):
    """A new code for uid, replacing any it had."""
    code = "-".join("".join(secrets.choice(_LETTERS) for _ in range(4)) for _ in range(3))
    with _codes() as codes:
        codes[uid] = {"hash": _hash(code), "exp": int(time.time()) + CODE_SECONDS, "tries": 0, "by_admin": bool(by_admin)}
    return code


def redeem(uid, code):
    """The code's entry when it is right, which spends it, else None."""
    with _codes() as codes:
        entry = codes.get(uid)
        if entry is None:
            return None
        if hmac.compare_digest(entry["hash"], _hash(code)):
            return codes.pop(uid)
        entry["tries"] += 1
        if entry["tries"] >= MOST_TRIES:
            del codes[uid]
        return None


def _b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def statement(uid, by_admin):
    """The signed statement for Spring, or None when no shared secret is set."""
    secret = current_app.config.get("RESET_TOKEN_SECRET")
    if not secret:
        return None
    payload = {"uid": uid, "by_admin": bool(by_admin), "exp": int(time.time()) + STATEMENT_SECONDS,
               "id": secrets.token_urlsafe(12)}
    body = _b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    return body + "." + _b64(hmac.new(secret.encode(), (PURPOSE + body).encode(), hashlib.sha256).digest())
