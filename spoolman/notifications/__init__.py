"""The notification center. See spoolman.notifications.engine for how it works."""

from datetime import time, timedelta

from scheduler.asyncio.scheduler import Scheduler

from spoolman.notifications import engine

TICK: timedelta = timedelta(seconds=20)


def schedule_tasks(scheduler: Scheduler) -> None:
    """Schedule evaluation and delivery, digests and retention."""
    scheduler.cyclic(TICK, engine.tick)  # type: ignore[arg-type]
    scheduler.hourly(time(minute=0, second=30), engine.hourly)  # type: ignore[arg-type]
    # After the audit log pruning (00:30) and the nightly backup (00:00).
    scheduler.daily(time(hour=0, minute=45), engine.daily)  # type: ignore[arg-type]
