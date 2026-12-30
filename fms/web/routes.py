import os
import re
from datetime import datetime, timezone
from functools import wraps
from io import BytesIO

from flask import (
    abort, current_app, flash, redirect, render_template, request, url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, inspect, or_, text
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from . import bp
from .mail import mail_enabled, send_mail
from .security import (
    EMAIL_RE, USERNAME_RE, is_safe_next, load_reset_token, make_reset_token,
    password_problems, verify_csrf,
)
from ..audit import record_audit
from ..extensions import db
from ..models import (
    AuditLog, Branch, BudgetSubmission, ChartOfAccount,
    DepartmentBudgetReference, DepartmentBudgetReferenceLine,
    DecisionHistory, Notification, User,
)
from ..models.budget import BudgetState
from ..chart_of_accounts.loader import (
    WorkbookImportError,
    parse_workbook_import,
    upsert_accounts,
)
from ..notifications import notify
from ..rbac import Permission, Role, user_has_permission

BRANCH_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,19}$")

BUDGET_STATE_LABELS = {
    BudgetState.DRAFT.value: "Draft",
    BudgetState.SUBMITTED.value: "Submitted",
    BudgetState.UNDER_REVIEW.value: "Under review",
    BudgetState.APPROVED.value: "Approved",
    BudgetState.DENIED.value: "Denied",
    BudgetState.RETURNED_FOR_REVISION.value: "Returned for revision",
}


def _budget_state_counts(query) -> dict:
    counts = {state.value: 0 for state in BudgetState}
    rows = (
        query.with_entities(BudgetSubmission.state, func.count(BudgetSubmission.id))
        .group_by(BudgetSubmission.state)
        .all()
    )
    for state, count in rows:
        counts[state] = count
    return counts

# Roles whose budgets are scoped to a branch, so activation must pick one.
BRANCH_ROLES = {Role.BRANCH_HEAD.value, Role.DIRECTOR_HRMA.value}
ROLE_LABELS = {
    Role.ADMIN.value: "Administrator",
    Role.GOVERNMENT_CHEMIST.value: "Government Chemist",
    Role.DEPUTY_GOVERNMENT_CHEMIST.value: "Deputy Government Chemist",
    Role.DIRECTOR_FINANCE.value: "Director, Finance & Accounts",
    Role.DIRECTOR_HRMA.value: "Director, HRM&A",
    Role.BRANCH_HEAD.value: "Branch Head",
    Role.VIEWER.value: "Viewer",
}
_DUMMY_HASH = generate_password_hash("fms-timing-equaliser")
RESET_SENT_MESSAGE = (
    "If an active account matches what you entered, password reset "
    "instructions have been sent. If you do not receive an email, contact "
    "your system administrator."
)


@bp.before_request
def _csrf_protect():
    if request.method == "POST":
        verify_csrf()


@bp.app_context_processor
def _inject_helpers():
    return {
        "role_label": lambda role: ROLE_LABELS.get(role, role),
        "can_manage_users": user_has_permission(current_user, Permission.MANAGE_USERS),
        "can_manage_branches": user_has_permission(current_user, Permission.MANAGE_BRANCHES),
        "signup_enabled": current_app.config["ALLOW_SIGNUP"],
        "static_url": _versioned_static_url,
    }


def _versioned_static_url(filename: str) -> str:
    """Static URL with the file's mtime appended so browsers pick up changes
    after an update instead of serving a stale cached copy."""
    try:
        version = int(os.path.getmtime(os.path.join(current_app.static_folder, filename)))
    except OSError:
        return url_for("static", filename=filename)
    return url_for("static", filename=filename, v=version)


def _department_budget_schema_ready() -> bool:
    inspector = inspect(db.engine)
    for model in (DepartmentBudgetReference, DepartmentBudgetReferenceLine):
        table = model.__table__
        if not inspector.has_table(table.name):
            return False
        existing_columns = {
            column["name"] for column in inspector.get_columns(table.name)
        }
        if not {column.name for column in table.columns}.issubset(existing_columns):
            return False
    return True


@bp.errorhandler(400)
@bp.errorhandler(403)
@bp.errorhandler(404)
def _error_page(error):
    return render_template("error.html", error=error), error.code


