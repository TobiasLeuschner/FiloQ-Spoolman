"""The "nearly empty" threshold of a spool.

A spool's own threshold wins, then its filament's, then its material's, then the global
``low_spool_threshold`` setting. Used by the notifications and the statistics alike, so a spool
counts as nearly empty in both or in neither.
"""

import math
from dataclasses import dataclass, field
from typing import Final

import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncSession

from spoolman.database import models
from spoolman.database import setting as db_setting

SCOPES: Final = ("spool", "filament", "material")
DEFAULT: Final = 100.0


@dataclass
class Thresholds:
    """All configured thresholds, loaded once."""

    default: float = DEFAULT
    spool: dict[int, float] = field(default_factory=dict)
    filament: dict[int, float] = field(default_factory=dict)
    material: dict[str, float] = field(default_factory=dict)

    def for_spool(self, spool_id: int, filament_id: int | None, material: str | None) -> float:
        """Resolve the threshold of one spool."""
        if spool_id in self.spool:
            return self.spool[spool_id]
        if filament_id is not None and filament_id in self.filament:
            return self.filament[filament_id]
        if material and material.strip().lower() in self.material:
            return self.material[material.strip().lower()]
        return self.default


def normalise_key(scope: str, key: str) -> str:
    """Store ids as plain numbers and materials lowercase."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of: {', '.join(SCOPES)}.")
    key = key.strip()
    if scope == "material":
        if not key or len(key) > 64:  # noqa: PLR2004
            raise ValueError("A material name of 1 to 64 characters is required.")
        return key.lower()
    if not key.isdigit():
        raise ValueError(f"A {scope} id is required.")
    return str(int(key))


async def load(db: AsyncSession) -> Thresholds:
    """Load the thresholds."""
    value = await db_setting.get_value(db, "low_spool_threshold")
    try:
        default = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        default = DEFAULT
    if not math.isfinite(default) or default < 0:
        default = DEFAULT
    result = Thresholds(default=default)
    rows = await db.execute(sqlalchemy.select(models.NotificationThreshold))
    for row in rows.scalars():
        if row.scope == "spool":
            result.spool[int(row.scope_key)] = row.low_weight
        elif row.scope == "filament":
            result.filament[int(row.scope_key)] = row.low_weight
        elif row.scope == "material":
            result.material[row.scope_key] = row.low_weight
    return result
