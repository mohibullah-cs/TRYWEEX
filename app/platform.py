"""Routes for accounts, records, support, knowledge, conversations, agents, analytics and integrations."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from . import agents, db, events, integrations, knowledge, llm, records, security, tools, totp
from .config import settings
from .identity import IDENTITY_PROMPT, identity_reply

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(security.require_user)])


def _text(payload: dict, key: str, limit: int = 4000, required: bool = True) -> str:
    value = payload.get(key, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise HTTPException(422, f"{key}: provide text of at most {limit} characters.")
    return value.strip()


def _call(fn, *args):
    try:
        return fn(*args)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def _remote(awaitable):
    try:
        return await awaitable
    except (llm.LLMError, tools.ToolError) as exc:
        raise HTTPException(502, str(exc)) from exc


# ---- accounts ------------------------------------------------------------
@public.post("/api/auth/login")
async def login(payload: dict):
    result = security.login(_text(payload, "email", 200), _text(payload, "password", 200),
                            _text(payload, "code", 12, required=False))
    events.audit(result["name"], "signed in", payload["email"])
    return result


@router.post("/auth/logout")
async def logout(request: Request):
    security.logout(security.bearer(request))
    return {"ok": True}


@router.get("/me")
async def me(request: Request):
    return request.state.user


@router.get("/users")
async def users(request: Request):
    security.require_role(request)
    return db.query("SELECT id, email, name, role, active, created_at FROM users ORDER BY created_at")


@router.post("/users", status_code=201)
async def add_user(payload: dict, request: Request):
    actor = security.require_role(request)
    email, name = _text(payload, "email", 200).lower(), _text(payload, "name", 80)
    password, role = payload.get("password", ""), payload.get("role")
    if "@" not in email or role not in security.ROLES or not isinstance(password, str) or not 10 <= len(password) <= 200:
        raise HTTPException(422, "Give a valid email, a role, and a password of at least 10 characters.")
    if db.one("SELECT id FROM users WHERE email=?", (email,)):
        raise HTTPException(409, "That email already has an account.")
    db.insert("users", {"id": db.new_id(), "email": email, "name": name, "role": role,
                        "password_hash": security.hash_password(password), "created_at": db.now()})
    events.audit(actor["name"], "added user", email)
    return {"ok": True}


@router.delete("/users/{user_id}")
async def remove_user(user_id: str, request: Request):
    actor = security.require_role(request)
    if actor["id"] == user_id:
        raise HTTPException(409, "You cannot remove your own account.")
    db.execute("DELETE FROM users WHERE id=?", (user_id,))
    events.audit(actor["name"], "removed user", user_id)
    return {"ok": True}


def _new_password(payload: dict, key: str) -> str:
    value = payload.get(key, "")
    if not isinstance(value, str) or not 10 <= len(value) <= 200:
        raise HTTPException(422, "The new password needs at least 10 characters.")
    return value


def _account(request: Request, payload: dict | None = None) -> dict:
    """The signed-in user's own row. With a payload, also re-check the current password."""
    user = db.one("SELECT * FROM users WHERE id=?", (request.state.user["id"],))
    if not user:
        raise HTTPException(409, "The access token has no account. Sign in with email and password.")
    if payload is not None and not security.check_password(_text(payload, "current", 200), user["password_hash"]):
        raise HTTPException(403, "Current password is wrong.")
    return user


@router.post("/account/password")
async def change_password(payload: dict, request: Request):
    user = _account(request, payload)
    db.update("users", user["id"], {"password_hash": security.hash_password(_new_password(payload, "new"))})
    db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
               (user["id"], security._hash(security.bearer(request))))
    events.audit(user["name"], "changed their password", user["email"])
    return {"ok": True}


@router.post("/account/2fa/setup")
async def two_factor_setup(payload: dict, request: Request):
    user = _account(request, payload)
    if user["totp_secret"]:
        raise HTTPException(409, "Two-step sign-in is already on.")
    secret = totp.new_secret()
    db.update("users", user["id"], {"totp_pending": security.seal(secret)})
    return {"secret": secret, "uri": totp.uri(secret, user["email"])}


@router.post("/account/2fa/enable")
async def two_factor_enable(payload: dict, request: Request):
    user = _account(request)
    if not user["totp_pending"] or not security.use_code(user, _text(payload, "code", 12), "totp_pending"):
        raise HTTPException(422, "That code is wrong. Check your phone's clock and try the next code.")
    db.update("users", user["id"], {"totp_secret": user["totp_pending"], "totp_pending": None})
    events.audit(user["name"], "turned on two-step sign-in", user["email"])
    return {"ok": True}


