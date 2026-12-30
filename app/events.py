"""Activity log, notifications and event triggers."""
import logging

from . import db

logger = logging.getLogger("tryweex.events")
EVENTS = ("ticket.created", "contact.created", "task.created")


def audit(actor: str, action: str, target: str) -> None:
    db.insert("activity", {"actor": actor, "action": action, "target": target[:200], "created_at": db.now()})


def notify(title: str, link: str) -> None:
    db.insert("notifications", {"title": title[:200], "link": link, "created_at": db.now()})


def fire(event: str, record: dict) -> None:
    """Start workflows subscribed to an event. Only user actions fire events, never
    workflow steps, so a workflow cannot trigger itself in a loop."""
    from . import runner
    for workflow in db.query("SELECT * FROM workflows WHERE trigger_type='event' AND enabled=1"):
        if workflow["trigger_config"].get("event") != event:
            continue
        text = "\n".join(str(record[k]) for k in ("subject", "title", "name", "description", "email") if record.get(k))
        try:
            runner.launch(runner.create_run(workflow, {**record, "text": text}, "event"))
        except Exception:
            logger.exception("Event trigger failed for workflow %s", workflow["id"])
