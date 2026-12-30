"use strict";

function barChart(daily) {
  const max = Math.max(1, ...daily.map((d) => d.succeeded + d.failed + d.other));
  const svg = h("svg", { viewBox: "0 0 420 150", role: "img", "aria-label": "Runs per day for the last 14 days" });
  svg.append(h("path", { d: "M0 130H420", stroke: "#36363d" }), h("text", { x: 0, y: 10 }, `${max} max`));
  daily.forEach((d, i) => {
    let y = 130;
    const x = i * 30 + 5;
    for (const [key, color] of [["succeeded", "#6ea8ff"], ["failed", "#ff7a7e"], ["other", "#a1a1aa"]]) {
      const height = (d[key] / max) * 112;
      if (!height) continue;
      y -= height;
      const bar = h("rect", { class: "bar", x, y, width: 20, height, fill: color, style: `animation-delay:${i * 30}ms` });
      const tip = document.createElementNS("http://www.w3.org/2000/svg", "title");
      tip.textContent = `${d.date}: ${d[key]} ${key}`;
      bar.append(tip);
      svg.append(bar);
    }
    if (i % 3 === 1) svg.append(h("text", { x, y: 144 }, d.date.slice(5)));
  });
  return h("div", { class: "chart" }, svg, h("div", { class: "legend" },
    [["#6ea8ff", "Succeeded"], ["#ff7a7e", "Failed"], ["#a1a1aa", "Other"]].map(([c, l]) =>
      h("span", {}, h("i", { style: `background:${c}` }), l))));
}

const runRows = (runs) => runs.map((r) => h("tr", { class: "click", onclick: () => (location.hash = `run/${r.id}`) },
  h("td", {}, h("a", { href: `#run/${r.id}` }, r.workflow_name)), h("td", {}, statusTag(r.status)),
  h("td", {}, r.dry_run ? "test run" : r.trigger), h("td", {}, when(r.started_at))));
const runTable = (runs) => runs.length ? table(["Workflow", "Status", "Trigger", "Started"], runRows(runs))
  : empty("No runs yet.", h("a", { class: "btn", href: "#automation" }, "Run a workflow"));

views.automation = async (root) => {
  const list = await api("/workflows");
  root.append(automationTabs("automation"), head("Workflow automation", "Your workflows.", h("a", { class: "btn", href: "#marketplace" }, "Browse templates"), h("a", { class: "btn primary", href: "#builder/new" }, "New workflow")),
    h("div", { class: "stack" },
      h("section", { class: "panel" }, h("h2", {}, "Your workflows"), list.length ? table(["Name", "Trigger", "Steps", ""],
        list.map((w) => h("tr", {}, h("td", {}, h("a", { href: `#builder/${w.id}` }, w.name),
          w.missing_setup.map((text) => h("div", { class: "status failed" }, text))),
          h("td", {}, `${w.trigger_type}${w.enabled ? "" : " (off)"}`), h("td", {}, String(w.definition.nodes.length)),
          h("td", {}, h("div", { class: "row" },
            action("Run", async () => runDialog(w.id, (id) => (location.hash = `run/${id}`)), "small"),
            action("Duplicate", async () => { await api(`/workflows/${w.id}/duplicate`, { method: "POST", body: {} }); render(); }, "small"),
            action("Delete", async () => {
              if (!confirm(`Delete "${w.name}"?`)) return;
              await api(`/workflows/${w.id}`, { method: "DELETE" }); render();
            }, "small danger"))))))
        : empty("Nothing here yet.", h("a", { class: "btn", href: "#marketplace" }, "Install a template")))));
};

const TASKS = { assistant: "Ask the assistant", summarize: "Summarize", classify: "Classify", extract: "Extract fields",
  analyze_email: "Email intelligence", prompt: "Custom task", agent: "Agent with tools" };