@router.post("/account/2fa/disable")
async def two_factor_disable(payload: dict, request: Request):
    user = _account(request, payload)
    if not user["totp_secret"] or not security.use_code(user, _text(payload, "code", 12)):
        raise HTTPException(422, "That code is wrong or already used.")
    db.update("users", user["id"], {"totp_secret": None, "totp_step": 0})
    events.audit(user["name"], "turned off two-step sign-in", user["email"])
    return {"ok": True}


@router.post("/users/{user_id}/reset")
async def reset_user(user_id: str, payload: dict, request: Request):
    """Account recovery: an administrator sets a new password and clears two-step sign-in."""
    actor = security.require_role(request)
    user = db.one("SELECT email FROM users WHERE id=?", (user_id,))
    if not user:
        raise HTTPException(404, "User not found.")
    db.update("users", user_id, {"password_hash": security.hash_password(_new_password(payload, "password")),
                                 "totp_secret": None, "totp_pending": None, "totp_step": 0})
    db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    events.audit(actor["name"], "reset the sign-in of", user["email"])
    return {"ok": True}


# ---- records -------------------------------------------------------------
def _entity(name: str) -> str:
    if name not in records.ENTITIES:
        raise HTTPException(404, "Unknown record type.")
    return name


@router.get("/schema")
async def schema():
    return records.ENTITIES


@router.get("/r/{entity}")
async def list_records(entity: str, q: str = ""):
    return records.listing(_entity(entity), q[:100])


@router.post("/r/{entity}", status_code=201)
async def create_record(entity: str, payload: dict, request: Request):
    return _call(records.create, _entity(entity), payload, request.state.user["name"])


@router.put("/r/{entity}/{record_id}")
async def update_record(entity: str, record_id: str, payload: dict, request: Request):
    return _call(records.update, _entity(entity), record_id, payload, request.state.user["name"])


@router.delete("/r/{entity}/{record_id}")
async def delete_record(entity: str, record_id: str, request: Request):
    _call(records.delete, _entity(entity), record_id, request.state.user["name"])
    return {"deleted": True}


# ---- support -------------------------------------------------------------
@router.get("/tickets/{ticket_id}/thread")
async def thread(ticket_id: str):
    ticket = _call(records.get, "tickets", ticket_id)
    contact = ticket["contact_id"] and db.one("SELECT name, email FROM contacts WHERE id=?", (ticket["contact_id"],))
    return {"ticket": ticket, "contact": contact,
            "messages": db.query("SELECT * FROM ticket_messages WHERE ticket_id=? ORDER BY id", (ticket_id,))}


@router.post("/tickets/{ticket_id}/messages", status_code=201)
async def add_message(ticket_id: str, payload: dict, request: Request):
    data = await thread(ticket_id)
    body, kind = _text(payload, "body", 5000), payload.get("kind", "note")
    if kind not in ("note", "reply", "customer"):
        raise HTTPException(422, "Unknown message type.")
    actor = request.state.user["name"]
    if kind == "reply":  # only recorded as a reply if it was really delivered
        to = data["ticket"]["requester_email"] or (data["contact"] or {}).get("email")
        if not to:
            raise HTTPException(422, "This ticket has no email address.")
        await _remote(integrations.deliver_email(to, f"Re: {data['ticket']['subject']}", body))
    db.insert("ticket_messages", {"ticket_id": ticket_id, "author": actor, "kind": kind, "body": body,
                                  "created_at": db.now()})
    events.audit(actor, "added ticket " + kind, data["ticket"]["subject"])
    return {"ok": True}


@router.post("/tickets/{ticket_id}/draft")
async def draft(ticket_id: str):
    data = await thread(ticket_id)
    ticket = data["ticket"]
    question = f"{ticket['subject']}\n{ticket['description'] or ''}"
    history = "\n".join(f"{m['kind']}: {m['body']}" for m in data["messages"][-10:])
    hits = knowledge.search(question)
    text = await _remote(llm.complete(
        "Draft a short, friendly support reply for a human to review. Use only facts in the sources; "
        f"if they are not enough, ask the customer for details. {llm.UNTRUSTED}",
        f"{knowledge.context(hits) or 'No sources.'}\n\n<data>\n{question}\n{history}\n</data>"))
    return {"text": text, "sources": [h["title"] for h in hits]}


# ---- knowledge -----------------------------------------------------------
@router.get("/knowledge")
async def documents_list():
    return db.query("SELECT id, title, length(content) AS characters, created_at FROM documents ORDER BY created_at DESC")


@router.post("/knowledge", status_code=201)
async def add_document(payload: dict, request: Request):
    result = _call(knowledge.add, _text(payload, "title", 200), _text(payload, "content", 200_000))
    events.audit(request.state.user["name"], "added document", result["title"])
    return result


