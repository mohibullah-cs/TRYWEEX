"""All HTTP API routes."""
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from . import agents, catalog, db, documents, engine, events, llm, runner, scheduler, tools
from .config import settings
from .identity import IDENTITY_PROMPT, identity_reply
from .schemas import AIIn, DecisionIn, RunIn, WorkflowIn
from .security import require_role, require_user, verify_webhook

public = APIRouter()
admin = APIRouter(prefix="/api", dependencies=[Depends(require_user)])
MAX_WEBHOOK_BYTES = 256 * 1024


# ---- public --------------------------------------------------------------
@public.get("/healthz")
async def health():
    db.one("SELECT 1 AS ok")
    return {"status": "ok"}


@public.get("/api/status")
async def status():
    return await llm.connection_status()


@public.post("/hooks/{workflow_id}", status_code=202)
async def webhook(workflow_id: str, request: Request):
    workflow = db.one("SELECT * FROM workflows WHERE id=? AND trigger_type='webhook' AND enabled=1", (workflow_id,))
    if not workflow:
        raise HTTPException(404, "No active webhook at this address.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_WEBHOOK_BYTES:
            raise HTTPException(413, "Payload too large.")
    verify_webhook(workflow_id, workflow["webhook_secret"], request.headers.get("x-tryweex-timestamp", ""),
                   request.headers.get("x-tryweex-signature", ""), bytes(body))
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        payload = {"text": bytes(body).decode("utf-8", "replace")}
    if not isinstance(payload, dict):
        payload = {"data": payload}
    run_id = runner.create_run(workflow, payload, "webhook")
    runner.launch(run_id)
    return {"run_id": run_id}


# ---- workflows -----------------------------------------------------------
def _workflow(workflow_id: str) -> dict:
    row = db.one("SELECT * FROM workflows WHERE id=?", (workflow_id,))
    if not row:
        raise HTTPException(404, "Workflow not found.")
    return row


def _public_workflow(row: dict) -> dict:
    data = {k: v for k, v in row.items() if k != "webhook_secret"}
    data["enabled"] = bool(row["enabled"])
    data["missing_setup"] = engine.missing_setup(data["definition"])
    return data


SNAPSHOT = ("name", "description", "definition", "trigger_type", "trigger_config", "enabled")


def _snapshot(old: dict, actor: str, new: dict) -> None:
    """Keep the previous state whenever a save actually changes something."""
    before = {k: old[k] for k in SNAPSHOT}
    if any(before[k] != new.get(k) for k in SNAPSHOT):
        db.insert("workflow_versions", {"workflow_id": old["id"], "snapshot": before, "actor": actor,
                                        "created_at": db.now()})
        db.execute("DELETE FROM workflow_versions WHERE workflow_id=? AND id NOT IN (SELECT id FROM "
                   "workflow_versions WHERE workflow_id=? ORDER BY id DESC LIMIT 30)", (old["id"], old["id"]))


def _save(data: WorkflowIn, workflow_id: str | None = None, actor: str = "system") -> dict:
    values = data.model_dump(exclude_none=True)
    try:
        engine.validate_definition(values["definition"])
        if data.trigger_type == "schedule":
            scheduler.build_trigger(values["trigger_config"])
    except (engine.WorkflowError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    values["enabled"] = int(values["enabled"])
    values["updated_at"] = db.now()
    if workflow_id:
        _snapshot(_workflow(workflow_id), actor, values)
        db.update("workflows", workflow_id, values)
    else:
        workflow_id = db.new_id()
        db.insert("workflows", {**values, "id": workflow_id, "created_at": db.now(),
                                "webhook_secret": secrets.token_hex(32)})
    scheduler.sync(workflow_id)
    return _public_workflow(_workflow(workflow_id))


@admin.get("/session")
async def session():
    return {"ok": True}


@admin.get("/node-types")
async def node_types():
    return engine.NODE_TYPES


@admin.get("/templates")
async def template_list():
    counts = {r["template_id"]: r["n"] for r in db.query(
        "SELECT template_id, COUNT(*) n FROM workflows WHERE template_id IS NOT NULL GROUP BY template_id")}
    return [{**t, "installed": counts.get(t["id"], 0)} for t in catalog.templates()]


@admin.post("/templates/{template_id}/install", status_code=201)
async def install_template(template_id: str, request: Request):
    template = next((t for t in catalog.templates() if t["id"] == template_id), None)
    if not template:
        raise HTTPException(404, "Template not found.")
    saved = _save(WorkflowIn(name=template["name"], description=template["description"],
                             definition=template["definition"]))
    db.update("workflows", saved["id"], {"template_id": template_id})
    events.audit(request.state.user["name"], "installed template", template["name"])
    return {**saved, "template_id": template_id}


@admin.post("/workflows/{workflow_id}/duplicate", status_code=201)
async def duplicate_workflow(workflow_id: str, request: Request):
    source = _workflow(workflow_id)
    # The copy gets its own webhook secret and starts switched off, so nothing fires twice.
    saved = _save(WorkflowIn(name=f"{source['name'][:72]} (copy)", description=source["description"],
                             definition=source["definition"], trigger_type=source["trigger_type"],
                             trigger_config=source["trigger_config"] or {}, enabled=False))
    events.audit(request.state.user["name"], "duplicated workflow", source["name"])
    return saved


@admin.get("/workflows/{workflow_id}/versions")
async def versions(workflow_id: str):
    _workflow(workflow_id)
    return db.query("SELECT id, snapshot, actor, created_at FROM workflow_versions WHERE workflow_id=? "
                    "ORDER BY id DESC", (workflow_id,))


@admin.post("/workflows/{workflow_id}/versions/{version_id}/restore")
async def restore(workflow_id: str, version_id: str, request: Request):
    row = db.one("SELECT snapshot FROM workflow_versions WHERE id=? AND workflow_id=?", (version_id, workflow_id))
    if not row:
        raise HTTPException(404, "Version not found.")
    data = row["snapshot"]
    data = {**data, "enabled": bool(data["enabled"]), "trigger_config": data["trigger_config"] or {}}
    saved = _save(WorkflowIn.model_validate(data), workflow_id, request.state.user["name"])
    events.audit(request.state.user["name"], "restored workflow version", saved["name"])
    return saved


@admin.get("/workflows")
async def list_workflows():
    jobs = scheduler.jobs()
    return [{**_public_workflow(w), "next_run": jobs.get(w["id"])}
            for w in db.query("SELECT * FROM workflows ORDER BY updated_at DESC")]


@admin.post("/workflows", status_code=201)
async def create_workflow(data: WorkflowIn, request: Request):
    saved = _save(data)
    events.audit(request.state.user["name"], "created workflow", data.name)
    return saved


@admin.get("/workflows/{workflow_id}")
async def get_workflow(workflow_id: str):
    return _public_workflow(_workflow(workflow_id))


@admin.put("/workflows/{workflow_id}")
async def update_workflow(workflow_id: str, data: WorkflowIn, request: Request):
    saved = _save(data, workflow_id, request.state.user["name"])
    events.audit(request.state.user["name"], "updated workflow", data.name)
    return saved


@admin.delete("/workflows/{workflow_id}")
async def delete_workflow(workflow_id: str, request: Request):
    events.audit(request.state.user["name"], "deleted workflow", _workflow(workflow_id)["name"])
    # Nothing from a deleted workflow may still be approved later.
    waiting = db.query("SELECT id FROM runs WHERE workflow_id=? AND status='waiting_approval'", (workflow_id,))
    for run in waiting:
        db.execute("UPDATE approvals SET status='rejected', decided_at=? WHERE run_id=? AND status='pending'",
                   (db.now(), run["id"]))
        runner.finish(run["id"], "rejected")
    db.execute("DELETE FROM workflows WHERE id=?", (workflow_id,))
    scheduler.sync(workflow_id)
    return {"deleted": True}


@admin.post("/workflows/{workflow_id}/run", status_code=202)
async def run_workflow(workflow_id: str, data: RunIn, request: Request):
    workflow = _workflow(workflow_id)
    events.audit(request.state.user["name"], "test ran workflow" if data.dry_run else "ran workflow", workflow["name"])
    run_id = runner.create_run(workflow, data.input, "test" if data.dry_run else "manual", data.dry_run)
    runner.launch(run_id)
    return {"run_id": run_id}


def _webhook_info(request: Request, workflow: dict) -> dict:
    base = settings.public_base_url or str(request.base_url).rstrip("/")
    return {"url": f"{base}/hooks/{workflow['id']}", "secret": workflow["webhook_secret"]}


@admin.get("/workflows/{workflow_id}/webhook")
async def webhook_info(workflow_id: str, request: Request):
    require_role(request)
    return _webhook_info(request, _workflow(workflow_id))


@admin.post("/workflows/{workflow_id}/webhook/rotate")
async def rotate_secret(workflow_id: str, request: Request):
    require_role(request)
    _workflow(workflow_id)
    db.update("workflows", workflow_id, {"webhook_secret": secrets.token_hex(32)})
    return _webhook_info(request, _workflow(workflow_id))


# ---- runs and approvals --------------------------------------------------
RUN_COLUMNS = "id, workflow_id, workflow_name, trigger, status, error, started_at, finished_at, dry_run"


@admin.get("/runs")
async def list_runs(status: str = "", limit: int = 100):
    limit = max(1, min(limit, 200))
    where, params = ("WHERE status=?", (status,)) if status else ("", ())
    return db.query(f"SELECT {RUN_COLUMNS} FROM runs {where} ORDER BY started_at DESC, rowid DESC LIMIT ?",
                    (*params, limit))


@admin.get("/runs/{run_id}")
async def get_run(run_id: str):
    run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not run:
        raise HTTPException(404, "Run not found.")
    return {**run,
            "steps": db.query("SELECT * FROM steps WHERE run_id=? ORDER BY id", (run_id,)),
            "logs": db.query("SELECT level, message, created_at FROM logs WHERE run_id=? ORDER BY id", (run_id,))}


@admin.post("/runs/{run_id}/retry", status_code=202)
async def retry_run(run_id: str):
    old = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not old:
        raise HTTPException(404, "Run not found.")
    new_run = runner.create_run(_workflow(old["workflow_id"]), old["input"],
                                "test" if old["dry_run"] else "retry", bool(old["dry_run"]))
    runner.launch(new_run)
    return {"run_id": new_run}


@admin.get("/approvals")
async def approvals():
    flows = db.query("SELECT a.*, r.workflow_name FROM approvals a JOIN runs r ON r.id=a.run_id "
                     "WHERE a.status='pending' ORDER BY a.created_at")
    return flows + agents.pending_approvals()


@admin.post("/approvals/{approval_id}")
async def decide(approval_id: str, data: DecisionIn, request: Request):
    require_role(request, "member")
    try:
        if approval_id.startswith("a_"):
            result = {"agent_run_id": agents.decide(approval_id, data.approve, data.note)}
        else:
            result = {"run_id": runner.decide(approval_id, data.approve, data.note)}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    events.audit(request.state.user["name"], "approved" if data.approve else "rejected", approval_id)
    return result


# ---- statistics ----------------------------------------------------------
@admin.get("/stats")
async def stats():
    today = datetime.now(timezone.utc).date()
    days = [(today - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    daily = {d: {"date": d, "succeeded": 0, "failed": 0, "other": 0} for d in days}
    for row in db.query("SELECT substr(started_at,1,10) AS day, status, COUNT(*) AS n FROM runs "
                        "WHERE started_at >= ? AND dry_run=0 GROUP BY day, status", (days[0],)):
        if row["day"] in daily:
            key = row["status"] if row["status"] in ("succeeded", "failed") else "other"
            daily[row["day"]][key] += row["n"]
    counts = {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) AS n FROM runs WHERE dry_run=0 GROUP BY status")}
    done = counts.get("succeeded", 0) + counts.get("failed", 0)
    workflows = db.one("SELECT COUNT(*) AS total, COALESCE(SUM(enabled),0) AS active FROM workflows")
    return {
        "workflows": workflows, "runs": sum(counts.values()), "by_status": counts,
        "success_rate": round(100 * counts.get("succeeded", 0) / done, 1) if done else None,
        "pending_approvals": db.one("SELECT (SELECT COUNT(*) FROM approvals WHERE status='pending') + "
                                    "(SELECT COUNT(*) FROM agent_approvals WHERE status='pending') AS n")["n"],
        "daily": list(daily.values()),
    }


@admin.get("/monitoring")
async def monitoring():
    health = db.query(
        "SELECT workflow_id, workflow_name, COUNT(*) AS runs, "
        "SUM(status='succeeded') AS succeeded, SUM(status='failed') AS failed, "
        "ROUND(AVG((julianday(finished_at)-julianday(started_at))*86400),1) AS avg_seconds "
        "FROM runs WHERE dry_run=0 GROUP BY workflow_id ORDER BY MAX(started_at) DESC LIMIT 30")
    names = {w["id"]: w["name"] for w in db.query("SELECT id, name FROM workflows")}
    return {
        "active": db.query(f"SELECT {RUN_COLUMNS}, current_node FROM runs "
                           "WHERE status IN ('queued','running','waiting_approval') ORDER BY started_at DESC"),
        "health": health,
        "errors": db.query("SELECT l.run_id, l.message, l.created_at, r.workflow_name FROM logs l "
                           "JOIN runs r ON r.id=l.run_id WHERE l.level='error' ORDER BY l.id DESC LIMIT 15"),
        "schedules": [{"workflow_id": k, "name": names.get(k, k), "next_run": v}
                      for k, v in scheduler.jobs().items()],
    }


# ---- AI workspace --------------------------------------------------------
@admin.post("/ai")
async def ai(data: AIIn):
    try:
        if data.task == "assistant":
            reply = identity_reply(data.text) or await llm.complete(
                "You are the TRYWEEX assistant. Help the user plan and understand automations. "
                + IDENTITY_PROMPT, data.text)
            return {"text": reply}
        fields = {"labels": data.labels, "fields": data.fields, "instruction": data.instruction}
        params = {"text": data.text, "task": data.text, **fields}
        return await engine.perform(data.task, params)
    except (llm.LLMError, tools.ToolError) as exc:
        raise HTTPException(502, str(exc)) from exc
    except engine.WorkflowError as exc:
        raise HTTPException(422, str(exc)) from exc


@admin.post("/documents")
async def upload(file: UploadFile = File(...)):
    data = await file.read(documents.MAX_BYTES + 1)
    try:
        text, truncated = documents.extract_text(file.filename or "", data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"filename": file.filename, "text": text, "truncated": truncated}


# ---- configuration -------------------------------------------------------
@admin.get("/config")
async def config(request: Request):
    """Non-secret configuration only: secrets are reported as set or not set."""
    require_role(request)
    return {
        "model": settings.llm_model, "base_url": settings.llm_base_url,
        "api_key_set": bool(settings.llm_api_key), "admin_token_set": bool(settings.admin_token),
        "timezone": settings.timezone,
        "allowed_hosts": settings.allowed_hosts, "allowed_origins": settings.allowed_origins,
        "agent_allowed_hosts": settings.agent_allowed_hosts,
    }


@admin.post("/status/check")
async def check_status(request: Request):
    require_role(request)
    return await llm.connection_status(force=True)
