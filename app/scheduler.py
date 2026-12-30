"""Scheduled workflows via APScheduler. Run one server process so jobs fire once."""
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import db, runner
from .config import settings

logger = logging.getLogger("tryweex.scheduler")
_scheduler: AsyncIOScheduler | None = None
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]


def normalise_weekdays(field: str) -> str:
    """Standard cron counts Sunday as 0 but APScheduler counts Monday as 0.
    Expand numeric weekdays to names so the schedule means what the user typed."""
    if field.startswith("*") or any(c.isalpha() for c in field):
        return field
    days: set[int] = set()
    for part in field.split(","):
        span, _, step = part.partition("/")
        low, _, high = span.partition("-")
        first = int(low)
        last = int(high) if high else (7 if step else first)
        if not (0 <= first <= last <= 7):
            raise ValueError("Weekday must be between 0 and 7.")
        days.update(d % 7 for d in range(first, last + 1, int(step or 1)))
    return ",".join(DAYS[d] for d in sorted(days))


def build_trigger(config: dict):
    if config.get("mode") == "cron":
        fields = str(config.get("cron", "")).split()
        if len(fields) != 5:
            raise ValueError("Cron needs 5 fields: minute hour day month weekday.")
        minute, hour, day, month, weekday = fields
        return CronTrigger(minute=minute, hour=hour, day=day, month=month,
                           day_of_week=normalise_weekdays(weekday), timezone=settings.timezone)
    minutes = int(config.get("minutes", 0))
    if not 1 <= minutes <= 43_200:
        raise ValueError("Interval must be between 1 and 43200 minutes.")
    return IntervalTrigger(minutes=minutes, timezone=settings.timezone)


async def _fire(workflow_id: str) -> None:
    workflow = db.one("SELECT * FROM workflows WHERE id=? AND enabled=1", (workflow_id,))
    if workflow:
        try:
            runner.launch(runner.create_run(workflow, workflow["trigger_config"].get("input", {}), "schedule"))
        except Exception:
            logger.exception("Scheduled workflow %s could not start", workflow_id)


def sync(workflow_id: str) -> None:
    if not _scheduler:
        return
    if _scheduler.get_job(workflow_id):
        _scheduler.remove_job(workflow_id)
    workflow = db.one("SELECT * FROM workflows WHERE id=?", (workflow_id,))
    if workflow and workflow["enabled"] and workflow["trigger_type"] == "schedule":
        _scheduler.add_job(_fire, build_trigger(workflow["trigger_config"]), args=[workflow_id],
                           id=workflow_id, coalesce=True, max_instances=1, misfire_grace_time=60)


def jobs() -> dict[str, str | None]:
    if not _scheduler:
        return {}
    return {j.id: j.next_run_time.isoformat() if j.next_run_time else None for j in _scheduler.get_jobs()}


def start() -> None:
    global _scheduler
    _scheduler = AsyncIOScheduler(timezone=settings.timezone)
    _scheduler.start()
    for row in db.query("SELECT id FROM workflows WHERE trigger_type='schedule'"):
        try:
            sync(row["id"])
        except Exception:
            logger.exception("Invalid schedule for workflow %s", row["id"])


def stop() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
