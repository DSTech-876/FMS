from flask import Flask, abort, redirect, request, url_for
from flask_login import current_user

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
        # Returning None for inactive users ends existing sessions as soon as
        # an administrator disables (or deletes) the account. The id also
        # carries the session generation (see User.get_id); a mismatch means
        # the cookie predates a disable, so it must not resurrect the session.
        # Legacy cookies (bare numeric id, issued before generations existed)
        # are only honoured while the account is still at generation 1.
        raw_id, _, generation = user_id.partition(".")
        if not raw_id.isdigit():
            return None
        user = db.session.get(User, int(raw_id))
        if user is None or not user.active:
            return None
        if generation != str(user.session_generation) and not (
            generation == "" and user.session_generation == 1
        ):
            return None
        return user

    @login_manager.unauthorized_handler
    def unauthorized():
        # The JSON API keeps answering 401; browser pages redirect to sign-in.
        if request.path.startswith("/api/"):
            abort(401)
        return redirect(url_for("web.login", next=request.full_path.rstrip("?")))

    from .auth import bp as auth_bp
    from .branches import bp as branches_bp
    from .budgets import bp as budgets_bp
    from .notifications import bp as notifications_bp
    from .audit import bp as audit_bp
    from .web import bp as web_bp
    from .web.security import csrf_token

    app.register_blueprint(auth_bp)
    app.register_blueprint(branches_bp)
    app.register_blueprint(budgets_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(audit_bp)
    app.register_blueprint(web_bp)
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.get("/")
    def index():
        # Browsers get the web UI; API clients (curl, scripts) keep the JSON summary.
        best = request.accept_mimetypes.best_match(["application/json", "text/html"])
        if best == "text/html":
            target = "web.dashboard" if current_user.is_authenticated else "web.login"
            return redirect(url_for(target))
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
