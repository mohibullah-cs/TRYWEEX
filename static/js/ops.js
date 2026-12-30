"use strict";
/* Overview, agents, analytics, integrations, activity, settings, about. */
function bars(data, emptyText = "No data yet.") {
  const entries = Object.entries(data);
  const max = Math.max(...entries.map(([, v]) => v || 0), 0);
  if (!entries.length) return empty(emptyText);
  return h("div", { class: "bars" }, entries.map(([k, v]) => h("div", {}, h("span", {}, LABEL(k)),
    h("span", {}, h("i", { style: `display:block;width:${max ? Math.max(1, (v / max) * 100) : 0}%` })), h("span", {}, Number(v || 0).toLocaleString()))));
}
const figures = (items) => h("div", { class: "figures" }, items.map(([value, label, href]) =>
  h("div", {}, h("b", {}, String(value)), href ? h("a", { href }, label) : h("span", { class: "muted" }, label))));
const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);
const panel = (title, ...content) => h("section", { class: "panel" }, h("h2", {}, title), content);

views.overview = async (root) => {
  const [stats, data, runs, activity] = await Promise.all([api("/stats"), api("/analytics"), api("/runs?limit=6"), api("/activity")]);
  root.append(head("Overview", "Live figures from your workspace.", h("a", { class: "btn primary", href: "#builder/new" }, "New workflow")),
    h("div", { class: "stack" },
      figures([[stats.workflows.active, "Active workflows", "#automation"], [stats.runs, "Workflow runs", "#history"],
        [stats.success_rate === null ? "n/a" : `${stats.success_rate}%`, "Success rate", "#monitoring"], [stats.pending_approvals, "Awaiting approval", "#approvals"],
        [data.tickets_by_status.open || 0, "Open tickets", "#support"], [sum(data.tasks_by_status) - (data.tasks_by_status.done || 0), "Unfinished tasks", "#tasks"]]),
      h("div", { class: "cols" }, panel("Runs, last 14 days (UTC)", barChart(stats.daily)), panel("Recent runs", runTable(runs)),
        panel("Recent activity", activity.length ? activity.slice(0, 7).map((a) => h("p", {}, `${a.actor} ${a.action}: ${a.target}`)) : empty("Nothing yet.")))));
};

views.analytics = async (root) => {
  const [d, stats] = await Promise.all([api("/analytics"), api("/stats")]);
  root.append(head("Analytics", "Counted directly from your database."),
    h("div", { class: "cols" }, panel("Workflow runs, last 14 days", barChart(stats.daily)), panel("Workflow runs by status", bars(d.workflow_runs_by_status)),
      panel("Tickets by status", bars(d.tickets_by_status)), panel("Tickets by priority", bars(d.tickets_by_priority)),
      panel("Contacts by status", bars(d.contacts_by_status)), panel("Deals by stage", bars(d.deal_count_by_stage)),
      panel("Deal value by stage", bars(d.deal_value_by_stage)), panel("Tasks by status", bars(d.tasks_by_status)), panel("Agent runs", bars(d.agent_runs_by_status))));
};

const AGENT_COLORS = ["#2563eb", "#ef4444", "#6ea8ff", "#ff7a7e", "#1e40af", "#b91c1c"];
function donut(rows) {
  const total = rows.reduce((n, r) => n + r[1], 0);
  if (!total) return empty("Run an agent to see how work is shared.");
  let from = 0;
  const stops = rows.filter((r) => r[1]).map(([, n, c]) => `${c} ${from}% ${(from += (n / total) * 100)}%`);
  return h("div", { class: "donut-wrap" }, h("div", { class: "donut", style: `background:conic-gradient(${stops.join(",")})` }, h("div", {}, h("b", {}, String(total)), h("span", {}, "runs"))),
    h("ul", {}, rows.map(([name, n, c]) => h("li", {}, h("i", { style: `background:${c}` }), h("span", {}, name), h("b", {}, String(n))))));
}

