"""Server-rendered web pages: accounts, administration, and budget submission/review."""
from flask import Blueprint

bp = Blueprint("web", __name__)

from . import routes, budgets  # noqa: E402,F401