def _manage_users_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not user_has_permission(current_user, Permission.MANAGE_USERS):
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def _manage_branches_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not user_has_permission(current_user, Permission.MANAGE_BRANCHES):
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def _active_admins():
    return User.query.filter_by(role=Role.ADMIN.value, active=True).all()


def _external_url(endpoint: str, **values) -> str:
    base = current_app.config["BASE_URL"]
    if base:
        return base + url_for(endpoint, **values)
    return url_for(endpoint, _external=True, **values)


def _find_user(identifier: str) -> User | None:
    identifier = identifier.strip()
    if not identifier:
        return None
    return User.query.filter(
        or_(User.username == identifier, func.lower(User.email) == identifier.lower())
    ).first()


@bp.get("/dashboard")
@login_required
def dashboard():
    unread = Notification.query.filter_by(
        recipient_id=current_user.id, read_at=None
    ).count()
    pending = (
        User.query.filter_by(active=False, disabled_at=None).count()
        if user_has_permission(current_user, Permission.MANAGE_USERS) else 0
    )
    branch_count = (
        Branch.query.count()
        if user_has_permission(current_user, Permission.MANAGE_BRANCHES) else 0
    )
    user_count = (
        User.query.count()
        if user_has_permission(current_user, Permission.MANAGE_USERS) else 0
    )

    budget_counts = None
    own_branch_counts = None
    can_submit_budget = user_has_permission(current_user, Permission.SUBMIT_OWN_BUDGET)
    if user_has_permission(current_user, Permission.VIEW_ALL_BUDGETS):
        budget_counts = _budget_state_counts(BudgetSubmission.query)
    if current_user.branch_id and (
        can_submit_budget
        or (budget_counts is None
            and user_has_permission(current_user, Permission.VIEW_OWN_BRANCH_BUDGETS))
    ):
        own_branch_counts = _budget_state_counts(
            BudgetSubmission.query.filter_by(branch_id=current_user.branch_id)
        )

    # Drafts and returned budgets the branch still has to send to Finance.
    to_submit = []
    if can_submit_budget and current_user.branch_id:
        to_submit = (
            BudgetSubmission.query.filter_by(branch_id=current_user.branch_id)
            .filter(BudgetSubmission.state.in_((
                BudgetState.DRAFT.value, BudgetState.RETURNED_FOR_REVISION.value,
            )))
            .order_by(BudgetSubmission.updated_at.desc())
            .all()
        )

    needs_review = 0
    if budget_counts and user_has_permission(current_user, Permission.REVIEW_DECIDE_BUDGET):
        needs_review = (
            budget_counts.get(BudgetState.SUBMITTED.value, 0)
            + budget_counts.get(BudgetState.UNDER_REVIEW.value, 0)
        )

    return render_template(
        "dashboard.html",
        unread=unread,
        pending=pending,
        branch_count=branch_count,
        user_count=user_count,
        budget_counts=budget_counts,
        own_branch_counts=own_branch_counts,
        needs_review=needs_review,
        budget_state_labels=BUDGET_STATE_LABELS,
        can_review_budgets=user_has_permission(current_user, Permission.REVIEW_DECIDE_BUDGET),
        can_submit_budget=can_submit_budget,
        to_submit=to_submit,
        headed_branch=Branch.query.filter_by(head_user_id=current_user.id).first(),
    )


@bp.route("/login", methods=["GET", "POST"])
def login():
    next_url = request.values.get("next")
    if not is_safe_next(next_url):
        next_url = None
    if current_user.is_authenticated:
        return redirect(next_url or url_for("web.dashboard"))

    identifier = ""
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")
        user = _find_user(identifier)
        if user is None:
            # Spend the same hashing time as a real check so response timing
            # does not reveal which usernames exist.
            check_password_hash(_DUMMY_HASH, password)
            flash("Invalid username/email or password.", "error")
        elif not user.check_password(password):
            flash("Invalid username/email or password.", "error")
        elif not user.active:
            flash(
                "Your account is awaiting administrator approval or has been "
                "disabled. Contact your system administrator.",
                "warning",
            )
        else:
            login_user(user, remember=bool(request.form.get("remember")))
            return redirect(next_url or url_for("web.dashboard"))
        return render_template("auth/login.html", identifier=identifier, next=next_url), 401

    return render_template("auth/login.html", identifier=identifier, next=next_url)