async function textTools(root) {
  let task = "summarize";
  const text = h("textarea", { rows: 12, maxlength: 40000 });
  const instruction = h("input", { placeholder: "Example: rewrite this politely", maxlength: 2000 });
  const labels = h("input", { value: "support, sales, billing, other" });
  const fields = h("input", { value: "name, email, amount, date" });
  const output = h("section", { class: "panel", "aria-live": "polite" }, h("h2", {}, "Result"), empty("Results appear here."));
  const extras = { classify: field("Labels", labels), extract: field("Fields", fields), prompt: field("Instruction", instruction) };
  const extraBox = h("div");
  const tabs = h("div", { class: "seg" });
  const paintTabs = () => {
    tabs.replaceChildren(...Object.entries(TASKS).map(([k, label]) =>
      h("button", { type: "button", class: "small", "aria-pressed": String(k === task), onclick: () => { task = k; paintTabs(); } }, label)));
    extraBox.replaceChildren(extras[task] || "");
  };
  const file = h("input", { type: "file", accept: ".pdf,.docx,.txt,.md,.csv,.json,.log,.eml", onchange: async () => {
    if (!file.files[0]) return;
    const form = new FormData();
    form.append("file", file.files[0]);
    try {
      const doc = await api("/documents", { method: "POST", form });
      text.value = doc.text;
      toast(doc.truncated ? "Loaded the first 40,000 characters" : `Loaded ${doc.filename}`);
    } catch (err) { toast(err.message, "error"); }
    file.value = "";
  } });
  const run = action("Run", async () => {
    if (!text.value.trim()) throw new Error("Enter some text or load a document first.");
    output.replaceChildren(h("h2", {}, "Result"), h("div", { class: "loading" }));
    try {
      const out = await api("/ai", { method: "POST", body: { task, text: text.value,
        instruction: instruction.value, labels: labels.value, fields: fields.value } });
      const body = typeof out.text === "string" ? [h("pre", {}, out.text)]
        : Object.entries(out).map(([k, v]) => h("div", { style: "margin-bottom:12px" }, h("h3", {}, k.replaceAll("_", " ")), h("pre", {}, pretty(v ?? "Not found"))));
      if (out.tool_calls?.length) body.push(h("h3", {}, "Tools used"), h("pre", {}, pretty(out.tool_calls)));
      output.replaceChildren(h("h2", {}, "Result"), ...body);
    } catch (err) {
      output.replaceChildren(h("h2", {}, "Result"), h("p", { class: "status failed" }, err.message));
    }
  }, "primary");
  paintTabs();
  root.append(head("Text tools", "Try an AI step on your own text or document."), tabs,
    h("div", { class: "cols" },
      h("section", { class: "panel" }, field("Load a document (PDF, DOCX, text, max 5 MB)", file), extraBox, field("Input", text), run),
      output));
}

function webhookExample(info) {
  return `# Python: send a signed request
import hashlib, hmac, json, time, urllib.request
secret = "${info.secret}"
body = json.dumps({"text": "Hello from my system"}).encode()
ts = str(int(time.time()))
sig = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
req = urllib.request.Request("${info.url}", data=body, headers={
    "Content-Type": "application/json",
    "X-Tryweex-Timestamp": ts,
    "X-Tryweex-Signature": "sha256=" + sig})
print(urllib.request.urlopen(req).read().decode())`;
}

function triggerCard(w) {
  const config = w.trigger_config;
  const input = h("textarea", { class: "code", rows: 3 });
  input.value = JSON.stringify(config.input || {});
  const minutes = h("input", { type: "number", min: 1, max: 43200, value: config.minutes });
  const cron = h("input", { value: config.cron, class: "code" });
  const enabled = h("input", { type: "checkbox", style: "width:auto;margin-right:8px" });
  enabled.checked = w.enabled;
  const extra = h("div");
  let type = w.trigger_type, mode = config.mode, event = config.event || "ticket.created";
  const hookBox = h("div");
  const showHook = (info) => hookBox.replaceChildren(field("Webhook URL", h("input", { value: info.url, readonly: true })),
    h("pre", {}, webhookExample(info)),
    action("Replace secret", async () => {
      if (confirm("The old secret will stop working. Continue?")) showHook(await api(`/workflows/${w.id}/webhook/rotate`, { method: "POST" }));
    }, "small danger"));
  function paint() {
    extra.replaceChildren();
    if (type === "schedule") {
      extra.append(field("Schedule type", select([["interval", "Every N minutes"], ["cron", "Cron expression"]], mode, (e) => { mode = e.target.value; paint(); })),
        mode === "interval" ? field("Minutes", minutes) : field("Cron: minute hour day month weekday", cron),
        field("Input sent to each run (JSON)", input),
        h("p", { class: "muted", style: "margin-bottom:12px" }, `Next run: ${when(w.next_run)}`));
    }
    if (type === "event") {
      extra.append(field("Event", select([["ticket.created", "A ticket is created"], ["contact.created", "A contact is added"], ["task.created", "A task is created"]], event, (e) => { event = e.target.value; })));
    }
    if (type === "webhook") {
      extra.append(hookBox);
      if (w.trigger_type === "webhook") hookBox.replaceChildren(action("Show URL and secret", async () => showHook(await api(`/workflows/${w.id}/webhook`)), "small"));
      else hookBox.replaceChildren(h("p", { class: "muted", style: "margin-bottom:12px" }, "Save to get the URL and secret."));
    }
  }
  paint();
  return h("article", { class: "panel" },
    h("h2", {}, h("a", { href: `#builder/${w.id}` }, w.name)),
    field("Trigger", select([["manual", "Manual"], ["schedule", "Schedule"], ["webhook", "Webhook"], ["event", "When something happens"]], type, (e) => { type = e.target.value; paint(); })),
    extra, h("label", {}, enabled, "Enabled"),
    action("Save trigger", async () => {
      let data;
      try { data = JSON.parse(input.value || "{}"); } catch { throw new Error("Schedule input is not valid JSON."); }
      await api(`/workflows/${w.id}`, { method: "PUT", body: { name: w.name, description: w.description, definition: w.definition,
        enabled: enabled.checked, trigger_type: type,
        trigger_config: { event, mode, minutes: Number(minutes.value) || 60, cron: cron.value, input: data } } });
      toast("Trigger saved");
      render();
    }, "primary"));
}

