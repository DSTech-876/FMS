"""WSGI entrypoint: `flask --app wsgi run` or `gunicorn wsgi:app`."""
from fms import create_app

app = create_app()