@bp.post("/logout")
def logout():
    logout_user()
    flash("You have been signed out.", "success")
    return redirect(url_for("web.login"))


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if not current_app.config["ALLOW_SIGNUP"]:
        abort(404)
    if current_user.is_authenticated:
        return redirect(url_for("web.dashboard"))

    branches = Branch.query.order_by(Branch.name).all()
    form = {
        "username": request.form.get("username", "").strip(),
        "email": request.form.get("email", "").strip().lower(),
        "branch_id": request.form.get("branch_id", ""),
    }
    if request.method == "GET":
        return render_template("auth/signup.html", form=form, branches=branches)

    errors = []
    if not USERNAME_RE.match(form["username"]):
        errors.append(
            "Username must be 3-80 characters: letters, numbers, dot, dash or underscore."
        )
    if not EMAIL_RE.match(form["email"]) or len(form["email"]) > 255:
        errors.append("Enter a valid email address.")
    errors += password_problems(
        request.form.get("password", ""), request.form.get("confirm_password", "")
    )
    branch = None
    if form["branch_id"]:
        branch = db.session.get(Branch, int(form["branch_id"])) if form["branch_id"].isdigit() else None
        if branch is None:
            errors.append("Select a valid branch.")
    if not errors:
        if User.query.filter(func.lower(User.username) == form["username"].lower()).first():
            errors.append("That username is already taken.")
        if User.query.filter(func.lower(User.email) == form["email"]).first():
            errors.append("An account with that email already exists.")
    if errors:
        for message in errors:
            flash(message, "error")
        return render_template("auth/signup.html", form=form, branches=branches), 400

    # New accounts get the least-privileged role and stay inactive until an
    # administrator approves them and assigns the real role/branch.
    user = User(
        username=form["username"], email=form["email"], role=Role.VIEWER.value,
        branch_id=branch.id if branch else None, active=False,
    )
    user.set_password(request.form["password"])
    db.session.add(user)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash("That username or email is already registered.", "error")
        return render_template("auth/signup.html", form=form, branches=branches), 400

    record_audit(
        None, "USER_SIGNUP", "User", user.id,
        after={"username": user.username, "email": user.email,
               "requested_branch_id": user.branch_id},
    )
    for admin in _active_admins():
        notify(
            admin, "admin_change",
            f"New account '{user.username}' is awaiting approval.",
            related_entity_type="User", related_entity_id=user.id,
        )
    db.session.commit()
    flash(
        "Account created. An administrator must approve it before you can sign in.",
        "success",
    )
    return redirect(url_for("web.login"))


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET":
        return render_template("auth/forgot_password.html")

    user = _find_user(request.form.get("identifier", ""))
    if user is not None and user.active:
        record_audit(None, "PASSWORD_RESET_REQUESTED", "User", user.id)
        delivered = False
        # This endpoint is unauthenticated, so the request's Host header is
        # attacker-controlled. Only email a reset link when a trusted
        # FMS_BASE_URL is configured; otherwise fall back to notifying an
        # admin, who issues the link from the (authenticated) Users page.
        if mail_enabled() and current_app.config["BASE_URL"]:
            minutes = current_app.config["PASSWORD_RESET_MAX_AGE"] // 60
            link = _external_url("web.reset_password", token=make_reset_token(user))
            delivered = send_mail(
                user.email, "FMS password reset",
                f"Hello {user.username},\n\n"
                f"Use the link below to choose a new FMS password. It expires in "
                f"{minutes} minutes and can be used once.\n\n{link}\n\n"
                "If you did not request this, you can ignore this email.\n",
            )
        if not delivered:
            for admin in _active_admins():
                if admin.id != user.id:
                    notify(
                        admin, "admin_change",
                        f"'{user.username}' requested a password reset. Issue a "
                        "reset link from the Users page.",
                        related_entity_type="User", related_entity_id=user.id,
                    )
        db.session.commit()

    flash(RESET_SENT_MESSAGE, "info")
    return redirect(url_for("web.login"))


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = load_reset_token(token)
    if user is None:
        return render_template("auth/reset_password.html", invalid=True), 400
    if request.method == "GET":
        return render_template("auth/reset_password.html", invalid=False)

    password = request.form.get("password", "")
    problems = password_problems(password, request.form.get("confirm_password", ""))
    if problems:
        for message in problems:
            flash(message, "error")
        return render_template("auth/reset_password.html", invalid=False), 400

    user.set_password(password)
    record_audit(user, "PASSWORD_RESET", "User", user.id)
    db.session.commit()
    if current_user.is_authenticated:
        logout_user()
    flash("Your password has been reset. Please sign in.", "success")
    return redirect(url_for("web.login"))


