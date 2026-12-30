"""Executes workflow runs as LangGraph graphs with retries, approvals and persistence."""
import asyncio
import json
import logging
import time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import db, engine, events, tools

logger = logging.getLogger("tryweex.runner")
RETRY_DELAY = 1.0
_tasks: set[asyncio.Task] = set()
_slots: asyncio.Semaphore | None = None
# Repeating these could duplicate a real-world effect, so they never auto-retry.
NO_RETRY = {"send_email", "slack_message", "discord_message", "gmail_send", "calendar_event",
            "create_task", "create_ticket"}


class State(TypedDict):
    context: dict
    goto: str


def create_run(workflow: dict, payload: dict, trigger: str, dry_run: bool = False) -> str:
    engine.validate_definition(workflow["definition"])
    run_id = db.new_id()
    db.insert("runs", {
        "id": run_id, "workflow_id": workflow["id"], "workflow_name": workflow["name"],
        "trigger": trigger, "status": "queued", "input": payload,
        "state": {"input": payload, "steps": {}}, "definition": workflow["definition"],
        "current_node": workflow["definition"]["start"], "started_at": db.now(), "dry_run": int(dry_run)})
    db.log(run_id, f"Run created by {trigger} trigger.")
    return run_id


def launch(run_id: str, approved: dict | None = None) -> None:
    task = asyncio.get_running_loop().create_task(execute(run_id, approved))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def finish(run_id: str, status: str, error: str | None = None) -> None:
    db.update("runs", run_id, {"status": status, "error": error, "finished_at": db.now()})
    db.log(run_id, error or f"Run {status}.", "error" if status == "failed" else "info")
    if status == "failed" and not db.one("SELECT dry_run FROM runs WHERE id=?", (run_id,))["dry_run"]:
        events.notify("A workflow run failed", f"#run/{run_id}")


def _record(run_id, node, status, attempts, started, output=None, error=None):
    db.insert("steps", {
        "run_id": run_id, "node_id": node["id"], "node_type": node["type"],
        "name": node.get("name") or engine.NODE_TYPES[node["type"]]["label"], "status": status,
        "attempts": attempts, "output": output, "error": error,
        "duration_ms": int((time.monotonic() - started) * 1000), "created_at": db.now()})


def _request_approval(run_id: str, node: dict, action: dict) -> None:
    db.insert("approvals", {"id": db.new_id(), "run_id": run_id, "node_id": node["id"],
                            "action": action, "status": "pending", "created_at": db.now()})
    db.update("runs", run_id, {"status": "waiting_approval", "current_node": node["id"]})
    db.log(run_id, f"Paused at {node['id']} until a person approves.", "warning")
    events.notify("A workflow is waiting for your approval", "#approvals")


