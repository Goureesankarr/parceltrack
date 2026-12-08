"""
Which status a parcel is allowed to move to next.

This is a "state machine": a fixed set of states, and a list of allowed moves
between them. It is plain Python with no database or web code, so it is easy to
read and easy to unit-test.
"""

# For each current status, the statuses that may come next.
ALLOWED_NEXT: dict[str, set[str]] = {
    "CREATED":          {"PICKED_UP", "EXCEPTION"},
    "PICKED_UP":        {"AT_HUB", "EXCEPTION"},
    "AT_HUB":           {"IN_TRANSIT", "OUT_FOR_DELIVERY", "EXCEPTION"},
    "IN_TRANSIT":       {"AT_HUB", "EXCEPTION"},
    "OUT_FOR_DELIVERY": {"DELIVERED", "AT_HUB", "EXCEPTION"},  # AT_HUB = failed delivery, back to hub
    "EXCEPTION":        {"AT_HUB", "IN_TRANSIT", "OUT_FOR_DELIVERY"},  # problem fixed, parcel moves on
    "DELIVERED":        set(),  # final: nothing can happen after delivery
}

ALL_STATUSES = set(ALLOWED_NEXT)

# Scans that happen inside a hub, so the request must say which hub.
NEEDS_HUB = {"AT_HUB", "OUT_FOR_DELIVERY", "DELIVERED"}


def can_move(current: str, new: str) -> bool:
    """True if a parcel in `current` status may move to `new` status."""
    return new in ALLOWED_NEXT.get(current, set())
