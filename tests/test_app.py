"""End-to-end tests. The language model is replaced with a fake; nothing leaves the machine."""
import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import catalog, engine, llm, runner, scheduler, tools
from app.identity import CREATOR_ANSWER, MOHIB_ANSWER, identity_reply
from app.main import app
from app.security import sign

AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def make(client, definition, **extra):
    res = client.post("/api/workflows", headers=AUTH, json={"name": "t", "definition": definition, **extra})
    assert res.status_code == 201, res.text
    return res.json()


def wait(client, run_id, until=("succeeded", "failed", "rejected", "waiting_approval")):
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}", headers=AUTH).json()
        if run["status"] in until:
            return run
        time.sleep(0.02)
    raise AssertionError(run)


def start(client, workflow, payload):
    res = client.post(f"/api/workflows/{workflow['id']}/run", headers=AUTH, json={"input": payload})
    assert res.status_code == 202, res.text
    return res.json()["run_id"]


def template(key):
    return next(t for t in catalog.templates() if t["id"] == key)["definition"]


def test_pages_and_public_routes(client):
    for path in ("/", "/app", "/healthz", "/static/css/style.css", "/static/logo.svg",
                 "/static/js/common.js", "/static/js/core.js", "/static/js/builder.js",
                 "/static/js/views.js", "/static/js/landing.js",
                 "/static/js/business.js", "/static/js/ops.js", "/static/js/shell.js", "/static/js/market.js"):
        assert client.get(path).status_code == 200, path
    assert client.get("/api/status").json()["state"] == "not_configured"


def test_only_the_creator_name_is_public(client):
    for path in ("/", "/app", "/static/js/ops.js", "/static/js/core.js"):
        assert "2005" not in client.get(path).text
    assert "Created by Mohib Ullah" in client.get("/app").text


def test_auth_and_host_checks(client):
    assert client.get("/api/workflows").status_code == 401
    assert client.get("/api/workflows", headers={"Authorization": "Bearer no"}).status_code == 401
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert "api_key" not in client.get("/api/config", headers=AUTH).json()


def test_every_read_route(client):
    for path in ("session", "node-types", "templates", "integrations", "workflows", "runs",
                 "approvals", "stats", "monitoring", "config", "me", "users", "schema", "knowledge",
                 "conversations", "agents", "agent-runs", "notifications", "activity", "analytics",
                 "search?q=ab", "r/contacts", "r/deals", "r/tickets", "r/projects", "r/tasks"):
        assert client.get(f"/api/{path}", headers=AUTH).status_code == 200, path


def test_identity(client):
    assert identity_reply("Who created you?") == CREATOR_ANSWER
    assert identity_reply("who made you") == CREATOR_ANSWER
    assert identity_reply("Who is Mohib Ullah?") == MOHIB_ANSWER
    assert identity_reply("Who made this cake?") is None
    res = client.post("/api/ai", headers=AUTH, json={"task": "assistant", "text": "Who is your creator?"})
    assert res.json()["text"] == CREATOR_ANSWER


def test_branching_workflow_and_stats(client):
    wf = make(client, template("routing"))
    run = wait(client, start(client, wf, {"text": "I want a refund"}))
    assert run["status"] == "succeeded", run
    assert [s["node_id"] for s in run["steps"]] == ["check", "yes"]
    run = wait(client, start(client, wf, {"text": "hello"}))
    assert [s["node_id"] for s in run["steps"]] == ["check", "no"]
    assert client.get("/api/stats", headers=AUTH).json()["runs"] >= 2


def test_invalid_definitions_are_refused(client):
    loop = {"start": "a", "nodes": [{"id": "a", "type": "template", "next": "b"},
                                    {"id": "b", "type": "template", "next": "a"}]}
    assert client.post("/api/workflows", headers=AUTH, json={"name": "x", "definition": loop}).status_code == 422
    with pytest.raises(engine.WorkflowError):
        engine.validate_definition({"start": "a", "nodes": [{"id": "a", "type": "nope"}]})


def test_missing_input_fails_with_a_message(client):
    run = wait(client, start(client, make(client, template("routing")), {}))
    assert run["status"] == "failed" and "input.text" in run["error"]


def test_approval_gate_previews_then_executes_once(client, monkeypatch):
    sent = []

    async def fake_send(to, subject, body):
        sent.append((to, subject, body))
        return {"sent_to": to}

    async def fake_complete(system, user):
        return "short summary"

    monkeypatch.setattr(tools, "send_email", fake_send)
    monkeypatch.setattr(llm, "complete", fake_complete)
    wf = make(client, template("digest"))
    run = wait(client, start(client, wf, {"text": "long text", "email": "a@b.co"}))
    assert run["status"] == "waiting_approval" and not sent
    approval = next(a for a in client.get("/api/approvals", headers=AUTH).json() if a["run_id"] == run["id"])
    assert approval["action"]["params"]["body"] == "short summary"
    url = f"/api/approvals/{approval['id']}"
    assert client.post(url, headers=AUTH, json={"approve": True}).status_code == 200
    assert client.post(url, headers=AUTH, json={"approve": True}).status_code == 409
    assert wait(client, run["id"], ("succeeded", "failed"))["status"] == "succeeded"
    assert sent == [("a@b.co", "Your summary", "short summary")]