def _render_users_page(reset_link=None):
    users = User.query.order_by(User.active, User.username).all()
    branches = Branch.query.order_by(Branch.name).all()
    return render_template(
        "admin/users.html", users=users, branches=branches,
        roles=ROLE_LABELS, branch_roles=BRANCH_ROLES, reset_link=reset_link,
    )


def _user_snapshot(user: User) -> dict:
    return {
        "username": user.username, "email": user.email, "role": user.role,
        "branch_id": user.branch_id, "active": user.active,
    }


def _is_last_active_admin(user: User) -> bool:
    if user.role != Role.ADMIN.value or not user.active:
        return False
    # Lock every active admin row (in a stable order, to avoid deadlocks
    # between concurrent callers) before counting, so two concurrent
    # edit/disable/delete requests can't both observe "another admin
    # exists" and commit, leaving none. SQLite ignores with_for_update(), so
    # there we first take the database's write (RESERVED) lock; it is held
    # until the caller commits or rolls back, serializing concurrent guards.
    if db.session.get_bind().dialect.name == "sqlite":
        db.session.execute(text("UPDATE users SET id = id WHERE 0"))
    active_admins = (
        User.query.filter(User.role == Role.ADMIN.value, User.active.is_(True))
        .order_by(User.id)
        .with_for_update()
        .all()
    )
    return len(active_admins) <= 1


def _release_branch_headships(user: User, keep_branch_id: int | None = None) -> list[str]:
    """Unassign `user` as head of any branch (except `keep_branch_id`),
    auditing each change. Returns the affected branch names."""
    released = []
    query = Branch.query.filter_by(head_user_id=user.id)
    if keep_branch_id is not None:
        query = query.filter(Branch.id != keep_branch_id)
    for branch in query.all():
        branch.head_user_id = None
        record_audit(
            current_user, "BRANCH_UPDATED", "Branch", branch.id,
            before={"head_user_id": user.id}, after={"head_user_id": None},
        )
        released.append(branch.name)
    return released


def _user_has_activity(user: User) -> bool:
    return bool(
        BudgetSubmission.query.filter_by(submitted_by_id=user.id).count()
        or DecisionHistory.query.filter_by(actor_id=user.id).count()
        or AuditLog.query.filter_by(actor_id=user.id).count()
    )


@bp.get("/admin/users")
@_manage_users_required
def admin_users():
    return _render_users_page()


@bp.post("/admin/users/<int:user_id>/activate")
@_manage_users_required
def admin_activate_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if not user.is_pending:
        flash("That account is not awaiting approval.", "error")
        return redirect(url_for("web.admin_users"))
    role = request.form.get("role", "")
    branch_id = request.form.get("branch_id", "")
    if role not in ROLE_LABELS:
        flash("Select a valid role.", "error")
        return redirect(url_for("web.admin_users"))
    branch = db.session.get(Branch, int(branch_id)) if branch_id.isdigit() else None
    if role in BRANCH_ROLES and branch is None:
        flash(f"A branch is required for the {ROLE_LABELS[role]} role.", "error")
        return redirect(url_for("web.admin_users"))

    before = {"active": user.active, "role": user.role, "branch_id": user.branch_id}
    user.active = True
    user.disabled_at = None
    user.role = role
    user.branch_id = branch.id if branch else None
    record_audit(
        current_user, "USER_ACTIVATED", "User", user.id, before=before,
        after={"active": True, "role": role, "branch_id": user.branch_id},
    )
    notify(
        user, "admin_change",
        f"Your account was approved with the role {ROLE_LABELS[role]}.",
        related_entity_type="User", related_entity_id=user.id,
    )
    db.session.commit()
    send_mail(
        user.email, "FMS account approved",
        f"Hello {user.username},\n\nYour FMS account has been approved. "
        f"Sign in at {_external_url('web.login')}\n",
    )
    flash(f"Activated '{user.username}' as {ROLE_LABELS[role]}.", "success")
    return redirect(url_for("web.admin_users"))