def _node_function(run_id: str, node: dict, approved: dict | None, dry_run: bool):
    async def step(state: State) -> dict:
        context, started = state["context"], time.monotonic()
        db.update("runs", run_id, {"current_node": node["id"]})
        granted = approved if approved and approved["node_id"] == node["id"] else None
        kind, attempts = node["type"], 0
        try:
            if kind == "condition":
                attempts = 1
                p = engine.prepare(node, context)
                result = engine.evaluate(p["left"], p["op"], p["right"])
                output, goto = {"result": result}, node.get("on_true" if result else "on_false")
            else:
                params = granted["action"]["params"] if granted else engine.prepare(node, context)
                skip = dry_run and (kind in engine.SIDE_EFFECTS or kind in ("approval", "delay"))
                # Fail before asking anyone to approve a message that could not be sent.
                if not skip and (problem := engine.setup_problem(kind)):
                    raise tools.ToolError(problem)
                if (kind == "approval" or engine.is_sensitive(node)) and not granted and not skip:
                    _request_approval(run_id, node, {"type": kind, "params": params})
                    return {"goto": END}
                goto = node.get("next")
                if skip:  # test run: show what would happen, do nothing
                    attempts = 1
                    output = {"simulated": True, "would_run": params, "text": "(test run)", "status": 0,
                              "body": "(test run)", "id": "(test run)"}
                elif kind == "approval":
                    attempts, output = 1, {"approved": True, "note": granted["note"]}
                else:
                    method = params.get("method", "GET").upper()
                    repeatable = kind not in NO_RETRY and (kind != "http_request" or method == "GET")
                    limit = 1 + (min(int(node.get("retries", 2)), 5) if repeatable else 0)
                    while True:
                        attempts += 1
                        try:
                            output = await engine.perform(kind, params)
                            break
                        except Exception as exc:
                            if attempts >= limit or not getattr(exc, "retryable", False):
                                raise
                            db.log(run_id, f"{node['id']} attempt {attempts} failed: {exc} Retrying.", "warning")
                            await asyncio.sleep(RETRY_DELAY * 2 ** (attempts - 1))
        except Exception as exc:
            known = isinstance(getattr(exc, "retryable", None), bool)
            message = str(exc) if known else f"Unexpected {type(exc).__name__}; see server logs."
            if not known:
                logger.exception("Step %s of run %s crashed", node["id"], run_id)
            _record(run_id, node, "failed", max(attempts, 1), started, error=message)
            finish(run_id, "failed", f"{node['id']}: {message}")
            return {"goto": END}
        context = {**context, "steps": {**context["steps"], node["id"]: output}}
        _record(run_id, node, "succeeded", attempts, started, output=output)
        db.update("runs", run_id, {"state": context})
        db.log(run_id, f"{node['id']} succeeded.")
        return {"context": context, "goto": goto or END}

    return step


def build_graph(run_id: str, definition: dict, entry: str, approved: dict | None, dry_run: bool = False):
    graph = StateGraph(State)
    names = {n["id"]: f"node_{n['id']}" for n in definition["nodes"]}
    routes = {**{node_id: name for node_id, name in names.items()}, END: END}
    for node in definition["nodes"]:
        graph.add_node(names[node["id"]], _node_function(run_id, node, approved, dry_run))
        graph.add_conditional_edges(names[node["id"]], lambda s: s["goto"], routes)
    graph.add_edge(START, names[entry])
    return graph.compile()


async def execute(run_id: str, approved: dict | None = None) -> None:
    global _slots
    _slots = _slots or asyncio.Semaphore(4)
    async with _slots:
        run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
        if not run or run["status"] not in ("queued", "running"):
            return
        db.update("runs", run_id, {"status": "running"})
        try:
            graph = build_graph(run_id, run["definition"], run["current_node"], approved, bool(run["dry_run"]))
            await graph.ainvoke({"context": run["state"], "goto": ""},
                                {"recursion_limit": len(run["definition"]["nodes"]) + 10})
        except Exception:
            logger.exception("Run %s crashed", run_id)
            finish(run_id, "failed", "The run stopped unexpectedly; see server logs.")
            return
        if db.one("SELECT status FROM runs WHERE id=?", (run_id,))["status"] == "running":
            finish(run_id, "succeeded")


def decide(approval_id: str, approve: bool, note: str) -> str:
    """Record a decision exactly once, then resume or stop the run."""
    approval = db.one("SELECT * FROM approvals WHERE id=?", (approval_id,))
    if not approval:
        raise LookupError("Approval not found.")
    status = "approved" if approve else "rejected"
    changed = db.execute("UPDATE approvals SET status=?, note=?, decided_at=? WHERE id=? AND status='pending'",
                         (status, note, db.now(), approval_id))
    if not changed:
        raise ValueError("This approval was already decided.")
    run_id = approval["run_id"]
    db.log(run_id, f"Step {approval['node_id']} {status}." + (f" Note: {note}" if note else ""))
    if approve:
        db.update("runs", run_id, {"status": "running"})
        launch(run_id, {"node_id": approval["node_id"], "action": approval["action"], "note": note})
    else:
        finish(run_id, "rejected")
    return run_id


def recover_interrupted() -> None:
    for run in db.query("SELECT id FROM runs WHERE status IN ('queued','running')"):
        finish(run["id"], "failed", "Interrupted by a server restart. Use Run again.")
