"""Centralized role-based access control.

This module is the single source of truth for permissions. Every route must
enforce access through `requires_permission` (or `requires_any_permission`) —
never rely on hiding a button or link in the client.
"""
from enum import Enum
from functools import wraps

from flask import abort
from flask_login import current_user


class Role(str, Enum):
    ADMIN = "admin"
    GOVERNMENT_CHEMIST = "government_chemist"
    DEPUTY_GOVERNMENT_CHEMIST = "deputy_government_chemist"
    DIRECTOR_FINANCE = "director_finance"
    DIRECTOR_HRMA = "director_hrma"
    BRANCH_HEAD = "branch_head"
    VIEWER = "viewer"


class Permission(str, Enum):
    VIEW_ALL_BUDGETS = "view_all_budgets"
    VIEW_OWN_BRANCH_BUDGETS = "view_own_branch_budgets"
    CREATE_EDIT_OWN_BUDGET = "create_edit_own_budget"
    SUBMIT_OWN_BUDGET = "submit_own_budget"
    REVIEW_DECIDE_BUDGET = "review_decide_budget"
    MANAGE_USERS = "manage_users"
    MANAGE_BRANCHES = "manage_branches"
    MANAGE_BRANCH_HEADS = "manage_branch_heads"
    VIEW_AUDIT_LOG = "view_audit_log"
    VIEW_OWN_BRANCH_AUDIT_LOG = "view_own_branch_audit_log"
    VIEW_NOTIFICATIONS = "view_notifications"


# Role -> set of permissions. Keep this the ONLY place permissions are granted.
ROLE_PERMISSIONS: dict[Role, set[Permission]] = {
    Role.ADMIN: {
        Permission.VIEW_ALL_BUDGETS,
        Permission.MANAGE_USERS,
        Permission.MANAGE_BRANCHES,
        Permission.MANAGE_BRANCH_HEADS,
        Permission.VIEW_AUDIT_LOG,
        Permission.VIEW_NOTIFICATIONS,
    },
    Role.GOVERNMENT_CHEMIST: {
        Permission.VIEW_ALL_BUDGETS,
        Permission.VIEW_AUDIT_LOG,
        Permission.VIEW_NOTIFICATIONS,
    },
    Role.DEPUTY_GOVERNMENT_CHEMIST: {
        Permission.VIEW_ALL_BUDGETS,
        Permission.VIEW_AUDIT_LOG,
        Permission.VIEW_NOTIFICATIONS,
    },
    Role.DIRECTOR_FINANCE: {
        Permission.VIEW_ALL_BUDGETS,
        Permission.REVIEW_DECIDE_BUDGET,
        Permission.VIEW_AUDIT_LOG,
        Permission.VIEW_NOTIFICATIONS,
    },
    Role.DIRECTOR_HRMA: {
        Permission.VIEW_OWN_BRANCH_BUDGETS,
        Permission.CREATE_EDIT_OWN_BUDGET,
        Permission.SUBMIT_OWN_BUDGET,
        Permission.VIEW_OWN_BRANCH_AUDIT_LOG,
        Permission.VIEW_NOTIFICATIONS,
    },
    Role.BRANCH_HEAD: {
        Permission.VIEW_OWN_BRANCH_BUDGETS,
        Permission.CREATE_EDIT_OWN_BUDGET,
        Permission.SUBMIT_OWN_BUDGET,
        Permission.VIEW_OWN_BRANCH_AUDIT_LOG,
        Permission.VIEW_NOTIFICATIONS,
    },
    Role.VIEWER: {
        Permission.VIEW_ALL_BUDGETS,
        Permission.VIEW_NOTIFICATIONS,
    },
}


def role_has_permission(role: str, permission: Permission) -> bool:
    try:
        role_enum = Role(role)
    except ValueError:
        return False
    return permission in ROLE_PERMISSIONS.get(role_enum, set())


# Whoever is assigned as a branch's head (Branch.head_user_id) may prepare and
# submit that branch's budgets, whatever their role. This must stay limited
# to budget create/edit/submit rights: it must NOT include audit-log or other
# permissions also granted to the BRANCH_HEAD role, or assigning someone (e.g.
# a viewer) as a branch head would silently grant those extra privileges too.
BRANCH_HEAD_PERMISSIONS = frozenset({
    Permission.VIEW_OWN_BRANCH_BUDGETS,
    Permission.CREATE_EDIT_OWN_BUDGET,
    Permission.SUBMIT_OWN_BUDGET,
})


def is_assigned_branch_head(user, branch_id: int | None = None) -> bool:
    """True if `user` is the assigned head of `branch_id` (or of any branch)."""
    from .extensions import db
    from .models import Branch

    user_id = getattr(user, "id", None)
    if user_id is None:
        return False
    query = Branch.query.filter_by(head_user_id=user_id)
    if branch_id is not None:
        query = query.filter_by(id=branch_id)
    return db.session.query(query.exists()).scalar()


def user_has_permission(user, permission: Permission) -> bool:
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if not getattr(user, "active", True):
        return False
    if role_has_permission(user.role, permission):
        return True
    return permission in BRANCH_HEAD_PERMISSIONS and is_assigned_branch_head(user)


def requires_permission(permission: Permission):
    """Route decorator enforcing a server-side permission check."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if not getattr(current_user, "is_authenticated", False):
                abort(401)
            if not user_has_permission(current_user, permission):
                abort(403)
            return view_func(*args, **kwargs)

        return wrapped

    return decorator


def requires_any_permission(*permissions: Permission):
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if not getattr(current_user, "is_authenticated", False):
                abort(401)
            if not any(
                user_has_permission(current_user, p) for p in permissions
            ):
                abort(403)
            return view_func(*args, **kwargs)

        return wrapped

    return decorator
