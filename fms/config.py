"""Environment-driven configuration. Never hard-code secrets here."""
import os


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


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SECRET_KEY = "test-secret-key"
    WTF_CSRF_ENABLED = False