views.agents = async (root, arg) => {
  if (arg) return agentRun(root, arg);
  const [list, runs] = await Promise.all([api("/agents"), api("/agent-runs")]);
  const names = Object.fromEntries(list.map((a) => [a.id, a.name]));
  const start = (a) => formDialog(`Run ${a.name}`, [{ key: "task", label: "What should it do?", kind: "textarea" }], {}, async (data) => {
    const out = await api(`/agents/${a.id}/run`, { method: "POST", body: { task: data.task || "" } });
    location.hash = `agents/${out.run_id}`;
  }, "Start");
  const configure = (a) => {
    const enabled = h("input", { type: "checkbox" }), approve = h("input", { type: "checkbox" });
    enabled.checked = a.enabled; approve.checked = a.require_approval;
    const instructions = h("textarea", { value: a.instructions, rows: 5 });
    const steps = h("input", { type: "number", min: 1, max: 12, value: a.max_steps });
    const boxes = a.available_tools.map((t) => { const c = h("input", { type: "checkbox" }); c.checked = a.tools.includes(t.name); return [t, c]; });
    openDialog(h("h2", {}, a.name), h("label", { class: "check" }, enabled, "Enabled"), field("Instructions", instructions), field("Maximum model turns", steps),
      h("h3", {}, "Permitted tools"), boxes.map(([t, c]) => h("label", { class: "check" }, c, `${t.name}: ${t.description}${t.risk === "external" ? " (always needs approval)" : t.risk === "write" ? " (changes data)" : ""}`)),
      h("label", { class: "check" }, approve, "Also require approval before changing internal data"),
      action("Save settings", async () => {
        await api(`/agents/${a.id}`, { method: "PUT", body: { enabled: enabled.checked, require_approval: approve.checked, instructions: instructions.value,
          max_steps: Number(steps.value), tools: boxes.filter(([, c]) => c.checked).map(([t]) => t.name) } });
        $("#dialog").close(); toast("Agent saved"); render();
      }, "primary"));
  };
  const history = async (a) => {
    const own = await api(`/agent-runs?agent_id=${a.id}`);
    openDialog(h("h2", { style: "margin-bottom:10px" }, `${a.name} history`), own.length ? table(["Task", "Status", "Started"], own.map((r) => h("tr", {},
      h("td", {}, h("a", { href: `#agents/${r.id}`, onclick: () => $("#dialog").close() }, r.task.slice(0, 50))), h("td", {}, statusTag(r.status)), h("td", {}, when(r.created_at)))))
      : empty("This agent has not run yet."));
  };
  const color = Object.fromEntries(list.map((a, i) => [a.id, AGENT_COLORS[i % AGENT_COLORS.length]]));
  const card = (a) => h("article", { class: "panel agent", style: `--c:${color[a.id]}` },
    h("div", { class: "agent-top" }, h("div", {}, h("h3", {}, a.name), h("span", { class: `status ${a.enabled ? "ready" : "setup"}` }, a.enabled ? "On" : "Off")),
      h("div", { class: "ring", style: `--p:${a.success_rate || 0}`, role: "img", "aria-label": a.success_rate === null ? "No finished runs yet" : `${a.success_rate}% success` },
        h("b", {}, a.success_rate === null ? "n/a" : `${a.success_rate}%`))),
    h("p", {}, a.description),
    h("div", { class: "agent-nums" }, [[a.today, "Today"], [a.runs, "All runs"], [a.tools.length, "Tools"]].map(([v, l]) => h("div", {}, h("b", {}, String(v)), h("span", {}, l)))),
    h("small", { class: "muted" }, `${a.model}. ${a.last_active ? `Last run ${when(a.last_active)}` : "Not run yet"}`),
    h("div", { class: "row" }, canEdit() ? action("Run", async () => start(a), "primary small") : "", isAdmin() ? action("Settings", async () => configure(a), "small") : "",
      action("History", async () => history(a), "small")));
  root.append(head("AI agents", "Figures come from this workspace's run history. Outside actions wait for approval."),
    h("div", { class: "stack" },
      h("div", { class: "tiles" }, list.map(card)),
      h("div", { class: "cols" }, panel("Runs by agent", donut(list.map((a) => [a.name, a.runs, color[a.id]]))),
        panel("Execution history", runs.length ? table(["Agent", "Task", "Status", "Started"], runs.map((r) => h("tr", {},
          h("td", {}, h("a", { href: `#agents/${r.id}` }, names[r.agent_id])), h("td", {}, r.task.slice(0, 60)), h("td", {}, statusTag(r.status)), h("td", {}, when(r.created_at)))))
          : empty("No agent has run yet.")))));
};