@bp.post("/admin/users/<int:user_id>/reject")
@_manage_users_required
def admin_reject_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if not user.is_pending:
        flash("Only accounts awaiting approval can be rejected.", "error")
        return redirect(url_for("web.admin_users"))
    snapshot = {"username": user.username, "email": user.email, "role": user.role}
    try:
        Notification.query.filter_by(recipient_id=user.id).delete()
        db.session.delete(user)
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash(
            f"'{snapshot['username']}' has activity on record and cannot be deleted.",
            "error",
        )
        return redirect(url_for("web.admin_users"))
    record_audit(current_user, "USER_REJECTED", "User", user_id, before=snapshot)
    db.session.commit()
    flash(f"Rejected and removed account '{snapshot['username']}'.", "success")
    return redirect(url_for("web.admin_users"))


@bp.post("/admin/users/<int:user_id>/reset-link")
@_manage_users_required
def admin_reset_link(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if not user.active:
        flash("Activate the account before issuing a reset link.", "error")
        return redirect(url_for("web.admin_users"))
    link = _external_url("web.reset_password", token=make_reset_token(user))
    record_audit(current_user, "PASSWORD_RESET_LINK_ISSUED", "User", user.id)
    db.session.commit()
    return _render_users_page(reset_link={"username": user.username, "url": link})


@bp.post("/admin/users/<int:user_id>/edit")
@_manage_users_required
def admin_edit_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if user.is_pending:
        flash("Approve or reject pending accounts instead of editing them.", "error")
        return redirect(url_for("web.admin_users"))

    username = request.form.get("username", "").strip()
    email = request.form.get("email", "").strip().lower()
    role = request.form.get("role", "")
    branch_id = request.form.get("branch_id", "")

    errors = []
    if not USERNAME_RE.match(username):
        errors.append(
            "Username must be 3-80 characters: letters, numbers, dot, dash or underscore."
        )
    if not EMAIL_RE.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    if role not in ROLE_LABELS:
        errors.append("Select a valid role.")
    branch = None
    if branch_id:
        branch = db.session.get(Branch, int(branch_id)) if branch_id.isdigit() else None
        if branch is None:
            errors.append("Select a valid branch.")
    if role in BRANCH_ROLES and branch is None:
        errors.append(f"A branch is required for the {ROLE_LABELS[role]} role.")
    if role != user.role:
        if user.id == current_user.id:
            errors.append("You cannot change your own role.")
        elif _is_last_active_admin(user):
            errors.append("At least one active administrator is required.")
    if not errors:
        others = User.query.filter(User.id != user.id)
        if others.filter(func.lower(User.username) == username.lower()).first():
            errors.append("That username is already taken.")
        if others.filter(func.lower(User.email) == email).first():
            errors.append("An account with that email already exists.")
    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("web.admin_users"))

    before = _user_snapshot(user)
    user.username = username
    user.email = email
    user.role = role
    user.branch_id = branch.id if branch else None
    after = _user_snapshot(user)
    if after == before:
        flash(f"No changes made to '{user.username}'.", "info")
        return redirect(url_for("web.admin_users"))
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash("That username or email is already registered.", "error")
        return redirect(url_for("web.admin_users"))

    changed = sorted(k for k in after if after[k] != before[k])
    record_audit(
        current_user, "USER_UPDATED", "User", user.id,
        before={k: before[k] for k in changed}, after={k: after[k] for k in changed},
    )
    released = []
    if user.branch_id != before["branch_id"]:
        released = _release_branch_headships(user, keep_branch_id=user.branch_id)
    if user.active:
        branch_name = branch.name if branch else "no branch"
        notify(
            user, "admin_change",
            "An administrator updated your account: role "
            f"{ROLE_LABELS[role]}, {branch_name}.",
            related_entity_type="User", related_entity_id=user.id,
        )
    db.session.commit()
    message = f"Updated '{user.username}'."
    if released:
        message += f" No longer head of: {', '.join(released)}."
    flash(message, "success")
    return redirect(url_for("web.admin_users"))


