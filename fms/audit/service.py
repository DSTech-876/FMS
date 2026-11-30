from ..extensions import db
from ..models import AuditLog


def record_audit(actor, action: str, entity_type: str, entity_id, before=None, after=None):
    """Append an immutable audit log row. Must be called within the same
    transaction as the change it documents so both succeed or roll back
    together."""
    entry = AuditLog(
        actor_id=getattr(actor, "id", None),
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
    )
    db.session.add(entry)
    return entry