async function agentRun(root, id) {
  const paint = async () => {
    const run = await api(`/agent-runs/${id}`);
    root.replaceChildren(head(LABEL(`${run.agent_id} agent run`), `Started ${when(run.created_at)} by ${run.actor}`, statusTag(run.status),
      h("a", { class: "btn", href: "#agents" }, "All agents"), run.status === "waiting_approval" ? h("a", { class: "btn primary", href: "#approvals" }, "Review") : ""),
    h("div", { class: "cols" }, panel("Task", h("pre", {}, run.task)),
      panel("Result", run.result ? h("pre", {}, run.result) : run.error ? h("p", { class: "status failed" }, run.error) : h("div", { class: run.status === "waiting_approval" ? "" : "loading" })),
      panel("Tool calls", run.calls.length ? h("ol", { class: "steps" }, run.calls.map((c) => h("li", { class: c.ok ? "" : "failed" }, h("h3", {}, c.tool), h("pre", {}, pretty(c.args)), h("pre", {}, c.result)))) : empty("No tools used."))));
    if (["queued", "running"].includes(run.status)) poll(paint, 1200);
  };
  await paint();
}

const STATE = { connected: ["ready", "Connected"], configured: ["setup", "Configured, not verified"], error: ["failed", "Check failed"],
  not_configured: ["setup", "Not configured"], built_in: ["ready", "Built in"] };

/* Simple icons of our own (not the companies' logos). */
const SERVICE_ICONS = { gmail: "M3 6h18v12H3zM3 7l9 7 9-7", calendar: "M4 6h16v14H4zM4 10h16M8 3v5M16 3v5", slack: "M4 5h16v11H9l-5 4zM8 9h8M8 12h5",
  discord: "M4 14v-2a8 8 0 0116 0v2M4 13h4v6H4zM16 13h4v6h-4z", email: "M21 3L3 10l7 3 3 7zM10 13l11-10" };
const COMING_SOON = ["slack", "discord", "email"];
const serviceTitle = (i) => h("div", { class: "service-title" }, SERVICE_ICONS[i.id] ? h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { d: SERVICE_ICONS[i.id] })) : null, h("h3", {}, i.name));
const comingSoonCard = (i) => h("article", { class: "panel tile", "data-key": i.id }, serviceTitle(i), h("p", {}, i.description), h("span", { class: "soon" }, "Coming soon"));

