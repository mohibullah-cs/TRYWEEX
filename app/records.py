"""CRM, support and project records: one declarative schema, Pydantic validation, CRUD."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from . import db, events


def _f(key, label, kind="text", options=None, ref=None, required=False, default=None):
    return {"key": key, "label": label, "kind": kind, "options": options, "ref": ref,
            "required": required, "default": default if default is not None else (options[0] if options else None)}


ENTITIES: dict[str, dict] = {
    "contacts": {"label": "Contact", "title": "name", "event": "contact.created", "fields": [
        _f("name", "Name", required=True), _f("email", "Email"), _f("phone", "Phone"), _f("company", "Company"),
        _f("status", "Status", "select", ["lead", "prospect", "customer", "inactive"]), _f("notes", "Notes", "textarea")]},
    "deals": {"label": "Deal", "title": "title", "fields": [
        _f("title", "Title", required=True), _f("contact_id", "Contact", "ref", ref="contacts"),
        _f("value", "Value", "number", default=0),
        _f("stage", "Stage", "select", ["new", "qualified", "proposal", "won", "lost"]), _f("notes", "Notes", "textarea")]},
    "tickets": {"label": "Ticket", "title": "subject", "event": "ticket.created", "fields": [
        _f("subject", "Subject", required=True), _f("contact_id", "Contact", "ref", ref="contacts"),
        _f("requester_email", "Requester email"),
        _f("priority", "Priority", "select", ["low", "medium", "high", "urgent"], default="medium"),
        _f("status", "Status", "select", ["open", "pending", "resolved", "closed"]),
        _f("description", "Description", "textarea")]},
    "projects": {"label": "Project", "title": "name", "fields": [
        _f("name", "Name", required=True), _f("status", "Status", "select", ["active", "on_hold", "done"]),
        _f("description", "Description", "textarea")]},
    "tasks": {"label": "Task", "title": "title", "event": "task.created", "fields": [
        _f("title", "Title", required=True), _f("project_id", "Project", "ref", ref="projects"),
        _f("status", "Status", "select", ["todo", "in_progress", "done"]),
        _f("priority", "Priority", "select", ["low", "medium", "high"], default="medium"),
        _f("assignee", "Assignee"), _f("due_date", "Due date", "date"), _f("description", "Description", "textarea")]},
}


def _model(entity: str) -> type[BaseModel]:
    fields = {}
    for f in ENTITIES[entity]["fields"]:
        key, kind = f["key"], f["kind"]
        if kind == "select":
            fields[key] = (Literal[tuple(f["options"])], f["default"])
        elif kind == "number":
            fields[key] = (float, Field(f["default"], ge=0, le=1e12))
        elif kind == "date":
            fields[key] = (date | None, None)
        elif f["required"]:
            fields[key] = (str, Field(..., min_length=1, max_length=200))
        else:
            fields[key] = (str | None, Field(None, max_length=5000))
    return create_model(f"{entity}_model", __config__=ConfigDict(extra="forbid"), **fields)


MODELS = {name: _model(name) for name in ENTITIES}


def _clean(entity: str, data: dict) -> dict:
    data = {k: (None if v == "" else v) for k, v in data.items()}
    # Blank select and number inputs fall back to their defaults.
    for f in ENTITIES[entity]["fields"]:
        if f["kind"] in ("select", "number") and data.get(f["key"], 0) is None:
            del data[f["key"]]
    try:
        values = MODELS[entity].model_validate(data).model_dump(mode="json")
    except ValidationError as exc:
        raise ValueError("; ".join(f"{e['loc'][0]}: {e['msg']}" for e in exc.errors())) from exc
    for f in ENTITIES[entity]["fields"]:
        ref = values.get(f["key"])
        if f["kind"] == "ref" and ref and not db.one(f"SELECT id FROM {f['ref']} WHERE id=?", (ref,)):
            raise ValueError(f"{f['label']} does not exist.")
    return values


def get(entity: str, record_id: str) -> dict:
    row = db.one(f"SELECT * FROM {entity} WHERE id=?", (record_id,))
    if not row:
        raise LookupError(f"{ENTITIES[entity]['label']} not found.")
    return row


def listing(entity: str, q: str = "", limit: int = 500) -> list[dict]:
    spec = ENTITIES[entity]
    where, params = "", ()
    if q:
        cols = [f["key"] for f in spec["fields"] if f["kind"] in ("text", "textarea")]
        where = "WHERE " + " OR ".join(f"{c} LIKE ?" for c in cols)
        params = (f"%{q}%",) * len(cols)
    return db.query(f"SELECT * FROM {entity} {where} ORDER BY updated_at DESC LIMIT ?", (*params, limit))


def create(entity: str, data: dict, actor: str | None = None) -> dict:
    """`actor` is set for user actions; only those are audited and fire event triggers."""
    values = _clean(entity, data)
    stamp = db.now()
    record_id = db.new_id()
    db.insert(entity, {**values, "id": record_id, "created_at": stamp, "updated_at": stamp})
    record = get(entity, record_id)
    spec = ENTITIES[entity]
    if values.get("priority") == "urgent":
        events.notify(f"Urgent ticket: {values['subject']}", "#support")
    if actor:
        events.audit(actor, f"created {spec['label'].lower()}", values[spec["title"]])
        if spec.get("event"):
            events.fire(spec["event"], record)
    return record


def update(entity: str, record_id: str, data: dict, actor: str) -> dict:
    old = get(entity, record_id)
    keys = {f["key"] for f in ENTITIES[entity]["fields"]}
    unknown = set(data) - keys
    if unknown:
        raise ValueError(f"Unknown field: {', '.join(sorted(unknown))}")
    values = _clean(entity, {**{k: old[k] for k in keys}, **data})
    db.update(entity, record_id, {**values, "updated_at": db.now()})
    events.audit(actor, f"updated {ENTITIES[entity]['label'].lower()}", values[ENTITIES[entity]["title"]])
    return get(entity, record_id)


def delete(entity: str, record_id: str, actor: str) -> None:
    row = get(entity, record_id)
    db.execute(f"DELETE FROM {entity} WHERE id=?", (record_id,))
    events.audit(actor, f"deleted {ENTITIES[entity]['label'].lower()}", row[ENTITIES[entity]["title"]])