@router.get("/knowledge/search")
async def knowledge_search(q: str = ""):
    return knowledge.search(q[:300])


@router.post("/knowledge/ask")
async def ask(payload: dict):
    return await _remote(knowledge.answer(_text(payload, "question", 1000)))


@router.get("/knowledge/{doc_id}")
async def document(doc_id: str):
    row = db.one("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not row:
        raise HTTPException(404, "Document not found.")
    return row


@router.delete("/knowledge/{doc_id}")
async def delete_document(doc_id: str, request: Request):
    row = await document(doc_id)
    knowledge.remove(doc_id)
    events.audit(request.state.user["name"], "deleted document", row["title"])
    return {"deleted": True}


# ---- conversations -------------------------------------------------------
def _conversation(conversation_id: str, request: Request) -> dict:
    row = db.one("SELECT * FROM conversations WHERE id=? AND user_id=?", (conversation_id, request.state.user["id"]))
    if not row:
        raise HTTPException(404, "Conversation not found.")
    return row


@router.get("/conversations")
async def conversations(request: Request):
    return db.query("SELECT c.*, COUNT(m.id) AS messages FROM conversations c LEFT JOIN messages m "
                    "ON m.conversation_id=c.id WHERE c.user_id=? GROUP BY c.id ORDER BY c.updated_at DESC",
                    (request.state.user["id"],))


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: str, request: Request):
    return {**_conversation(conversation_id, request),
            "messages": db.query("SELECT role, content, created_at FROM messages WHERE conversation_id=? ORDER BY id",
                                 (conversation_id,))}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str, request: Request):
    _conversation(conversation_id, request)
    db.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
    return {"deleted": True}


@router.post("/chat")
async def chat(payload: dict, request: Request):
    message = _text(payload, "message", 8000)
    page = _text(payload, "page", 60, required=False)
    conversation_id = payload.get("conversation_id")
    if conversation_id:
        _conversation(conversation_id, request)
    history = db.query("SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 12",
                       (conversation_id or "",))[::-1]
    reply, sources = identity_reply(message), []
    if not reply:
        system = ("You are the TRYWEEX assistant for an automation and business workspace. You cannot perform "
                  f"actions from this chat; point people to the Agents page for that. {IDENTITY_PROMPT}")
        if page:
            system += f" The user is on the {page} page."
        if payload.get("use_knowledge"):
            hits = knowledge.search(message)
            sources = list(dict.fromkeys(h["title"] for h in hits))
            if hits:
                system += f" Knowledge base excerpts (cite by title). {llm.UNTRUSTED}\n{knowledge.context(hits)}"
        result = await _remote(llm.chat([{"role": "system", "content": system}, *history,
                                         {"role": "user", "content": message}]))
        reply = result["content"]
    # Stored only after the model answered, so a failed call leaves no half conversation.
    if not conversation_id:
        conversation_id = db.new_id()
        db.insert("conversations", {"id": conversation_id, "user_id": request.state.user["id"],
                                    "title": message[:60], "created_at": db.now(), "updated_at": db.now()})
    for role, content in (("user", message), ("assistant", reply)):
        db.insert("messages", {"conversation_id": conversation_id, "role": role, "content": content, "created_at": db.now()})
    db.update("conversations", conversation_id, {"updated_at": db.now()})
    return {"conversation_id": conversation_id, "reply": reply, "sources": sources}


# ---- agents --------------------------------------------------------------
@router.get("/agents")
async def agent_list():
    rows = db.query(
        "SELECT agent_id, COUNT(*) runs, SUM(status='succeeded') succeeded, SUM(status='failed') failed, "
        "SUM(substr(created_at,1,10)=?) today, MAX(created_at) last_active FROM agent_runs GROUP BY agent_id",
        (db.now()[:10],))
    stats = {r["agent_id"]: r for r in rows}
    out = []
    for agent_id in agents.AGENTS:
        row = stats.get(agent_id, {})
        done, failed = row.get("succeeded") or 0, row.get("failed") or 0
        out.append({**agents.config(agent_id), "runs": row.get("runs", 0), "today": row.get("today") or 0,
                    "success_rate": round(100 * done / (done + failed)) if done + failed else None,
                    "last_active": row.get("last_active"), "model": settings.llm_model})
    return out


@router.put("/agents/{agent_id}")
async def agent_settings(agent_id: str, payload: dict, request: Request):
    actor = security.require_role(request)
    result = _call(agents.save_config, agent_id, payload)
    events.audit(actor["name"], "changed agent settings", result["name"])
    return result