views.integrations = async (root, arg) => {
  const data = await api("/integrations");
  const createFlow = async (i) => {
    const types = await api("/node-types");
    const config = Object.fromEntries(types[i.node].fields.map((f) => [f.key, f.default]));
    if (i.node === "http_request") config.url = "https://api.github.com/zen";
    if (i.node.endsWith("_message")) config.text = "{{input.text}}";
    if (["send_email", "gmail_send"].includes(i.node)) Object.assign(config, { to: "{{input.email}}", subject: "Message from TRYWEEX", body: "{{input.text}}" });
    if (i.node === "calendar_event") Object.assign(config, { title: "{{input.text}}", start: "{{input.start}}", end: "{{input.end}}" });
    const saved = await api("/workflows", { method: "POST", body: { name: `${i.name} workflow`, definition: { start: "step1", nodes: [{ id: "step1", type: i.node, name: i.name, config, x: 40, y: 60 }] } } });
    location.hash = `builder/${saved.id}`;
  };
  const card = (i) => COMING_SOON.includes(i.id) ? comingSoonCard(i) : h("article", { class: "panel tile", "data-key": i.id }, serviceTitle(i), h("p", {}, i.description),
    h("span", { class: `status ${STATE[i.state][0]}` }, STATE[i.state][1]),
    h("span", { class: "muted" }, [i.account, i.detail].filter(Boolean).join(". ") || (i.state === "not_configured" && !i.oauth ? `Set ${i.env.join(", ")}` : "")),
    i.checked_at ? h("small", { class: "muted" }, `Checked ${when(i.checked_at)}`) : "",
    h("div", { class: "row" },
      i.oauth && isAdmin() && !i.configured ? action("Connect Google", async () => { location.href = (await api("/integrations/google/connect", { method: "POST", body: {} })).url; }, "small primary") : "",
      isAdmin() && i.configured && i.state !== "built_in" ? action(i.id === "slack" ? "Send test message" : "Test", async () => { const out = await api(`/integrations/${i.id}/test`, { method: "POST", body: {} }); toast(out.detail || "Checked", out.state === "error" ? "error" : ""); render(); }, "small") : "",
      i.oauth && isAdmin() && i.configured ? action("Disconnect", async () => { if (confirm("Disconnect Google? Gmail and Calendar both stop working.")) { await api("/integrations/google/disconnect", { method: "POST", body: {} }); render(); } }, "small danger") : "",
      i.node && canEdit() ? action("Create workflow", () => createFlow(i), "small") : "",
      i.id === "webhook" ? h("a", { class: "btn small", href: "#triggers" }, "Manage") : ""));
  root.append(head("Integrations", "A service shows as connected only after a real request to it succeeds."),
    arg === "failed" ? h("p", { class: "status failed" }, data.google_error || "Google was not connected. The sign-in link expired. Try again.") : "",
    h("div", { class: "tiles" }, data.items.map(card)),
    h("footer", { class: "more-soon" }, "More integrations are on the way."));
};

views.activity = async (root) => {
  const box = h("section", { class: "panel" });
  const load = async (q = "") => {
    const rows = await api(`/activity?q=${encodeURIComponent(q)}`);
    box.replaceChildren(rows.length ? table(["When", "Who", "Action", "Target"], rows.map((a) => h("tr", {}, [when(a.created_at), a.actor, a.action, a.target].map((v) => h("td", {}, v)))))
      : empty("No activity recorded."));
  };
  const filter = h("input", { type: "search", placeholder: "Filter activity", "aria-label": "Filter activity", style: "max-width:260px", oninput: (e) => load(e.target.value).catch((x) => toast(x.message, "error")) });
  root.append(head("Activity logs", "The latest 200 actions. Step logs live on each run.", filter, h("a", { class: "btn", href: "#history" }, "Run history")), box);
  await load();
};

function securityPanel() {
  const ask = (title, fields, submit, label) => async () => formDialog(title, fields, {}, submit, label);
  const current = { key: "current", label: "Current password", kind: "password", required: true };
  const code = { key: "code", label: "6-digit code from your app", required: true };
  const post = (path, body) => api(`/account/${path}`, { method: "POST", body });
  const confirmSetup = (setup) => {
    const input = h("input", { inputMode: "numeric", maxLength: 7 });
    openDialog(h("h2", {}, "Add TRYWEEX to your authenticator app"),
      h("p", { class: "muted" }, "In Google Authenticator or a similar app, choose to enter a setup key, then type this key."),
      h("pre", {}, setup.secret), h("p", {}, h("a", { href: setup.uri }, "Or open it in an authenticator app on this device")),
      field("6-digit code", input), action("Turn on", async () => {
        await post("2fa/enable", { code: input.value }); $("#dialog").close(); toast("Two-step sign-in is on"); render();
      }, "primary"));
  };
  return h("section", { class: "panel", style: "margin-bottom:16px" }, h("h2", {}, "Your sign-in security"),
    h("p", { class: `status ${me.two_factor ? "ready" : "setup"}`, style: "margin-bottom:12px" }, `Two-step sign-in is ${me.two_factor ? "on" : "off"}`),
    h("div", { class: "row" },
      action("Change password", ask("Change password", [current, { key: "new", label: "New password (10+ characters)", kind: "password", required: true }],
        async (d) => { await post("password", d); toast("Password changed. Other devices were signed out."); }, "Change password")),
      me.two_factor
        ? action("Turn off two-step sign-in", ask("Turn off two-step sign-in", [current, code], async (d) => { await post("2fa/disable", d); render(); }, "Turn off"))
        : action("Set up two-step sign-in", ask("Confirm your password", [current], async (d) => { const setup = await post("2fa/setup", d); setTimeout(() => confirmSetup(setup)); }, "Continue"), "primary")));
}