@bp.post("/admin/users/<int:user_id>/disable")
@_manage_users_required
def admin_disable_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if not user.active:
        flash("Only active accounts can be disabled.", "error")
        return redirect(url_for("web.admin_users"))
    if user.id == current_user.id:
        flash("You cannot disable your own account.", "error")
        return redirect(url_for("web.admin_users"))
    if _is_last_active_admin(user):
        flash("At least one active administrator is required.", "error")
        return redirect(url_for("web.admin_users"))

    user.active = False
    user.disabled_at = datetime.now(timezone.utc)
    # Invalidate any outstanding session/remember cookie immediately, even if
    # it never reconnects while the account is disabled.
    user.session_generation += 1
    record_audit(
        current_user, "USER_DISABLED", "User", user.id,
        before={"active": True}, after={"active": False},
    )
    released = _release_branch_headships(user)
    db.session.commit()
    message = f"Disabled '{user.username}'. They can no longer sign in."
    if released:
        message += f" No longer head of: {', '.join(released)}."
    flash(message, "success")
    return redirect(url_for("web.admin_users"))


@bp.post("/admin/users/<int:user_id>/enable")
@_manage_users_required
def admin_enable_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if user.active or user.is_pending:
        flash("Only disabled accounts can be re-enabled.", "error")
        return redirect(url_for("web.admin_users"))
    if user.role in BRANCH_ROLES and user.branch_id is None:
        flash(
            f"Assign a branch before re-enabling a {ROLE_LABELS[user.role]}.", "error"
        )
        return redirect(url_for("web.admin_users"))

    user.active = True
    user.disabled_at = None
    record_audit(
        current_user, "USER_ENABLED", "User", user.id,
        before={"active": False}, after={"active": True},
    )
    notify(
        user, "admin_change", "Your account has been re-enabled.",
        related_entity_type="User", related_entity_id=user.id,
    )
    db.session.commit()
    flash(f"Re-enabled '{user.username}'.", "success")
    return redirect(url_for("web.admin_users"))


@bp.post("/admin/users/<int:user_id>/delete")
@_manage_users_required
def admin_delete_user(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if user.id == current_user.id:
        flash("You cannot delete your own account.", "error")
        return redirect(url_for("web.admin_users"))
    if _is_last_active_admin(user):
        flash("At least one active administrator is required.", "error")
        return redirect(url_for("web.admin_users"))
    # Budgets, decisions and audit entries must keep pointing at a real
    # account, so users with recorded activity are disabled, not deleted.
    if _user_has_activity(user):
        flash(
            f"'{user.username}' has activity on record and cannot be deleted. "
            "Disable the account instead.",
            "error",
        )
        return redirect(url_for("web.admin_users"))

    snapshot = _user_snapshot(user)
    _release_branch_headships(user)
    Notification.query.filter_by(recipient_id=user.id).delete()
    try:
        db.session.delete(user)
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash(
            f"'{snapshot['username']}' has activity on record and cannot be deleted. "
            "Disable the account instead.",
            "error",
        )
        return redirect(url_for("web.admin_users"))
    record_audit(current_user, "USER_DELETED", "User", user_id, before=snapshot)
    db.session.commit()
    flash(f"Deleted account '{snapshot['username']}'.", "success")
    return redirect(url_for("web.admin_users"))


@bp.get("/admin/branches")
@_manage_branches_required
def admin_branches():
    branches = Branch.query.order_by(Branch.name).all()
    active_users = User.query.filter_by(active=True).order_by(User.username).all()
    department_budget_schema_ready = _department_budget_schema_ready()
    budget_references = (
        DepartmentBudgetReference.query.order_by(
            DepartmentBudgetReference.fiscal_year.desc()
        ).all()
        if department_budget_schema_ready
        else []
    )
    return render_template(
        "admin/branches.html", branches=branches, users=active_users,
        budget_references=budget_references,
        department_budget_schema_ready=department_budget_schema_ready,
    )


@bp.post("/admin/branches")
@_manage_branches_required
def admin_create_branch():
    name = request.form.get("name", "").strip()
    code = request.form.get("code", "").strip().upper()
    errors = []
    if not name or len(name) > 120:
        errors.append("Enter a branch name (up to 120 characters).")
    if not BRANCH_CODE_RE.match(code):
        errors.append(
            "Code must be 2-20 characters: uppercase letters, numbers, dash or underscore."
        )
    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("web.admin_branches"))

    branch = Branch(name=name, code=code)
    db.session.add(branch)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash("A branch with that name or code already exists.", "error")
        return redirect(url_for("web.admin_branches"))
    record_audit(
        current_user, "BRANCH_CREATED", "Branch", branch.id,
        after={"name": branch.name, "code": branch.code},
    )
    db.session.commit()
    flash(f"Created branch '{branch.name}'.", "success")
    return redirect(url_for("web.admin_branches"))