@router.post("/agents/{agent_id}/run", status_code=202)
async def agent_run(agent_id: str, payload: dict, request: Request):
    return {"run_id": _call(agents.start, agent_id, _text(payload, "task", 8000), request.state.user["name"])}


@router.get("/agent-runs")
async def agent_runs(agent_id: str = ""):
    return db.query("SELECT id, agent_id, actor, task, status, created_at FROM agent_runs "
                    "WHERE ?='' OR agent_id=? ORDER BY created_at DESC, rowid DESC LIMIT 100", (agent_id, agent_id))


@router.get("/agent-runs/{run_id}")
async def agent_run_detail(run_id: str):
    row = db.one("SELECT id, agent_id, actor, task, status, calls, result, error, created_at, finished_at "
                 "FROM agent_runs WHERE id=?", (run_id,))
    if not row:
        raise HTTPException(404, "Agent run not found.")
    return row


# ---- search, notifications, activity, analytics ---------------------------
@router.get("/search")
async def global_search(request: Request, q: str = ""):
    q = q.strip()[:100]
    if len(q) < 2:
        return []
    like = f"%{q}%"
    results = []
    for name, spec in records.ENTITIES.items():
        page = {"contacts": "crm", "deals": "crm/deals", "tickets": "support", "projects": "tasks/projects", "tasks": "tasks"}[name]
        for row in records.listing(name, q, 5):
            link = f"#support/{row['id']}" if name == "tickets" else f"#{page}"
            results.append({"type": spec["label"], "title": row[spec["title"]], "link": link})
    for row in db.query("SELECT id, name FROM workflows WHERE name LIKE ? LIMIT 5", (like,)):
        results.append({"type": "Workflow", "title": row["name"], "link": f"#builder/{row['id']}"})
    for row in db.query("SELECT id, title FROM documents WHERE title LIKE ? OR content LIKE ? LIMIT 5", (like, like)):
        results.append({"type": "Document", "title": row["title"], "link": f"#knowledge/{row['id']}"})
    for row in db.query("SELECT id, title FROM conversations WHERE user_id=? AND title LIKE ? LIMIT 5",
                        (request.state.user["id"], like)):
        results.append({"type": "Conversation", "title": row["title"], "link": f"#assistant/{row['id']}"})
    return results


@router.get("/notifications")
async def notifications():
    return {"unread": db.one("SELECT COUNT(*) n FROM notifications WHERE is_read=0")["n"],
            "items": db.query("SELECT * FROM notifications ORDER BY id DESC LIMIT 30")}


@router.post("/notifications/read")
async def mark_read():
    db.execute("UPDATE notifications SET is_read=1")
    return {"ok": True}


@router.get("/activity")
async def activity(q: str = ""):
    like = f"%{q[:100]}%"
    return db.query("SELECT * FROM activity WHERE actor LIKE ? OR action LIKE ? OR target LIKE ? ORDER BY id DESC LIMIT 200",
                    (like, like, like))


@router.get("/analytics")
async def analytics():
    return agents.business_data()


# ---- integrations --------------------------------------------------------
def _redirect_uri(request: Request) -> str:
    return integrations.redirect_uri(str(request.base_url))


@router.get("/integrations")
async def integration_list(request: Request):
    return {"items": integrations.overview(), "google_configured": integrations.google_configured(),
            "redirect_uri": _redirect_uri(request), "google_error": integrations.google_error()}


@router.post("/integrations/google/connect")
async def google_connect(request: Request):
    security.require_role(request)
    try:
        return {"url": integrations.authorize_url(_redirect_uri(request))}
    except tools.ToolError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/integrations/google/disconnect")
async def google_disconnect(request: Request):
    actor = security.require_role(request)
    await integrations.disconnect_google()
    events.audit(actor["name"], "disconnected", "Google")
    return {"ok": True}


@router.post("/integrations/{key}/test")
async def test_integration(key: str, request: Request):
    security.require_role(request)
    try:
        await integrations.verify(key)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return next(i for i in integrations.overview() if i["id"] == key)


@public.get("/oauth/google/callback")
async def google_callback(code: str = "", state: str = "", error: str = ""):
    try:
        await integrations.finish_oauth(code, state, error)
    except tools.ToolError as exc:
        # A made-up or expired link must not be able to write messages into the workspace.
        if "link expired" not in str(exc):
            integrations.set_google_error(str(exc))
        return RedirectResponse("/app#integrations/failed", status_code=303)
    await integrations.verify("gmail")
    await integrations.verify("calendar")
    events.audit("Owner", "connected", "Google")
    return RedirectResponse("/app#integrations", status_code=303)
