# TRYWEEX

**Automate. Connect. Execute.**

Created by **Mohib Ullah**. AI workflow automation built with FastAPI, LangGraph, LangChain, SQLite and APScheduler, using `openai/gpt-oss-20b`.

## Interface and compatibility

This release keeps the existing frontend interface, branding, HTML, CSS and JavaScript unchanged. The stability-hardening changes are confined to backend security handling and regression tests; no database migration is needed for this revision.

## What it does

- Automation marketplace: 13 templates with search, categories, preview and install
- Safe test runs (nothing sent or created), version history with restore, duplicate, delay step
- Command palette (Ctrl+K)
- Pages: overview, marketplace, assistant, agents, automation, builder, support, CRM, tasks and projects, knowledge base, conversations, approvals, analytics, integrations, activity, settings, about
- Six LangGraph agents (including a Calendar Management Agent) with per-agent tool permissions, settings, history and approvals
- Visual workflow builder: branching, retries, approvals; manual, schedule, webhook and event triggers
- Support tickets with AI drafts, CRM contacts and deals, projects and task board
- Knowledge base retrieval with citations (SQLite FTS5 keyword ranking, not embeddings)
- Accounts with admin, member and viewer roles; global search; notifications; activity log
- Gmail and Google Calendar (OAuth), Slack, Discord, SMTP, HTTP, webhooks
- Ordered database migrations: an existing database upgrades on start

## Model hosting: read this first

OpenAI does not serve gpt-oss models through its own API, so an OpenAI (`sk-...`) key will not work with the default settings. Use any host that serves `openai/gpt-oss-20b` through an OpenAI-compatible API. The default is OpenRouter (create a key at openrouter.ai). OpenRouter routes each request to one of several third-party inference companies; set routing preferences in your OpenRouter account if that matters to you.

To use another host, change `LLM_BASE_URL` and, if that host names the model differently, `LLM_MODEL`. There is no fallback to any other model.

## Run on Windows (PowerShell)

Needs Python 3.12 from python.org. In the unzipped `tryweex` folder:

```powershell
py -3.12 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
notepad .env
```

In `.env`, paste the printed value into `ADMIN_TOKEN` and your model key into `LLM_API_KEY`. Then:

```powershell
python -m pytest -q
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000, choose **Open the app**, and enter your `ADMIN_TOKEN`. In **Settings**, press **Test connection**.

## Deploy on Render

1. Push the project to GitHub:
   ```powershell
   git init
   git add .
   git status   # confirm .env is NOT listed
   git commit -m "TRYWEEX"
   git branch -M main
   git remote add origin https://github.com/YOUR_USER/tryweex.git
   git push -u origin main
   ```
2. In the Render dashboard choose **New > Blueprint** and select the repository. Render reads `render.yaml`.
3. Enter `LLM_API_KEY` when asked, then apply.
4. After the deploy, open the service's **Environment** tab and copy the generated `ADMIN_TOKEN`.
5. Visit your `onrender.com` URL.

Manual alternative (**New > Web Service**): build `pip install -r requirements.txt`, start `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`, health check `/healthz`, and set `PYTHON_VERSION=3.12.8`, `ADMIN_TOKEN`, `LLM_API_KEY`.

With a custom domain, set `ALLOWED_HOSTS` to every hostname you use, comma separated.

### Free plan limits

Render free services have a temporary disk and sleep after 15 minutes without traffic. Workflows, history and webhook secrets are **lost** on restart, redeploy or sleep, and scheduled workflows **do not run** while asleep. For real use, take a paid instance, add a disk (see `render.yaml`) and set `DATABASE_PATH=/var/data/tryweex.db`.

## Using workflows

Steps read run input as `{{input.text}}` and earlier results as `{{steps.STEP_ID.field}}`.

These always pause for approval: email, Slack, Discord, any non-GET HTTP request, and a GET whose URL or headers contain run data.

**Webhooks:** save a workflow with the Webhook trigger, then open **Triggers** for the URL, secret and a ready-to-run Python sender. Requests carry `X-Tryweex-Timestamp` and `X-Tryweex-Signature: sha256=HMAC_SHA256(secret, timestamp + "." + body)`. Timestamps older than 5 minutes and replays are refused.

## Accounts

Sign in the first time with `ADMIN_TOKEN` (the owner). Add people in **Settings**. Members can edit and approve; viewers are read-only; only admins manage users, agent settings, integrations and configuration.

## Google (Gmail and Calendar)

1. In Google Cloud Console create a project and enable the Gmail API and Google Calendar API.
2. Configure the OAuth consent screen and add yourself as a test user.
3. Create an OAuth client of type **Web application** with redirect URI `<your base URL>/oauth/google/callback`. On your own computer the app always uses `127.0.0.1` and the port it runs on, for example `http://127.0.0.1:8001/oauth/google/callback`. The exact address is also written to the server log when you click Connect Google.
4. Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, restart, then **Integrations > Connect Google**.

Gmail scopes are restricted by Google: using the app with people beyond your test users requires Google's verification. One Google account is shared by the whole workspace.

Slack and Discord use webhook URLs (`SLACK_WEBHOOK_URL`, `DISCORD_WEBHOOK_URL`). On Render add any of these in the **Environment** tab.

## Security notes

- Every `/api` route except status and sign-in needs the owner token or a session.
- Passwords are hashed with scrypt; sessions expire after 12 hours; OAuth tokens are encrypted.
- Email, chat, calendar and agent-run actions wait for approval.
- HTTP steps refuse private network addresses and do not follow redirects.
- Agents can fetch URLs only from `AGENT_ALLOWED_HOSTS` (empty by default). The research agent has no web search.
- Text given to AI features is sent to your model host.
- One workspace, not multi-tenant: all members see the same business data.

## Known gaps

Not included: self-service "forgot password" by email, per-record permissions, file attachments on tickets, inbound email to ticket, live chat widget, semantic (embedding) search, pagination beyond the latest 500 records, streaming AI replies.

## Test runs, delays and versions

**Test safely** previews email, chat, calendar, HTTP and record-creating steps, and skips delays and approvals. AI steps still call your model and use tokens. Delays are 1 to 300 seconds, hold one of four run slots, and do not survive a restart. The last 30 earlier versions of each workflow can be restored.

See `PLAN.md` for what is still missing and the planned phases.

## Sign-in security

- Users turn on two-step sign-in (authenticator app) and change their password under Settings.
- An administrator recovers a locked-out user with **Reset sign-in** (new password, two-step cleared, sessions ended).
- `ADMIN_TOKEN` is a master key: it does not ask for a second step. Keep it long, random and private.
- Two-step secrets are encrypted with `ENCRYPTION_KEY`, or a key derived from `ADMIN_TOKEN`. Changing that key means affected users need a sign-in reset, and Google must be reconnected.
- `RATE_LIMIT_PER_MINUTE` (default 600) limits API calls per signed-in user or address, per server process.

## Structure

```
app/       main, api and platform (routes), engine, runner, agents, records, knowledge,
           integrations, scheduler, llm, tools, security, events, db, migrations
static/    landing page, app, styles, scripts, logo
tests/     end-to-end tests with the model faked
```

Run one worker only: the scheduler runs inside the web process.