def test_rejection_stops_the_run(client):
    wf = make(client, {"start": "a", "nodes": [{"id": "a", "type": "approval", "next": "b"},
                                               {"id": "b", "type": "template", "config": {"value": "x"}}]})
    run = wait(client, start(client, wf, {}))
    approval = next(a for a in client.get("/api/approvals", headers=AUTH).json() if a["run_id"] == run["id"])
    client.post(f"/api/approvals/{approval['id']}", headers=AUTH, json={"approve": False})
    final = wait(client, run["id"], ("rejected",))
    assert len(final["steps"]) == 0


def test_retries_with_backoff(client, monkeypatch):
    calls = []

    async def flaky(system, user):
        calls.append(1)
        if len(calls) < 3:
            raise llm.LLMError("temporary", True)
        return "done"

    monkeypatch.setattr(llm, "complete", flaky)
    monkeypatch.setattr(runner, "RETRY_DELAY", 0.01)
    wf = make(client, {"start": "s", "nodes": [{"id": "s", "type": "summarize"}]})
    run = wait(client, start(client, wf, {"text": "x"}))
    assert run["status"] == "succeeded" and run["steps"][0]["attempts"] == 3


def test_signed_webhook(client):
    wf = make(client, template("routing"), trigger_type="webhook")
    info = client.get(f"/api/workflows/{wf['id']}/webhook", headers=AUTH).json()
    body = json.dumps({"text": "refund"}).encode()
    ts = str(int(time.time()))
    headers = {"X-Tryweex-Timestamp": ts, "X-Tryweex-Signature": "sha256=" + sign(info["secret"], ts, body)}
    path = f"/hooks/{wf['id']}"
    assert client.post(path, content=body, headers={**headers, "X-Tryweex-Signature": "bad"}).status_code == 401
    assert client.post(path, content=body + b" ", headers=headers).status_code == 401
    res = client.post(path, content=body, headers=headers)
    assert res.status_code == 202, res.text
    assert wait(client, res.json()["run_id"])["status"] == "succeeded"
    assert client.post(path, content=body, headers=headers).status_code == 409


def test_schedules(client):
    wf = make(client, template("routing"), trigger_type="schedule",
              trigger_config={"mode": "interval", "minutes": 5, "input": {"text": "tick"}})
    assert wf["id"] in scheduler.jobs()
    assert scheduler.normalise_weekdays("1-5") == "mon,tue,wed,thu,fri"
    assert scheduler.normalise_weekdays("0") == "sun"
    client.delete(f"/api/workflows/{wf['id']}", headers=AUTH)
    assert wf["id"] not in scheduler.jobs()


def test_ssrf_and_calculator():
    for url in ("http://127.0.0.1/", "http://169.254.169.254/latest", "http://10.0.0.1/", "file:///etc/passwd"):
        with pytest.raises(tools.ToolError):
            asyncio.run(tools.safe_request("GET", url))
    assert tools.calculate("2 * (3 + 4)") == 14
    with pytest.raises(tools.ToolError):
        tools.calculate("__import__('os')")


def test_document_upload(client):
    res = client.post("/api/documents", headers=AUTH, files={"file": ("a.txt", b"hello", "text/plain")})
    assert res.json()["text"] == "hello"
    res = client.post("/api/documents", headers=AUTH, files={"file": ("a.exe", b"hello", "text/plain")})
    assert res.status_code == 422


def test_delete_cancels_pending_approvals(client):
    wf = make(client, {"start": "a", "nodes": [{"id": "a", "type": "approval"}]})
    run = wait(client, start(client, wf, {}))
    client.delete(f"/api/workflows/{wf['id']}", headers=AUTH)
    assert wait(client, run["id"], ("rejected",))["status"] == "rejected"
    assert all(a["run_id"] != run["id"] for a in client.get("/api/approvals", headers=AUTH).json())


def test_agent_tool_loop(monkeypatch):
    class Reply:
        def __init__(self, content, tool_calls):
            self.content, self.tool_calls = content, tool_calls

    class Model:
        replies = [Reply("", [{"name": "calculator", "args": {"expression": "6*7"}, "id": "1"}]),
                   Reply("It is 42.", [])]

        def bind_tools(self, specs):
            return self

        async def ainvoke(self, messages):
            return self.replies.pop(0)

    monkeypatch.setattr(llm, "_client", lambda *a: Model())
    out = asyncio.run(engine.perform("agent", {"task": "6 times 7?"}))
    assert out["text"] == "It is 42." and out["tool_calls"][0]["result"] == "42"


def test_json_parsing_of_model_replies():
    assert llm.parse_json('Sure:\n```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}
    with pytest.raises(llm.LLMError):
        llm.parse_json("no json here")


def test_http_request_is_pinned_to_the_checked_address(monkeypatch):
    seen = {}

    async def scenario():
        async def handle(reader, writer):
            seen["request"] = (await reader.read(2000)).decode().lower()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]

        async def fake_resolve(host, p):
            return "127.0.0.1"

        monkeypatch.setattr(tools, "resolve_public", fake_resolve)
        async with server:
            return await tools.safe_request("GET", f"http://example.invalid:{port}/path?q=1"), port

    out, port = asyncio.run(scenario())
    assert out == {"status": 200, "body": "ok"}
    assert "get /path?q=1" in seen["request"] and f"host: example.invalid:{port}" in seen["request"]
