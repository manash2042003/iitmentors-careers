"""Small security helpers: session key, CSRF protection, login rate limit."""
import hmac
import os
import secrets
import time

from flask import abort, request, session

PLACEHOLDERS = ("", "change-me", "dev-only-change-me")


def secret_key(path=".secret_key"):
    """Use SECRET_KEY if it was really set, else a random key kept in a local ignored file.
    A guessable key would let anyone forge a login cookie."""
    key = os.environ.get("SECRET_KEY", "")
    if key not in PLACEHOLDERS:
        return key
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


# CSRF: every form carries a secret that another website cannot read.
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(32)
    return session["csrf"]


def check_csrf():
    if request.method == "POST":
        sent, real = request.form.get("csrf", ""), session.get("csrf", "")
        if not real or not hmac.compare_digest(sent.encode(), real.encode()):
            abort(400, "This page expired. Go back, refresh it and try again.")


# Login rate limit, kept in memory (resets on restart; use Redis or a table with several servers).
MAX_FAILS, WINDOW = 5, 15 * 60
_fails = {}


def _recent(key):
    _fails[key] = [t for t in _fails.get(key, []) if t > time.time() - WINDOW]
    return _fails[key]


def too_many_attempts(key):
    return len(_recent(key)) >= MAX_FAILS


def record_fail(key):
    _recent(key).append(time.time())


def clear_fails(key):
    _fails.pop(key, None)
