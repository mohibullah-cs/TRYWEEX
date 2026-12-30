"""Accounts, records, knowledge, conversations, agents and integrations. The model is faked."""
import asyncio
import base64
import json
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import agents, db, integrations, llm, main, tools, totp
from app.config import settings
from app.migrations import MIGRATIONS, migrate

from test_app import AUTH, client, make, template, wait  # noqa: F401  (client is a fixture)


def post(client, path, body, status=None, headers=AUTH):
    res = client.post(f"/api{path}", headers=headers, json=body)
    assert status is None or res.status_code == status, res.text
    return res


def get(client, path, headers=AUTH):
    return client.get(f"/api{path}", headers=headers).json()


def agent_wait(client, run_id, until=("succeeded", "failed", "waiting_approval")):
    for _ in range(200):
        run = get(client, f"/agent-runs/{run_id}")
        if run["status"] in until:
            return run
        time.sleep(0.02)
    raise AssertionError(run)


def test_old_database_upgrades_without_losing_data(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(MIGRATIONS[0])
    conn.execute("INSERT INTO webhook_deliveries VALUES ('kept','w',1)")
    conn.commit()
    migrate(conn)
    migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert conn.execute("SELECT workflow_id FROM webhook_deliveries").fetchone()[0] == "w"
    conn.execute("SELECT * FROM contacts")


def test_users_and_roles(client):
    for role in ("viewer", "member"):
        post(client, "/users", {"name": role, "email": f"{role}@x.co", "password": "long-password-1", "role": role}, 201)
    assert client.post("/api/auth/login", json={"email": "viewer@x.co", "password": "wrong"}).status_code == 401
    heads = {}
    for role in ("viewer", "member"):
        res = client.post("/api/auth/login", json={"email": f"{role}@x.co", "password": "long-password-1"})
        heads[role] = {"Authorization": f"Bearer {res.json()['token']}"}
    assert client.get("/api/r/contacts", headers=heads["viewer"]).status_code == 200
    post(client, "/r/contacts", {"name": "No"}, 403, heads["viewer"])
    post(client, "/r/contacts", {"name": "Yes"}, 201, heads["member"])
    for path in ("/users", "/config"):
        assert client.get(f"/api{path}", headers=heads["member"]).status_code == 403
    client.post("/api/auth/logout", headers=heads["viewer"])
    assert client.get("/api/me", headers=heads["viewer"]).status_code == 401
    assert "password_hash" not in json.dumps(get(client, "/users"))


def test_records_validation_search_and_delete(client):
    contact = post(client, "/r/contacts", {"name": "Ada Lovelace", "email": "ada@x.co"}, 201).json()
    deal = post(client, "/r/deals", {"title": "Engine", "contact_id": contact["id"], "value": 500}, 201).json()
    post(client, "/r/deals", {"title": "Bad", "stage": "imaginary"}, 422)
    post(client, "/r/deals", {"title": "Bad", "contact_id": "missing"}, 422)
    post(client, "/r/contacts", {"name": "x", "surprise": 1}, 422)
    res = client.put(f"/api/r/deals/{deal['id']}", headers=AUTH, json={"stage": "won"})
    assert res.json()["stage"] == "won" and res.json()["value"] == 500
    assert any(r["title"] == "Ada Lovelace" for r in get(client, "/search?q=lovelace"))
    client.delete(f"/api/r/contacts/{contact['id']}", headers=AUTH)
    assert next(d for d in get(client, "/r/deals") if d["id"] == deal["id"])["contact_id"] is None
    assert get(client, "/analytics")["deal_value_by_stage"]["won"] == 500
    assert any(a["action"] == "created deal" for a in get(client, "/activity"))


def test_knowledge_retrieval_cites_sources(client, monkeypatch):
    async def fake(system, user):
        assert "14 days" in user
        return "Within 14 days [1]."

    monkeypatch.setattr(llm, "complete", fake)
    post(client, "/knowledge", {"title": "Refund policy", "content": "Refunds are issued within 14 days of purchase."}, 201)
    out = post(client, "/knowledge/ask", {"question": "How long do refunds take?"}, 200).json()
    assert out["sources"][0]["title"] == "Refund policy"
    assert post(client, "/knowledge/ask", {"question": "zebra migration"}, 200).json()["sources"] == []


def test_conversations_are_saved_with_history(client, monkeypatch):
    seen = []

    async def fake(messages, specs=None):
        seen.append(messages)
        return {"content": "answer", "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake)
    first = post(client, "/chat", {"message": "hello"}, 200).json()
    post(client, "/chat", {"message": "again", "conversation_id": first["conversation_id"]}, 200)
    assert [m["content"] for m in seen[-1][1:]] == ["hello", "answer", "again"]
    assert len(get(client, f"/conversations/{first['conversation_id']}")["messages"]) == 4


def test_failed_chat_saves_nothing(client):
    before = len(get(client, "/conversations"))
    post(client, "/chat", {"message": "hi"}, 502)
    assert len(get(client, "/conversations")) == before


def scripted(monkeypatch, *replies):
    queue = list(replies)

    async def fake(messages, specs=None):
        return queue.pop(0)

    monkeypatch.setattr(llm, "chat", fake)


def call(tool_name, **args):
    return {"content": "", "tool_calls": [{"id": f"c_{tool_name}", "name": tool_name, "args": args}]}


def done(text="done"):
    return {"content": text, "tool_calls": []}


def test_agent_waits_for_approval_then_acts_once(client, monkeypatch):
    sent = []

    async def fake_send(to, subject, body):
        sent.append(to)
        return {"sent_to": to}

    monkeypatch.setattr(integrations, "deliver_email", fake_send)
    scripted(monkeypatch, call("send_email", to="a@b.co", subject="s", body="b"), done("sent it"))
    run_id = post(client, "/agents/email/run", {"task": "mail Ada"}, 202).json()["run_id"]
    assert agent_wait(client, run_id)["status"] == "waiting_approval" and not sent
    approval = next(a for a in get(client, "/approvals") if a["id"].startswith("a_"))
    assert approval["action"]["params"]["to"] == "a@b.co"
    post(client, f"/approvals/{approval['id']}", {"approve": True}, 200)
    post(client, f"/approvals/{approval['id']}", {"approve": True}, 409)
    run = agent_wait(client, run_id, ("succeeded", "failed"))
    assert run["result"] == "sent it" and sent == ["a@b.co"] and run["calls"][0]["ok"]


def test_rejected_and_unpermitted_tools_never_run(client, monkeypatch):
    sent = []
    monkeypatch.setattr(tools, "send_chat", lambda *a: sent.append(a))
    scripted(monkeypatch, call("send_slack", text="x"), done("ok"))
    run_id = post(client, "/agents/workflow/run", {"task": "post"}, 202).json()["run_id"]
    agent_wait(client, run_id)
    approval = next(a for a in get(client, "/approvals") if a["id"].startswith("a_"))
    post(client, f"/approvals/{approval['id']}", {"approve": False}, 200)
    assert agent_wait(client, run_id, ("succeeded",))["calls"][0]["ok"] is False
    scripted(monkeypatch, call("send_slack", text="x"), done("no"))
    run_id = post(client, "/agents/analytics/run", {"task": "post"}, 202).json()["run_id"]
    assert "permission" in agent_wait(client, run_id)["calls"][0]["result"]
    assert not sent


def test_every_agent_runs_a_real_tool(client, monkeypatch):
    for agent_id, tool, args in [("support", "list_tickets", {}), ("research", "search_knowledge", {"query": "refund"}),
                                 ("workflow", "list_workflows", {}), ("analytics", "business_metrics", {}),
                                 ("email", "search_contacts", {"query": ""})]:
        scripted(monkeypatch, call(tool, **args), done())
        run_id = post(client, f"/agents/{agent_id}/run", {"task": "go"}, 202).json()["run_id"]
        run = agent_wait(client, run_id)
        assert run["status"] == "succeeded" and run["calls"][0]["ok"], (agent_id, run)


def test_workflow_agent_creates_a_valid_workflow(client, monkeypatch):
    definition = {"start": "a", "nodes": [{"id": "a", "type": "template", "config": {"value": "hi"}}]}
    scripted(monkeypatch, call("create_workflow", name="From agent", definition=definition), done())
    run_id = post(client, "/agents/workflow/run", {"task": "make"}, 202).json()["run_id"]
    agent_wait(client, run_id)  # internal writes need approval by default
    approval = next(a for a in get(client, "/approvals") if a["id"].startswith("a_"))
    post(client, f"/approvals/{approval['id']}", {"approve": True}, 200)
    assert agent_wait(client, run_id, ("succeeded", "failed"))["calls"][0]["ok"]
    assert any(w["name"] == "From agent" for w in get(client, "/workflows"))


def test_agent_settings_cannot_widen_permissions(client):
    body = {"enabled": True, "instructions": "x", "tools": ["send_email"], "require_approval": True, "max_steps": 3}
    assert client.put("/api/agents/analytics", headers=AUTH, json=body).status_code == 422
    assert client.put("/api/agents/analytics", headers=AUTH, json={**body, "tools": [], "enabled": False}).status_code == 200
    post(client, "/agents/analytics/run", {"task": "x"}, 422)
    agents.db.execute("DELETE FROM agents")


def test_ticket_event_starts_workflow_and_creates_task(client):
    make(client, {"start": "t", "nodes": [{"id": "t", "type": "create_task",
                                           "config": {"title": "Follow up: {{input.subject}}"}}]},
         trigger_type="event", trigger_config={"event": "ticket.created"})
    post(client, "/r/tickets", {"subject": "Broken login", "priority": "urgent"}, 201)
    for _ in range(100):
        if any(t["title"] == "Follow up: Broken login" for t in get(client, "/r/tasks")):
            break
        time.sleep(0.02)
    else:
        raise AssertionError("task was not created")
    assert any("Urgent ticket" in n["title"] for n in get(client, "/notifications")["items"])


def test_reply_is_not_recorded_when_email_fails(client):
    ticket = post(client, "/r/tickets", {"subject": "Help", "requester_email": "c@x.co"}, 201).json()
    post(client, f"/tickets/{ticket['id']}/messages", {"body": "hi", "kind": "reply"}, 502)
    assert get(client, f"/tickets/{ticket['id']}/thread")["messages"] == []


def test_integration_status_is_never_assumed(client, monkeypatch):
    states = {i["id"]: i["state"] for i in get(client, "/integrations")["items"]}
    assert states["gmail"] == states["slack"] == "not_configured"
    monkeypatch.setattr(settings, "slack_webhook_url", "https://hooks.example/x")
    states = {i["id"]: i["state"] for i in get(client, "/integrations")["items"]}
    assert states["slack"] == "configured"

    async def fail(*a):
        raise tools.ToolError("Slack returned HTTP 404.")

    monkeypatch.setattr(tools, "send_chat", fail)
    assert post(client, "/integrations/slack/test", {}, 200).json()["state"] == "error"


def test_google_oauth_state_and_token_encryption(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "id")
    monkeypatch.setattr(settings, "google_client_secret", "secret")

    async def fake_token(data):
        return {"access_token": "plain-access", "refresh_token": "plain-refresh", "expires_in": 3600,
                "scope": " ".join(integrations.SCOPES)}

    async def fake_google(method, url, **kwargs):
        return {}

    monkeypatch.setattr(integrations, "_token_request", fake_token)
    monkeypatch.setattr(integrations, "_google", fake_google)

    async def no_revoke(token):
        pass

    monkeypatch.setattr(integrations, "_revoke", no_revoke)
    url = post(client, "/integrations/google/connect", {}, 200).json()["url"]
    state = url.split("state=")[1]
    bad = client.get("/oauth/google/callback?code=c&state=forged", follow_redirects=False)
    assert bad.headers["location"].endswith("failed") and not integrations.google_row()
    ok = client.get(f"/oauth/google/callback?code=c&state={state}", follow_redirects=False)
    assert ok.headers["location"] == "/app#integrations"
    assert "plain" not in db.one("SELECT data AS blob FROM oauth_tokens")["blob"]
    assert {i["id"]: i["state"] for i in get(client, "/integrations")["items"]}["gmail"] == "connected"
    post(client, "/integrations/google/disconnect", {}, 200)


def test_every_template_is_valid_and_installable(client):
    listed = get(client, "/templates")
    assert len(listed) >= 12
    for t in listed:
        post(client, f"/templates/{t['id']}/install", {}, 201)
    assert all(t["installed"] >= 1 for t in get(client, "/templates"))


def test_safe_test_run_touches_nothing(client, monkeypatch):
    sent = []

    async def record(*a):
        sent.append(a)

    monkeypatch.setattr(tools, "send_email", record)
    monkeypatch.setattr(tools, "safe_request", record)
    wf = make(client, {"start": "d", "nodes": [
        {"id": "d", "type": "delay", "config": {"seconds": "300"}, "next": "h"},
        {"id": "h", "type": "http_request", "config": {"method": "POST", "url": "https://example.com"}, "next": "m"},
        {"id": "m", "type": "send_email", "config": {"to": "a@b.co", "subject": "s", "body": "{{steps.h.body}}"}, "next": "t"},
        {"id": "t", "type": "create_task", "config": {"title": "must not exist"}}]})
    before = get(client, "/stats")["runs"]
    res = post(client, f"/workflows/{wf['id']}/run", {"input": {}, "dry_run": True}, 202)
    run = wait(client, res.json()["run_id"])
    assert run["status"] == "succeeded" and run["dry_run"] == 1, run
    assert all(s["output"]["simulated"] for s in run["steps"]) and len(run["steps"]) == 4
    assert not sent and not any(t["title"] == "must not exist" for t in get(client, "/r/tasks"))
    assert get(client, "/stats")["runs"] == before


def test_real_delay_and_its_limits(client):
    def run_with(seconds):
        wf = make(client, {"start": "d", "nodes": [{"id": "d", "type": "delay", "config": {"seconds": seconds}}]})
        return post(client, f"/workflows/{wf['id']}/run", {"input": {}}, 202).json()["run_id"]

    assert "between 1 and 300" in wait(client, run_with("9999"))["error"]
    started = time.time()
    assert wait(client, run_with("1"))["status"] == "succeeded" and time.time() - started >= 1


def test_version_history_restore_and_duplicate(client):
    definition = {"start": "a", "nodes": [{"id": "a", "type": "template", "config": {"value": "one"}}]}
    wf = make(client, definition)
    body = {"name": "second", "definition": {"start": "a", "nodes": [{"id": "a", "type": "template", "config": {"value": "two"}}]}}
    assert client.put(f"/api/workflows/{wf['id']}", headers=AUTH, json=body).status_code == 200
    client.put(f"/api/workflows/{wf['id']}", headers=AUTH, json=body)  # no change, no new version
    history = get(client, f"/workflows/{wf['id']}/versions")
    assert len(history) == 1 and history[0]["snapshot"]["name"] == "t"
    restored = post(client, f"/workflows/{wf['id']}/versions/{history[0]['id']}/restore", {}, 200).json()
    assert restored["definition"]["nodes"][0]["config"]["value"] == "one"
    copy = post(client, f"/workflows/{wf['id']}/duplicate", {}, 201).json()
    assert copy["id"] != wf["id"] and copy["enabled"] is False


def test_totp_matches_the_rfc_vector():
    from app import totp
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp.code_at(secret, 59 // 30) == "287082"


def test_password_change_two_factor_and_reset(client):
    owner = AUTH
    client.post("/api/users", json={"name": "Zed", "email": "zed@x.io", "role": "viewer", "password": "first-password"}, headers=owner)
    def sign_in(password="first-password", code=""):
        return client.post("/api/auth/login", json={"email": "zed@x.io", "password": password, "code": code})
    auth = {"Authorization": f"Bearer {sign_in().json()['token']}"}
    other = {"Authorization": f"Bearer {sign_in().json()['token']}"}
    assert client.post("/api/account/password", json={"current": "bad", "new": "second-password"}, headers=auth).status_code == 403
    assert client.post("/api/account/password", json={"current": "first-password", "new": "second-password"}, headers=auth).status_code == 200
    assert client.get("/api/me", headers=other).status_code == 401
    secret = client.post("/api/account/2fa/setup", json={"current": "second-password"}, headers=auth).json()["secret"]
    step = int(time.time()) // 30
    assert client.post("/api/account/2fa/enable", json={"code": totp.code_at(secret, step - 1)}, headers=auth).status_code == 200
    assert client.get("/api/me", headers=auth).json()["two_factor"]
    assert sign_in("second-password").status_code == 401
    assert sign_in("second-password", totp.code_at(secret, step - 1)).status_code == 401  # replay
    assert sign_in("second-password", totp.code_at(secret, step)).status_code == 200
    user_id = next(u["id"] for u in client.get("/api/users", headers=owner).json() if u["email"] == "zed@x.io")
    assert client.post(f"/api/users/{user_id}/reset", json={"password": "third-password"}, headers=auth).status_code == 403
    assert client.post(f"/api/users/{user_id}/reset", json={"password": "third-password"}, headers=owner).status_code == 200
    assert client.get("/api/me", headers=auth).status_code == 401
    assert sign_in("third-password").status_code == 200


def test_rate_limit_and_agent_statistics(client, monkeypatch):
    owner = AUTH
    client.post("/api/agents/research/run", json={"task": "who created you"}, headers=owner)
    agent = next(a for a in client.get("/api/agents", headers=owner).json() if a["id"] == "research")
    assert agent["runs"] >= 1 and agent["today"] >= 1 and agent["success_rate"] is not None and agent["model"]
    monkeypatch.setattr(main.settings, "rate_limit", 2)
    main._hits.clear()
    codes = [client.get("/api/me", headers=owner).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    main._hits.clear()


def test_password_hash_rejects_malformed_values():
    from app.security import check_password, hash_password

    encoded = hash_password("correct horse battery staple")
    assert check_password("correct horse battery staple", encoded)
    assert not check_password("wrong password", encoded)
    assert not check_password("anything", "not-a-hash")
    assert not check_password("anything", "$$")
    assert not check_password("anything", None)


def test_google_redirect_uri_is_stable(monkeypatch):
    local = "http://127.0.0.1:8001/oauth/google/callback"
    for public in ("", "http://localhost:8000", "http://127.0.0.1:8000/"):
        monkeypatch.setattr(settings, "public_base_url", public)
        assert integrations.redirect_uri("http://localhost:8001/") == local
        assert integrations.redirect_uri("http://127.0.0.1:8001/") == local
    monkeypatch.setattr(settings, "public_base_url", "https://app.example.com/")
    hosted = "https://app.example.com/oauth/google/callback"
    assert integrations.redirect_uri("http://app.example.com/") == hosted
    assert integrations.redirect_uri("http://127.0.0.1:8001/") == hosted  # local reverse proxy


def test_google_full_flow_over_mocked_http(client, monkeypatch):
    """Runs the real request code; only Google's side of the wire is replaced."""
    monkeypatch.setattr(settings, "google_client_id", "id")
    monkeypatch.setattr(settings, "google_client_secret", "secret")
    monkeypatch.setattr(settings, "public_base_url", "")
    seen, granted = [], [" ".join(integrations.SCOPES)]

    def google(request):
        seen.append(request)
        url = str(request.url)
        if url == integrations.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "a1", "refresh_token": "r1", "scope": granted[0]})
        if url == integrations.REVOKE_URL:
            return httpx.Response(200)
        if "calendar" in url:
            return httpx.Response(403, json={"error": {"message": "Request had insufficient authentication scopes."}})
        return httpx.Response(200, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(integrations.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(google), **kw))

    def start():
        url = post(client, "/integrations/google/connect", {}, 200).json()["url"]
        return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}

    def finish(query):
        return client.get(f"/oauth/google/callback?{query}", follow_redirects=False).headers["location"]

    asked = start()
    assert asked["prompt"] == "consent" and asked["access_type"] == "offline"
    assert finish(f"code=c&state={asked['state']}") == "/app#integrations"
    sent = parse_qs(next(r for r in seen if str(r.url) == integrations.TOKEN_URL).content.decode())
    assert sent["redirect_uri"] == [asked["redirect_uri"]]
    assert finish(f"code=c&state={asked['state']}").endswith("failed")  # state works once
    items = {i["id"]: i for i in get(client, "/integrations")["items"]}
    assert items["gmail"]["state"] == "connected" and items["calendar"]["state"] == "error"
    assert "tick every permission box" in items["calendar"]["detail"]

    post(client, "/integrations/google/disconnect", {}, 200)
    assert not integrations.google_row() and str(seen[-1].url) == integrations.REVOKE_URL

    granted[0] = "openid " + integrations.SCOPES[2]  # user unticked send and calendar
    assert finish(f"code=c&state={start()['state']}").endswith("failed")
    assert not integrations.google_row()
    assert "send Gmail, Calendar events" in get(client, "/integrations")["google_error"]

    assert finish(f"error=access_denied&state={start()['state']}").endswith("failed")
    assert "access_denied" in get(client, "/integrations")["google_error"]


def fake_calendar(monkeypatch, sent, events=()):
    """Replaces only Google's side of the wire, with a stored token, so the real code runs."""
    def google(request):
        sent.append(request)
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.method == "GET" and request.url.path.endswith("/events"):
            return httpx.Response(200, json={"timeZone": "Asia/Karachi", "items": list(events)})
        return httpx.Response(200, json={"id": "ev1", "summary": "Standup", "start": {"dateTime": "2027-01-05T10:00:00+05:00"},
                                         "attendees": [{"email": "ada@x.io"}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(integrations.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(google), **kw))
    integrations._store({"access_token": "t", "refresh_token": "r", "expires_at": time.time() + 3600}, "me@x.io")


def test_calendar_agent_owns_calendar_and_email_keeps_gmail(client):
    listed = {a["id"]: a for a in get(client, "/agents")}
    assert not [t for t in listed["email"]["tools"] if t.startswith("calendar")]
    assert {"gmail_search", "gmail_read", "send_email"} <= set(listed["email"]["tools"])
    assert {"calendar_list", "calendar_availability", "calendar_create", "calendar_update",
            "calendar_delete"} <= set(listed["calendar"]["tools"])
    # settings saved before this change must not keep calendar access
    db.execute("INSERT OR REPLACE INTO agents VALUES ('email',1,'old',?,1,6)", (json.dumps(["gmail_search", "calendar_create"]),))
    assert agents.config("email")["tools"] == ["gmail_search"]
    db.execute("DELETE FROM agents")


@pytest.mark.parametrize("tool,args,method", [
    ("calendar_create", {"title": "Sync", "start": "2027-01-05T10:00:00+05:00", "end": "2027-01-05T11:00:00+05:00",
                         "guests": ["ada@x.io"]}, "POST"),
    ("calendar_update", {"event_id": "ev1", "title": "Moved"}, "PATCH"),
    ("calendar_delete", {"event_id": "ev1"}, "DELETE"),
])
def test_calendar_changes_wait_for_approval(client, monkeypatch, tool, args, method):
    sent = []
    fake_calendar(monkeypatch, sent)
    # approval is forced even when the agent's own approval switch is off
    agent = agents.config("calendar")
    client.put("/api/agents/calendar", headers=AUTH, json={"enabled": True, "instructions": "x", "tools": agent["tools"],
                                                            "require_approval": False, "max_steps": 6})
    for approve in (False, True):
        sent.clear()
        scripted(monkeypatch, call(tool, **args), done())
        run_id = post(client, "/agents/calendar/run", {"task": "go"}, 202).json()["run_id"]
        assert agent_wait(client, run_id)["status"] == "waiting_approval"
        assert all(r.method == "GET" for r in sent)
        approval = next(a for a in get(client, "/approvals") if a["action"]["type"] == tool)
        if tool != "calendar_create":
            assert "Standup" in approval["action"]["params"]["current_event"]
        post(client, f"/approvals/{approval['id']}", {"approve": approve, "note": ""}, 200)
        assert agent_wait(client, run_id, ("succeeded", "failed"))["status"] == "succeeded"
        changes = [r for r in sent if r.method != "GET"]
        assert [r.method for r in changes] == ([method] if approve else [])
    assert changes[0].url.params["sendUpdates"] == "all"
    db.execute("DELETE FROM agents")
    history = get(client, "/agent-runs?agent_id=calendar")
    assert history and {r["agent_id"] for r in history} == {"calendar"}
    integrations._forget_google()


def test_calendar_reading_and_availability(client, monkeypatch):
    at = lambda h: {"dateTime": f"2027-01-05T{h}:00+05:00"}
    events = [{"summary": "A", "start": at("10:00"), "end": at("11:00")},
              {"summary": "B", "start": at("10:30"), "end": at("12:00")},
              {"summary": "Free time", "transparency": "transparent", "start": at("13:00"), "end": at("14:00")}]
    sent = []
    fake_calendar(monkeypatch, sent, events)
    run = asyncio.run
    out = run(integrations.calendar_availability("2027-01-05T09:00:00+05:00", "2027-01-05T17:00:00+05:00", 30))
    assert [(f["start"][11:16], f["end"][11:16]) for f in out["free"]] == [("09:00", "10:00"), ("12:00", "17:00")]
    assert not out["available"] and len(out["busy"]) == 2
    assert run(integrations.calendar_events("2027-01-05T00:00:00+05:00"))["time_zone"] == "Asia/Karachi"
    events[:] = [{"summary": "Holiday", "start": {"date": "2027-01-05"}, "end": {"date": "2027-01-06"}}]
    assert run(integrations.calendar_availability("2027-01-05T09:00:00+05:00", "2027-01-05T17:00:00+05:00"))["free"] == []
    for bad in (("2027-01-05T09:00:00", "2027-01-05T10:00:00"), ("2027-01-05T10:00:00+05:00", "2027-01-05T09:00:00+05:00")):
        with pytest.raises(tools.ToolError):
            run(integrations.calendar_availability(*bad))
    integrations._forget_google()


def test_interface_files_are_revalidated_and_have_no_setup_box(client):
    script = client.get("/static/js/ops.js")
    assert script.headers["cache-control"] == "no-cache"
    assert "Google setup" not in script.text and "redirect_uri" not in script.text
    assert client.get("/app").headers["cache-control"] == "no-cache"


def chat_wire(monkeypatch, sent):
    def reply(request):
        sent.append(request)
        return httpx.Response(200)

    real = httpx.AsyncClient
    monkeypatch.setattr(tools.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(reply), **kw))


def one_step(client, kind):
    node = {"id": "a", "type": kind, "name": "Step", "config": {"text": "hello", "value": "hello"}, "x": 0, "y": 0}
    return post(client, "/workflows", {"name": kind, "definition": {"start": "a", "nodes": [node]}}, 201).json()


def run_until(client, workflow, states, **extra):
    run_id = post(client, f"/workflows/{workflow['id']}/run", {"input": {"text": "x"}, **extra}, 202).json()["run_id"]
    for _ in range(200):
        run = get(client, f"/runs/{run_id}")
        if run["status"] in states:
            return run
        time.sleep(0.02)
    raise AssertionError(run)


def pending(client, kind):
    return [a for a in get(client, "/approvals") if a["action"]["type"] == kind]


@pytest.mark.parametrize("service", ["slack", "discord"])
def test_chat_step_without_webhook_fails_clearly_and_only_there(client, monkeypatch, service):
    monkeypatch.setattr(settings, f"{service}_webhook_url", "")
    sent = []
    chat_wire(monkeypatch, sent)
    plain, chat = one_step(client, "template"), one_step(client, f"{service}_message")
    assert plain["missing_setup"] == [] and run_until(client, plain, ("succeeded", "failed"))["status"] == "succeeded"
    assert f"{service.upper()}_WEBHOOK_URL" in chat["missing_setup"][0]
    before = len(pending(client, f"{service}_message"))
    run = run_until(client, chat, ("succeeded", "failed", "waiting_approval"))
    assert run["status"] == "failed" and "not configured" in run["error"]
    assert len(pending(client, f"{service}_message")) == before and not sent
    assert run_until(client, chat, ("succeeded", "failed"), dry_run=True)["status"] == "succeeded" and not sent
    status = {i["id"]: i["state"] for i in get(client, "/integrations")["items"]}
    assert status[service] == "not_configured"


@pytest.mark.parametrize("service", ["slack", "discord"])
def test_chat_step_with_webhook_sends_after_approval(client, monkeypatch, service):
    monkeypatch.setattr(settings, f"{service}_webhook_url", "https://hooks.example/x")
    sent = []
    chat_wire(monkeypatch, sent)
    chat = one_step(client, f"{service}_message")
    assert chat["missing_setup"] == []
    run = run_until(client, chat, ("waiting_approval", "failed"))
    assert run["status"] == "waiting_approval" and not sent
    approval = pending(client, f"{service}_message")[-1]
    post(client, f"/approvals/{approval['id']}", {"approve": True, "note": ""}, 200)
    for _ in range(200):
        if get(client, f"/runs/{run['id']}")["status"] == "succeeded":
            break
        time.sleep(0.02)
    assert get(client, f"/runs/{run['id']}")["status"] == "succeeded" and len(sent) == 1


def test_only_the_slack_template_needs_slack(client):
    needing = [t["id"] for t in get(client, "/templates")
               if any(n["type"] == "slack_message" for n in t["definition"]["nodes"])]
    assert needing == ["news_brief"]
