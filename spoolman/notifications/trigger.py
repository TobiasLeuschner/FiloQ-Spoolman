"""A flag that asks for the notification conditions to be checked again soon.

Set after every spool change (spoolman.database.spool.spool_changed). Kept free of imports so
the spool module can use it without an import cycle; the notification engine polls it.
"""

_requested = False


def request_evaluation() -> None:
    """Ask for the conditions to be checked at the next opportunity."""
    global _requested  # noqa: PLW0603
    _requested = True


def take() -> bool:
    """Return whether a check was requested, and clear the request."""
    global _requested
    requested, _requested = _requested, False
    return requested
