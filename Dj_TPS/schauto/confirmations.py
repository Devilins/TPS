import hashlib
import json


def photographer_signature(assignment):
    """Подтверждение относится к этому фотографу и неизменившемуся заказу."""
    a = assignment
    order = a.order
    data = [a.staff_id, a.order_id, a.part_no, a.parts_total, str(a.date), a.start_min, a.end_min,
            order.venue_id, order.fingerprint, order.slots, order.extra_minutes]
    return hashlib.sha256(json.dumps(data, ensure_ascii=True, sort_keys=True, default=str).encode()).hexdigest()