views.triggers = async (root) => {
  const list = await api("/workflows");
  root.append(automationTabs("triggers"), head("Triggers and webhooks", "Choose how each workflow starts."),
    list.length ? h("div", { class: "cols" }, list.map(triggerCard))
      : h("div", { class: "panel" }, empty("Create a workflow first.", h("a", { class: "btn", href: "#marketplace" }, "Browse templates"))));
};

views.approvals = async (root) => {
  const list = await api("/approvals");
  const card = (a) => {
    const note = h("input", { maxlength: 500 });
    const decide = async (approve) => {
      const { run_id, agent_run_id } = await api(`/approvals/${a.id}`, { method: "POST", body: { approve, note: note.value } });
      toast(approve ? "Approved" : "Rejected");
      location.hash = run_id ? `run/${run_id}` : `agents/${agent_run_id}`;
    };
    return h("article", { class: "panel" }, h("h2", {}, a.workflow_name),
      h("p", { class: "muted", style: "margin-bottom:8px" }, `Step ${a.node_id} (${a.action.type}), requested ${when(a.created_at)}`),
      Object.entries(a.action.params).map(([k, v]) => h("div", { style: "margin-bottom:8px" }, h("h3", {}, k), h("pre", {}, v || "(empty)"))),
      field("Note (optional)", note),
      h("div", { class: "row" }, action("Approve and run", () => decide(true), "primary"), action("Reject", () => decide(false), "danger")));
  };
  root.append(head("Approvals", "What you see below is exactly what will be sent."),
    list.length ? h("div", { class: "cols" }, list.map(card)) : h("div", { class: "panel" }, empty("Nothing is waiting for you.")));
};

views.history = async (root) => {
  const box = h("section", { class: "panel" });
  const load = async (status = "") => box.replaceChildren(runTable(await api(`/runs?status=${status}`)));
  const filter = select([["", "All statuses"], ...Object.entries(STATUS)], "", (e) => load(e.target.value).catch((x) => toast(x.message, "error")));
  filter.setAttribute("aria-label", "Filter by status");
  root.append(automationTabs("history"), head("Execution history", "The latest 100 runs.", filter), box);
  await load();
};

views.run = async (root, id) => {
  const paint = async () => {
    const run = await api(`/runs/${id}`);
    root.replaceChildren(
      head(run.workflow_name, `Started ${when(run.started_at)} by ${run.trigger} trigger`,
        statusTag(run.status),
        run.status === "waiting_approval" ? h("a", { class: "btn primary", href: "#approvals" }, "Review") : "",
        action("Run again", async () => {
          const out = await api(`/runs/${id}/retry`, { method: "POST" });
          location.hash = `run/${out.run_id}`;
        })),
      run.error ? h("p", { class: "status failed", style: "margin-bottom:14px" }, run.error) : "",
      h("div", { class: "cols" },
        h("section", { class: "panel" }, h("h2", {}, "Steps"),
          run.steps.length ? h("ol", { class: "steps" }, run.steps.map((s) => h("li", { class: s.status },
            h("h3", {}, s.name), h("p", { class: "muted" }, `${s.duration_ms} ms, ${s.attempts} attempt${s.attempts === 1 ? "" : "s"}`),
            h("pre", {}, s.error || pretty(s.output))))) : empty("No step has finished yet.")),
        h("div", { class: "stack" },
          h("section", { class: "panel" }, h("h2", {}, "Input"), h("pre", {}, pretty(run.input))),
          h("section", { class: "panel" }, h("h2", {}, "Log"),
            h("pre", {}, run.logs.map((l) => `${l.created_at.slice(11, 19)} ${l.level.toUpperCase()} ${l.message}`).join("\n"))))));
    if (["queued", "running"].includes(run.status)) poll(paint, 1200);
  };
  await paint();
};

views.monitoring = async (root) => {
  const paint = async () => {
    const m = await api("/monitoring");
    root.replaceChildren(automationTabs("monitoring"), head("Monitoring", "Refreshes every 5 seconds."),
      h("div", { class: "stack" },
        h("section", { class: "panel" }, h("h2", {}, "Active runs"), runTable(m.active)),
        h("section", { class: "panel" }, h("h2", {}, "Workflow health"), m.health.length
          ? table(["Workflow", "Runs", "Succeeded", "Failed", "Average seconds"], m.health.map((w) => h("tr", {},
            [w.workflow_name, w.runs, w.succeeded, w.failed, w.avg_seconds ?? "n/a"].map((v) => h("td", {}, String(v))))))
          : empty("No data yet.")),
        h("div", { class: "cols" },
          h("section", { class: "panel" }, h("h2", {}, "Scheduled jobs"), m.schedules.length
            ? table(["Workflow", "Next run"], m.schedules.map((s) => h("tr", {}, h("td", {}, s.name), h("td", {}, when(s.next_run)))))
            : empty("No schedules.")),
          h("section", { class: "panel" }, h("h2", {}, "Recent errors"), m.errors.length
            ? m.errors.map((e) => h("p", { style: "margin-bottom:10px" }, h("a", { href: `#run/${e.run_id}` }, e.workflow_name), `: ${e.message}`))
            : empty("No errors recorded.")))));
    poll(paint, 5000);
  };
  await paint();
};
