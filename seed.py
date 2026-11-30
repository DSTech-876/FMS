"""Seed script: creates branches, one admin user, and loads the chart of
accounts from the supplied workbook. Run with:

    FMS_DATABASE_URL=sqlite:///fms_dev.db python seed.py
"""
import os
import sys

from fms import create_app
from fms.extensions import db
from fms.models import Branch, User
from fms.models.branch import SEED_BRANCHES
from fms.chart_of_accounts import seed_chart_of_accounts
from fms.rbac import Role


def run():
    app = create_app()
    with app.app_context():
        db.create_all()

        for data in SEED_BRANCHES:
            if not Branch.query.filter_by(code=data["code"]).first():
                db.session.add(Branch(**data))
        db.session.commit()

        admin_password = os.environ.get("FMS_ADMIN_PASSWORD")
        if not admin_password:
            print(
                "Set FMS_ADMIN_PASSWORD to seed the initial admin account.",
                file=sys.stderr,
            )
        elif not User.query.filter_by(username="admin").first():
            admin = User(username="admin", email="admin@example.gov", role=Role.ADMIN.value)
            admin.set_password(admin_password)
            db.session.add(admin)
            db.session.commit()
            print("Created initial admin user 'admin'.")

        workbook = "Cash flow.xlsx"
        if os.path.exists(workbook):
            inserted = seed_chart_of_accounts(workbook)
            print(f"Seeded {inserted} chart-of-account rows from {workbook}.")
        else:
            print(f"Workbook {workbook} not found; skipping chart-of-accounts seed.")


if __name__ == "__main__":
    run()
