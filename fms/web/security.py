"""CSRF protection, password policy, and password-reset tokens for the web UI."""
import hashlib
import hmac
import re
import secrets
from urllib.parse import urlsplit

from flask import abort, current_app, request, session
from itsdangerous import BadSignature, URLSafeTimedSerializer

from ..extensions import db
from ..models import User

_CSRF_KEY = "_csrf_token"
_RESET_SALT = "fms-password-reset"

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,80}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def csrf_token() -> str:
    token = session.get(_CSRF_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[_CSRF_KEY] = token
    return token


def verify_csrf() -> None:
    expected = session.get(_CSRF_KEY)
    submitted = request.form.get("csrf_token", "")
    if not expected or not hmac.compare_digest(expected, submitted):
        abort(400, description="Your form session expired. Please reload the page and try again.")


def is_safe_next(target: str | None) -> bool:
    """Only allow same-site relative redirects after login."""
    if not target:
        return False
    parts = urlsplit(target)
    return (
        not parts.scheme and not parts.netloc and target.startswith("/")
        and not target.startswith("//") and "\\" not in target
    )


def password_problems(password: str, confirm: str) -> list[str]:
    problems = []
    min_len = current_app.config["PASSWORD_MIN_LENGTH"]
    if len(password) < min_len:
        problems.append(f"Password must be at least {min_len} characters.")
    has_letter = any(c.isalpha() for c in password)
    has_digit_or_symbol = any(not c.isalpha() for c in password)
    if not (has_letter and has_digit_or_symbol):
        problems.append("Password must mix letters with numbers or symbols.")
    if password != confirm:
        problems.append("Passwords do not match.")
    return problems


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=_RESET_SALT)


def _password_fingerprint(user: User) -> str:
    # Binding the token to the current hash makes it single-use: once the
    # password changes, every previously issued link stops working.
    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:16]


def make_reset_token(user: User) -> str:
    return _serializer().dumps({"uid": user.id, "ph": _password_fingerprint(user)})


def load_reset_token(token: str) -> User | None:
    try:
        data = _serializer().loads(
            token, max_age=current_app.config["PASSWORD_RESET_MAX_AGE"]
        )
    except BadSignature:  # includes SignatureExpired
        return None
    if not isinstance(data, dict):
        return None
    user = db.session.get(User, data.get("uid"))
    if user is None or not user.active:
        return None
    if not hmac.compare_digest(_password_fingerprint(user), str(data.get("ph", ""))):
        return None
    return user
