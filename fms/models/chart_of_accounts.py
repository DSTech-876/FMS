from ..extensions import db


class ChartOfAccount(db.Model):
    """A government chart-of-account line, seeded from the department's
    annual cash-flow workbook (object class / S1 / S2 / S3 segments).
    """

    __tablename__ = "chart_of_accounts"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False, index=True)
    obj = db.Column(db.Integer, nullable=False)
    s1 = db.Column(db.Integer, nullable=False, default=0)
    s2 = db.Column(db.Integer, nullable=False, default=0)
    s3 = db.Column(db.Integer, nullable=False, default=0)
    description = db.Column(db.String(255), nullable=False)
    # Category/subtotal rows (e.g. "COMPENSATION OF EMPLOYEES") vs. postable
    # line-item rows that a budget submission may reference.
    is_header = db.Column(db.Boolean, nullable=False, default=False)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ChartOfAccount {self.code} {self.description}>"

    @staticmethod
    def build_code(obj: int, s1: int, s2: int, s3: int) -> str:
        # Object class and S1 are joined (2,1,1,5 -> "21.1.5").
        return f"{obj}{s1}.{s2}.{s3}"