@bp.post("/admin/budgets/import")
@bp.post("/admin/branches/import")
@bp.post("/admin/branches/import-workbook")
@_manage_branches_required
def admin_import_department_budget():
    if not _department_budget_schema_ready():
        flash(
            "The database needs its latest migrations before yearly budget "
            "ceilings can be imported. Run ./update.sh on the application server.",
            "error",
        )
        return redirect(url_for("web.admin_branches"))

    uploaded = (
        request.files.get("workbook")
        or request.files.get("file")
        or request.files.get("document")
    )
    if uploaded is None or not uploaded.filename:
        flash("Choose an Excel workbook to import.", "error")
        return redirect(url_for("web.admin_branches"))
    if not uploaded.filename.lower().endswith(".xlsx"):
        flash("Only .xlsx Excel workbooks can be imported.", "error")
        return redirect(url_for("web.admin_branches"))

    try:
        data = uploaded.stream.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            raise WorkbookImportError("The workbook exceeds the 10 MB import limit.")
        (
            fiscal_year,
            document_title,
            head_number,
            accounts,
            line_items,
        ) = parse_workbook_import(BytesIO(data))
    except WorkbookImportError as exc:
        flash(str(exc), "error")
        return redirect(url_for("web.admin_branches"))

    reference = DepartmentBudgetReference.query.filter_by(
        fiscal_year=fiscal_year
    ).with_for_update().first()
    committed = None
    if reference is not None:
        committed = BudgetSubmission.query.filter_by(
            period_type="yearly", fiscal_year=fiscal_year
        ).filter(BudgetSubmission.state != BudgetState.DRAFT.value).first()
    if committed is not None:
        flash(
            f"The FY {fiscal_year} reference cannot be replaced after a branch "
            f"budget has been submitted (submission #{committed.id}).",
            "error",
        )
        return redirect(url_for("web.admin_branches"))

    account_inserted = upsert_accounts(accounts)
    account_by_code = {account.code: account for account in ChartOfAccount.query.all()}
    before = None
    if reference is None:
        reference = DepartmentBudgetReference(
            fiscal_year=fiscal_year,
            source_filename=uploaded.filename[:255],
            document_title=document_title,
            head_number=head_number,
            imported_by_id=current_user.id,
        )
        db.session.add(reference)
    else:
        before = {
            "fiscal_year": reference.fiscal_year,
            "source_filename": reference.source_filename,
            "document_title": reference.document_title,
            "head_number": reference.head_number,
            "line_count": len(reference.line_items),
        }
        reference.source_filename = uploaded.filename[:255]
        reference.document_title = document_title
        reference.head_number = head_number
        reference.imported_by_id = current_user.id
        reference.imported_at = datetime.now(timezone.utc)
        reference.line_items.clear()
    db.session.flush()

    for line in line_items:
        account = account_by_code.get(line["code"])
        if account is None or account.is_header:
            continue
        db.session.add(DepartmentBudgetReferenceLine(
            reference_id=reference.id,
            account_id=account.id,
            annual_amount=line["annual_amount"],
            monthly_amounts=line["monthly_amounts"],
        ))

    record_audit(
        current_user,
        "DEPARTMENT_BUDGET_IMPORTED",
        "DepartmentBudgetReference",
        reference.id,
        before=before,
        after={
            "filename": uploaded.filename,
            "fiscal_year": fiscal_year,
            "document_title": document_title,
            "head_number": head_number,
            "account_count": len(accounts),
            "new_account_count": account_inserted,
            "line_item_count": len(line_items),
        },
    )
    db.session.commit()
    flash(
        f"Imported {len(line_items)} department reference line(s) for FY "
        f"{fiscal_year}. Branch yearly budgets will use these amounts as "
        "account ceilings.",
        "success",
    )
    return redirect(url_for("web.admin_branches"))


