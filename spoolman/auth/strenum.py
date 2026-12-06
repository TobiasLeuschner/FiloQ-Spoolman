"""A ``StrEnum`` that also works on Python 3.10.

``enum.StrEnum`` arrived in Python 3.11, and the auth package uses it for its levels,
principal kinds and audit events. FiloQ Spoolman still supports Python 3.10 for
standalone installs, so this is the same behaviour spelled out: members are strings,
and ``str()`` and ``format()`` give the value rather than ``ClassName.MEMBER``.
"""

import sys
from enum import Enum

if sys.version_info >= (3, 11):
    from enum import StrEnum
else:

    class StrEnum(str, Enum):
        """Backport of ``enum.StrEnum`` for Python 3.10."""

        def __str__(self) -> str:
            """Return the value, as ``enum.StrEnum`` does."""
            return str(self.value)

        def __format__(self, format_spec: str) -> str:
            """Format the value, as ``enum.StrEnum`` does."""
            return str(self.value).__format__(format_spec)


__all__ = ["StrEnum"]
