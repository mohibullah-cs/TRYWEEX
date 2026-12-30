# TRYWEEX upgrade plan

Created by Mohib Ullah.

## Audit against the upgrade brief

| Area | Already there before phase 1 | Added in phase 1 | Still missing |
|---|---|---|---|
| Agent Studio | 5 agents, instructions, tool permissions, enable/disable | per-agent run statistics | custom agents, personalities, knowledge assignment, per-agent model, test bench, versions |
| Workflow builder | drag and drop, branching, approvals, logs | delay, safe test runs, duplicate, version history | loops, parallel steps, step-through debugger, visual variable mapping |
| AI memory | saved conversations | | customer and workspace memory, expiry, controls, sensitive-data filtering |
| RAG | keyword search with citations; PDF, DOCX, TXT, CSV | | embeddings, vector and hybrid search, reranking, re-indexing, per-document permissions |
| Copilot | assistant chat, side panel, agents, global search | Ctrl+K palette | natural-language actions from one chat |
| Marketplace | 4 templates | 13 templates, search, categories, preview, install | publishing your own, ratings |
| Analytics | workflow, ticket, deal, task counts | test runs excluded from figures | agent performance, tokens and cost, time saved, date filter, export |
| Integrations | Google (1 account), Slack, Discord, SMTP, HTTP, webhooks | | Notion, HubSpot, Microsoft 365, multiple accounts, per-integration logs |
| SaaS | single workspace, 3 roles | | PostgreSQL, organizations and isolation, invitations, plans and limits, billing, API keys |
| Security | scrypt passwords, sessions, login throttle, activity log, migrations | two-step sign-in, password change, admin reset, API rate limit | email-based password recovery, shared rate limits, job queue, backups, error monitoring |
| UI | dark theme, responsive, empty states, dialogs | marketplace, footer credit | streaming replies, loading skeletons |

## Phases

1. Marketplace and workflow safety (done).
2. Organizations, tenant isolation, PostgreSQL, invitations. (Two-step sign-in, admin recovery and rate limit are done.)
3. Job queue and worker, backups, loops and parallel steps.
4. Agent Studio, memory, embeddings and hybrid retrieval, Copilot.
5. Analytics, more integrations, plans, API keys, billing.

Phase 2 comes first among the rest because every later feature has to respect tenant boundaries.

The brief mentions violet accents; the later choice of the "Crimson slate" palette was kept.

This application is not production ready. See the README for limits.
