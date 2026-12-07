from flask import Flask

from .config import Config
from .extensions import db, migrate, login_manager


def create_app(config_object: type = Config) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config_object)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)

    from .models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    from .auth import bp as auth_bp
    from .branches import bp as branches_bp
    from .budgets import bp as budgets_bp
    from .notifications import bp as notifications_bp
    from .audit import bp as audit_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(branches_bp)
    app.register_blueprint(budgets_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(audit_bp)

    @app.get("/")
    def index():
        return {
            "service": "Government Chemist FMS",
            "status": "ok",
            "health": "/healthz",
            "endpoints": sorted(
                {r.rule for r in app.url_map.iter_rules() if r.rule.startswith("/api/")}
            ),
        }

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app