@bp.post("/admin/branches/<int:branch_id>/edit")
@_manage_branches_required
def admin_edit_branch(branch_id):
    branch = db.session.get(Branch, branch_id) or abort(404)
    name = request.form.get("name", "").strip()
    code = request.form.get("code", "").strip().upper()
    head_id = request.form.get("head_user_id", "")

    errors = []
    if not name or len(name) > 120:
        errors.append("Enter a branch name (up to 120 characters).")
    if not BRANCH_CODE_RE.match(code):
        errors.append(
            "Code must be 2-20 characters: uppercase letters, numbers, dash or underscore."
        )
    head = None
    if head_id:
        head = db.session.get(User, int(head_id)) if head_id.isdigit() else None
        if head is None or not head.active:
            errors.append("Select a valid, active branch head.")
    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("web.admin_branches"))

    before = {
        "name": branch.name, "code": branch.code, "head_user_id": branch.head_user_id,
    }
    branch.name = name
    branch.code = code
    branch.head_user_id = head.id if head else None
    released = []
    try:
        if head is not None:
            head.branch_id = branch.id
            # A user can only head one branch; clear any stale headship left
            # over from a previous assignment so the two don't fall out of
            # sync. Its query autoflushes the pending branch update, so it
            # must run inside this block to catch duplicate name/code errors.
            released = _release_branch_headships(head, keep_branch_id=branch.id)
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash("A branch with that name or code already exists.", "error")
        return redirect(url_for("web.admin_branches"))
    record_audit(
        current_user, "BRANCH_UPDATED", "Branch", branch.id, before=before,
        after={"name": branch.name, "code": branch.code, "head_user_id": branch.head_user_id},
    )
    if head is not None:
        notify(
            head, "admin_change",
            f"You have been assigned as head of {branch.name}.",
            related_entity_type="Branch", related_entity_id=branch.id,
        )
    db.session.commit()
    message = f"Updated branch '{branch.name}'."
    if released:
        message += f" No longer head of: {', '.join(released)}."
    flash(message, "success")
    return redirect(url_for("web.admin_branches"))


@bp.post("/admin/branches/<int:branch_id>/delete")
@_manage_branches_required
def admin_delete_branch(branch_id):
    branch = db.session.get(Branch, branch_id) or abort(404)
    snapshot = {"name": branch.name, "code": branch.code}

    # SQLite (used in dev/tests) does not enforce foreign keys by default, so
    # check explicitly rather than relying solely on IntegrityError.
    member_count = User.query.filter_by(branch_id=branch.id).count()
    budget_count = BudgetSubmission.query.filter_by(branch_id=branch.id).count()
    if member_count or budget_count:
        flash(
            f"'{snapshot['name']}' has {member_count} user(s) and {budget_count} "
            "budget(s) on record and cannot be deleted. Reassign them first.",
            "error",
        )
        return redirect(url_for("web.admin_branches"))

    try:
        db.session.delete(branch)
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash(
            f"'{snapshot['name']}' has users or budgets on record and cannot be deleted.",
            "error",
        )
        return redirect(url_for("web.admin_branches"))
    record_audit(current_user, "BRANCH_DELETED", "Branch", branch_id, before=snapshot)
    db.session.commit()
    flash(f"Deleted branch '{snapshot['name']}'.", "success")
    return redirect(url_for("web.admin_branches"))
