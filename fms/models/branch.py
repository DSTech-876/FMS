from ..extensions import db


class Branch(db.Model):
    __tablename__ = "branches"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    code = db.Column(db.String(20), unique=True, nullable=False)
    head_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", use_alter=True, name="fk_branch_head_user"),
        nullable=True,
    )

    head = db.relationship("User", foreign_keys=[head_user_id])
    members = db.relationship(
        "User", back_populates="branch", foreign_keys="User.branch_id"
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Branch {self.code} {self.name}>"


# Canonical seed data for the four fixed branches.
SEED_BRANCHES = [
    {"name": "HRM&A", "code": "HRMA"},
    {"name": "Analytical & Advisory", "code": "ANAD"},
    {"name": "Executive Branch", "code": "EXEC"},
    {"name": "Quality Assurance Branch", "code": "QAB"},
]
