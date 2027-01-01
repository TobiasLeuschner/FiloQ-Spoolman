"""Sensors: humidity and temperature from Home Assistant or HTTP, read by the server.

See spoolman.sensors.engine for the run and spoolman.sensors.reader for how a value is read.
"""

from datetime import time, timedelta

from scheduler.asyncio.scheduler import Scheduler

from spoolman.sensors import engine

TICK: timedelta = timedelta(seconds=30)


def schedule_tasks(scheduler: Scheduler) -> None:
    """Schedule the sensor runs and the history retention."""
    scheduler.cyclic(TICK, engine.tick)  # type: ignore[arg-type]
    # After the notification (00:45) and workflow (00:50) retention.
    scheduler.daily(time(hour=0, minute=55), engine.daily)  # type: ignore[arg-type]
