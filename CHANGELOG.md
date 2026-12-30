# Changelog

## 30 December 2026: Integrations page
- Slack, Discord and Email (SMTP) show as Coming soon. Their server code and workflow steps are unchanged.
- Added service icons and a closing line.

## 30 December 2026: Slack setup warnings
- The Email triage template now creates a follow-up task instead of posting to Slack. Workflows already installed are not changed.
- A Slack or Discord step without a webhook fails at once, before asking for approval.
- The builder and workflow list show a warning only on workflows that need the missing service.

## 30 December 2026: Calendar Management Agent
- New agent: read events, check availability, create, update, delete and invite guests. Every change needs approval.
- Calendar tools removed from the Email Management Agent. Gmail tools are unchanged.
- Each agent card has its own History.

## 30 December 2026: Google connection fixes
- One function builds the redirect URI; on a local computer it is always `127.0.0.1` with the running port, and the token exchange reuses the exact address sent to Google.
- Sign-in is refused, with the reason, if Gmail or Calendar permissions were not ticked.
- Disconnect also revokes access at Google. Gmail and Calendar are tested and reported separately.
- Google's error messages are shown. The "Google setup" box was removed from Integrations.

## 28 December 2026 — stability hardening
- Kept the existing UI, branding, HTML, CSS and JavaScript unchanged.
- Made password-hash verification fail safely for malformed stored values.
- Reset consecutive login-failure tracking after successful authentication.
- Improved cleanup of stale in-memory API rate-limit buckets.
- Added a password-hash regression test.
- No schema migration required.

## Verification note
Python compilation passed in the packaging environment. Full pytest execution was blocked because `langchain_core` and `langgraph` were not installed and the environment could not reach the package index. Run `python -m pip install -r requirements-dev.txt` followed by `python -m pytest -q` on your machine.
