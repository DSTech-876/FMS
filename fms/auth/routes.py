from flask import Blueprint, jsonify, request
from flask_login import login_required, login_user, logout_user, current_user

from ..extensions import db
from ..models import User

bp = Blueprint("auth", __name__, url_prefix="/api/auth")


@bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    username = data.get("username")
    password = data.get("password")
    if not username or not password:
        return jsonify(error="username and password are required"), 400

    user = User.query.filter_by(username=username).first()
    if user is None or not user.active or not user.check_password(password):
        # Deliberately generic message: do not reveal whether the username
        # exists or the account is disabled.
        return jsonify(error="invalid credentials"), 401

    login_user(user)
    return jsonify(id=user.id, username=user.username, role=user.role)


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    return jsonify(ok=True)


@bp.get("/me")
@login_required
def me():
    return jsonify(
        id=current_user.id,
        username=current_user.username,
        role=current_user.role,
        branch_id=current_user.branch_id,
    )