views.settings = async (root) => {
  const signOut = action("Sign out", async () => { await api("/auth/logout", { method: "POST", body: {} }); token.set(""); $("#ai").replaceChildren(); $("#shell").classList.remove("ai-open"); render(); });
  root.append(head("Settings", `Signed in as ${me.name} (${me.role}).`, signOut));
  if (me.id !== "owner") root.append(securityPanel());
  if (!isAdmin()) return root.append(panel("Account", h("p", {}, "Server settings and users are managed by an administrator.")));
  const [c, users] = await Promise.all([api("/config"), api("/users")]);
  const result = h("p", { class: "muted" });
  const rows = [["Model", c.model], ["API base URL", c.base_url], ["API key", c.api_key_set ? "Set" : "Not set"], ["Schedule timezone", c.timezone],
    ["Allowed hosts", c.allowed_hosts.join(", ")], ["CORS origins", c.allowed_origins.join(", ") || "Same origin only"], ["Hosts agents may fetch", c.agent_allowed_hosts.join(", ") || "None"]];
  const addUser = async () => formDialog("Add user", [{ key: "name", label: "Name", required: true }, { key: "email", label: "Email", required: true },
    { key: "password", label: "Password (10+ characters)", kind: "password", required: true },
    { key: "role", label: "Role", kind: "select", options: ["member", "viewer", "admin"] }], {}, async (data) => {
    await api("/users", { method: "POST", body: data }); render();
  }, "Add user");
  root.append(h("div", { class: "cols" },
    panel("Server configuration", h("p", { class: "muted" }, "Change with environment variables, then restart."), table(["Setting", "Value"], rows.map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", { style: "white-space:normal;overflow-wrap:anywhere" }, v))))),
    panel("Model connection", h("p", { class: "muted" }, "Sends one very small request with your key."), action("Test connection", async () => {
      const s = await api("/status/check", { method: "POST" }); paintStatus(s); result.textContent = s.detail;
    }, "primary"), result),
    panel("Users",
      h("p", { class: "muted" }, "Manage user access and authentication."),
      ...(users.length ? [
        table(["Name", "Email", "Role", ""], users.map((u) => h("tr", {},
          h("td", {}, u.name),
          h("td", {}, u.email),
          h("td", {}, u.role),
          h("td", {},
            action("Reset sign-in", async () => formDialog(`Reset sign-in for ${u.email}`, [{ key: "password", label: "New password (10+ characters)", kind: "password", required: true }], {},
              async (d) => { await api(`/users/${u.id}/reset`, { method: "POST", body: d }); toast("Password set, two-step sign-in cleared"); }, "Reset"), "small"),
            " ",
            action("Remove", async () => {
              if (confirm(`Remove ${u.email}?`)) {
                await api(`/users/${u.id}`, { method: "DELETE" });
                render();
              }
            }, "small danger")
          )
        )))
      ] : []),
      action("Add user", addUser, "primary")
    )
  ));
};

views.about = async (root) => {
  root.append(head("About TRYWEEX", "Automate. Connect. Execute."),
    h("div", { class: "cols" },
      panel("What it is", h("p", {}, "A workspace that brings together AI assistance, workflow automation, support, CRM, testing and a knowledge base with a person approving anything that leaves the system.")),
      panel("Creator", h("p", {}, "Created by Mohib Ullah")),
      panel("Built with", h("p", {}, "Python, FastAPI, LangChain, LangGraph, SQLite, APScheduler, and plain HTML, CSS and JavaScript. The model is openai/gpt-oss-20b through an OpenAI-compatible API."))));
};