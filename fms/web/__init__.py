"""Server-rendered web pages: sign in, sign up, password reset, account approval."""
from flask import Blueprint

bp = Blueprint("web", __name__)

from . import routes  # noqa: E402,F401
