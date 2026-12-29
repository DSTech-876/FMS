import pytest

from fms import create_app
from fms.config import TestConfig
from fms.extensions import db as _db
from fms.models import (
    Branch,
    ChartOfAccount,
    DepartmentBudgetReference,
    DepartmentBudgetReferenceLine,
    User,
)
from fms.rbac import Role


@pytest.fixture()
def app():
    application = create_app(TestConfig)
    with application.app_context():
        _db.create_all()
        yield application
        _db.session.remove()
        _db.drop_all()


@pytest.fixture()
def db(app):
    return _db


@pytest.fixture()
def branches(db):
    hrma = Branch(name="HRM&A", code="HRMA")
    anad = Branch(name="Analytical & Advisory", code="ANAD")
    db.session.add_all([hrma, anad])
    db.session.commit()
    return {"hrma": hrma, "anad": anad}


@pytest.fixture()
def account(db, users):
    acc = ChartOfAccount(
        code="21.1.1", obj=2, s1=1, s2=1, s3=1,
        description="Salaries (monthly paid staff)", is_header=False,
    )
    db.session.add(acc)
    db.session.commit()
    reference = DepartmentBudgetReference(
        fiscal_year="2027-2028",
        source_filename="test-department.xlsx",
        imported_by_id=users["admin"].id,
    )
    reference.line_items.append(DepartmentBudgetReferenceLine(
        account_id=acc.id,
        annual_amount=1_000_000_000,
        monthly_amounts=[0] * 12,
    ))
    db.session.add(reference)
    db.session.commit()
    return acc


def _make_user(db, username, role, branch_id=None):
    user = User(
        username=username, email=f"{username}@example.gov", role=role,
        branch_id=branch_id,
    )
    user.set_password("Sup3rSecret!")
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture()
def users(db, branches):
    return {
        "admin": _make_user(db, "admin", Role.ADMIN.value),
        "government_chemist": _make_user(db, "government_chemist", Role.GOVERNMENT_CHEMIST.value),
        "deputy_government_chemist": _make_user(db, "deputy_government_chemist", Role.DEPUTY_GOVERNMENT_CHEMIST.value),
        "director_finance": _make_user(db, "director_finance", Role.DIRECTOR_FINANCE.value),
        "director_hrma": _make_user(db, "director_hrma", Role.DIRECTOR_HRMA.value, branches["hrma"].id),
        "branch_head_hrma": _make_user(db, "branch_head_hrma", Role.BRANCH_HEAD.value, branches["hrma"].id),
        "branch_head_anad": _make_user(db, "branch_head_anad", Role.BRANCH_HEAD.value, branches["anad"].id),
        "viewer": _make_user(db, "viewer", Role.VIEWER.value),
    }


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, username, password="Sup3rSecret!"):
    return client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
