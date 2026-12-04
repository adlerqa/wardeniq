from datetime import datetime, timezone

LOG = []


def record(actor, order_id, old_status, new_status):
    """Write one status change to the audit log with the time and the actor."""
    LOG.append({"at": datetime.now(timezone.utc).isoformat(), "actor": actor,
                "order_id": order_id, "from": old_status, "to": new_status})
