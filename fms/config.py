"""Environment-driven configuration. Never hard-code secrets here."""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    SECRET_KEY = os.environ.get("FMS_SECRET_KEY", "dev-insecure-key-change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "FMS_DATABASE_URL", "sqlite:///fms_dev.db"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"future": True}
    # Tolerance used when reconciling monthly amounts against the annual total.
    BUDGET_RECONCILIATION_TOLERANCE = float(
        os.environ.get("FMS_BUDGET_TOLERANCE", "0.01")
    )
    # Workbook whose layout Excel exports reproduce.
    CASHFLOW_TEMPLATE = os.environ.get(
        "FMS_CASHFLOW_TEMPLATE", str(PROJECT_ROOT / "Cash flow.xlsx")
    )

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Enable once the site is served over HTTPS.
    SESSION_COOKIE_SECURE = _env_bool("FMS_SECURE_COOKIES", False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE

    # Self-service registration (accounts stay inactive until an admin approves).
    ALLOW_SIGNUP = _env_bool("FMS_ALLOW_SIGNUP", True)
    PASSWORD_MIN_LENGTH = int(os.environ.get("FMS_PASSWORD_MIN_LENGTH", "10"))
    PASSWORD_RESET_MAX_AGE = int(os.environ.get("FMS_PASSWORD_RESET_MAX_AGE", "3600"))
    # Public base URL used in emailed links (e.g. http://10.1.20.156:8088).
    # Falls back to the request host when unset.
    BASE_URL = os.environ.get("FMS_BASE_URL", "").rstrip("/")

    # Outgoing email for password-reset links. Without FMS_SMTP_HOST, reset
    # requests are routed to administrators as in-app notifications instead.
    SMTP_HOST = os.environ.get("FMS_SMTP_HOST", "")
    SMTP_PORT = int(os.environ.get("FMS_SMTP_PORT", "587"))
    SMTP_USER = os.environ.get("FMS_SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("FMS_SMTP_PASSWORD", "")
    SMTP_STARTTLS = _env_bool("FMS_SMTP_STARTTLS", True)
    MAIL_FROM = os.environ.get("FMS_MAIL_FROM", "fms@localhost")


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SECRET_KEY = "test-secret-key"
    WTF_CSRF_ENABLED = False
    ALLOW_SIGNUP = True
    SMTP_HOST = ""
    BASE_URL = ""
