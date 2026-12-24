"""Workflows: automations the server runs when something happens, on a schedule, or by hand.

The pieces, in the order a change flows through them:

* capture -- records what changed, in the same transaction as the change (an outbox).
* triggers -- tells which workflows an event fires.
* dispatcher -- records one run per workflow and event and runs them, safe against
  duplicates and loops.
* executor -- runs the steps; store -- the reads and writes steps make, real or simulated.
* schedule -- time triggers. definition, catalog, expressions, conditions, variables -- the
  format, the building blocks, the template language and the data steps see.
"""

from __future__ import annotations

from datetime import time

from scheduler.asyncio.scheduler import Scheduler

from spoolman.workflows import capture, dispatcher


def schedule_tasks(scheduler: Scheduler) -> None:
    """Run the dispatcher every few seconds and apply the retention at night."""
    capture.install()
    scheduler.cyclic(dispatcher.TICK, dispatcher.tick)  # type: ignore[arg-type]
    scheduler.daily(time(hour=0, minute=50), dispatcher.daily)  # type: ignore[arg-type]
