"use strict";
/* Visual workflow builder: drag steps, connect ports, configure, save, run. */
const NW = 210, NH = 80;

function blankWorkflow() {
  return { name: "Untitled workflow", description: "", trigger_type: "manual", enabled: true,
    trigger_config: { mode: "interval", minutes: 60, cron: "0 9 * * 1-5", input: {} },
    definition: { start: "step1", nodes: [{ id: "step1", type: "summarize", name: "Summarize", config: { text: "{{input.text}}" }, x: 40, y: 60 }] } };
}

function runDialog(workflowId, onStarted, dryRun = false) {
  const input = h("textarea", { rows: 8, class: "code" });
  input.value = JSON.stringify({ text: "Hi, I was charged twice and need a refund today.", email: "you@example.com" }, null, 2);
  openDialog(h("h2", {}, dryRun ? "Test safely" : "Run workflow"),
    dryRun ? h("p", { class: "status setup" }, "Nothing is sent or created. Actions, delays and approvals are only previewed. AI steps still call your model.") : "",
    h("p", { class: "muted", style: "margin:6px 0 12px" }, "Steps read this as {{input.text}}, {{input.email}} and so on."),
    field("Input as JSON", input),
    action("Start run", async () => {
      let data;
      try { data = JSON.parse(input.value || "{}"); } catch { throw new Error("The input is not valid JSON."); }
      const { run_id } = await api(`/workflows/${workflowId}/run`, { method: "POST", body: { input: data, dry_run: dryRun } });
      $("#dialog").close();
      toast(dryRun ? "Test started" : "Run started");
      onStarted(run_id);
    }, "primary"));
}

views.builder = async (root, id) => {
  const types = await api("/node-types");
  // Services that steps depend on but the server has not set up yet, keyed by step type.
  const unready = Object.fromEntries((await api("/integrations")).items
    .filter((i) => i.state === "not_configured" && ["slack_message", "discord_message"].includes(i.node))
    .map((i) => [i.node, `${i.name} is not configured. Set ${i.env.join(", ")} on the server, or remove the ${i.name} step.`]));
  const warning = h("div");
  const wf = id && id !== "new" ? await api(`/workflows/${id}`) : blankWorkflow();
  const def = wf.definition;
  let selected = def.start, armed = null, runState = {}, dirty = id === "new";

  const stage = h("div", { class: "stage" });
  const inspector = h("aside", { class: "panel" });
  const runBox = h("div");
  const byId = (nid) => def.nodes.find((n) => n.id === nid);
  const changed = () => { dirty = true; };

  function wirePath(a, b, port) {
    const x1 = a.x + NW, y1 = a.y + (port === "on_true" ? 24 : port === "on_false" ? 56 : NH / 2);
    const x2 = b.x, y2 = b.y + NH / 2, c = Math.max(50, Math.abs(x2 - x1) / 2);
    return `M${x1} ${y1}C${x1 + c} ${y1} ${x2 - c} ${y2} ${x2} ${y2}`;
  }

  function drawWires() {
    const svg = h("svg", { width: 1500, height: 900 });
    for (const n of def.nodes) {
      for (const port of n.type === "condition" ? ["on_true", "on_false"] : ["next"]) {
        const target = n[port] && byId(n[port]);
        if (!target) continue;
        const d = wirePath(n, target, port), no = port === "on_false" ? " no" : "";
        svg.append(h("path", { class: `wire${no}`, d }), h("path", { class: `pulse${no}`, d }));
      }
    }
    stage.querySelector("svg")?.remove();
    stage.prepend(svg);
  }

  function connect(target) {
    if (!armed) return false;
    const source = byId(armed.id);
    if (source && source.id !== target.id) { source[armed.port] = target.id; changed(); }
    armed = null;
    draw();
    return true;
  }

  function nodeElement(n) {
    const ports = (n.type === "condition" ? [["on_true", "yes", "If true"], ["on_false", "no", "If false"]] : [["next", "", "Next step"]])
      .map(([port, cls, label]) => h("button", {
        type: "button", title: `${label}: click, then click the target step`, "aria-label": `Connect ${label} from ${n.name || n.id}`,
        class: `port ${cls} ${armed && armed.id === n.id && armed.port === port ? "armed" : ""}`,
        onpointerdown: (e) => e.stopPropagation(),
        onclick: (e) => { e.stopPropagation(); armed = { id: n.id, port }; draw(); },
      }));
    const el = h("div", { "data-group": types[n.type].group, class: `node ${def.start === n.id ? "start" : ""} ${selected === n.id ? "selected" : ""} ${runState[n.id] || ""}`,
      style: `left:${n.x}px;top:${n.y}px`, tabindex: 0, "data-id": n.id },
      h("b", {}, n.name || types[n.type].label), h("small", {}, `${types[n.type].label} (${n.id})`), ports);
    el.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === el) pick(n); });
    el.addEventListener("pointerdown", (e) => {
      const sx = e.clientX, sy = e.clientY, ox = n.x, oy = n.y;
      let moved = false;
      el.setPointerCapture(e.pointerId);
      el.onpointermove = (m) => {
        if (Math.abs(m.clientX - sx) + Math.abs(m.clientY - sy) < 5 && !moved) return;
        moved = true;
        n.x = Math.max(0, Math.min(1500 - NW, ox + m.clientX - sx));
        n.y = Math.max(0, Math.min(900 - NH, oy + m.clientY - sy));
        el.style.left = `${n.x}px`; el.style.top = `${n.y}px`;
        drawWires();
      };
      el.onpointerup = () => {
        el.onpointermove = el.onpointerup = null;
        if (moved) changed(); else pick(n);
      };
    });
    return el;
  }

  function pick(n) {
    if (connect(n)) return;
    selected = n.id; draw(); inspect();
  }

  function draw() {
    stage.replaceChildren(...def.nodes.map(nodeElement));
    warning.replaceChildren(...[...new Set(def.nodes.map((n) => unready[n.type]).filter(Boolean))]
      .map((text) => h("p", { class: "status failed", role: "alert", style: "margin-bottom:10px" }, text)));
    drawWires();
  }

  function addNode(type) {
    let i = 1;
    while (byId(`step${i}`)) i++;
    const config = Object.fromEntries(types[type].fields.map((f) => [f.key, f.default]));
    const prev = byId(selected);
    const node = { id: `step${i}`, type, name: types[type].label, config,
      x: Math.min(1290, (prev?.x ?? 0) + 270), y: prev?.y ?? 60 };
    while (def.nodes.some((n) => Math.abs(n.x - node.x) < NW + 20 && Math.abs(n.y - node.y) < NH + 30)) node.y += 110;
    def.nodes.push(node);
    if (prev && prev.type !== "condition" && !prev.next) prev.next = node.id;
    if (!def.start) def.start = node.id;
    selected = node.id; changed(); draw(); inspect();
  }

  function removeNode(nid) {
    def.nodes = def.nodes.filter((n) => n.id !== nid);
    for (const n of def.nodes) for (const k of ["next", "on_true", "on_false"]) if (n[k] === nid) delete n[k];
    if (def.start === nid) def.start = def.nodes[0]?.id || "";
    selected = def.start; changed(); draw(); inspect();
  }

  function inspect() {
    const n = byId(selected);
    if (!n) return inspector.replaceChildren(empty("Add a step to begin."));
    const targets = [["", "End the workflow"], ...def.nodes.filter((o) => o.id !== n.id).map((o) => [o.id, `${o.name || o.id} (${o.id})`])];
    const linkField = (key, label) => field(label, select(targets, n[key] || "", (e) => {
      if (e.target.value) n[key] = e.target.value; else delete n[key];
      changed(); drawWires();
    }));
    const fields = types[n.type].fields.map((f) => {
      const set = (e) => { n.config[f.key] = e.target.value; changed(); };
      const value = n.config[f.key] ?? f.default;
      const control = f.kind === "select" ? select(f.options, value, set)
        : f.kind === "text" ? h("input", { value, oninput: set }) : h("textarea", { value, oninput: set });
      return field(f.label, control);
    });
    const sensitive = ["send_email", "slack_message", "discord_message", "http_request", "gmail_send", "calendar_event"].includes(n.type);
    inspector.replaceChildren(
      h("h2", {}, types[n.type].label),
      field("Step name", h("input", { value: n.name, maxlength: 60, oninput: (e) => { n.name = e.target.value; changed(); draw(); } })),
      ...fields,
      sensitive ? h("p", { class: "status setup", style: "margin-bottom:12px" },
        n.type === "http_request" ? "Requests that send data wait for your approval." : "This step always waits for your approval.") : "",
      ...(n.type === "condition" ? [linkField("on_true", "If true, go to"), linkField("on_false", "If false, go to")] : [linkField("next", "Then go to")]),
      h("p", { class: "muted code", style: "margin-bottom:12px" }, "Use {{input.text}} or {{steps.step1.text}}"),
      h("div", { class: "row" },
        h("button", { class: "small", type: "button", onclick: () => { def.start = n.id; changed(); draw(); } }, "Run this first"),
        h("button", { class: "small danger", type: "button", onclick: () => removeNode(n.id) }, "Delete step")));
  }

  async function save() {
    const body = { name: wf.name, description: wf.description, definition: def, trigger_type: wf.trigger_type,
      trigger_config: wf.trigger_config, enabled: wf.enabled };
    const saved = await api(wf.id ? `/workflows/${wf.id}` : "/workflows", { method: wf.id ? "PUT" : "POST", body });
    wf.id = saved.id; dirty = false;
    history.replaceState(null, "", `#builder/${wf.id}`);
    toast("Workflow saved");
  }

  async function watch(runId) {
    const run = await api(`/runs/${runId}`);
    runState = Object.fromEntries(run.steps.map((s) => [s.node_id, s.status]));
    const active = ["queued", "running", "waiting_approval"].includes(run.status);
    if (active) runState[run.current_node] = run.status === "queued" ? "running" : run.status;
    draw();
    runBox.replaceChildren(h("div", { class: "panel row", style: "margin-top:14px" }, "Latest run:", statusTag(run.status),
      run.error ? h("span", { class: "muted" }, run.error) : "",
      h("a", { href: run.status === "waiting_approval" ? "#approvals" : `#run/${runId}` },
        run.status === "waiting_approval" ? "Review it" : "Open details")));
    if (active) poll(() => watch(runId), 1200);
  }

  const palette = select([["", "Add a step..."], ...Object.entries(types).map(([k, t]) => [k, `${t.group}: ${t.label}`])], "",
    (e) => { if (e.target.value) addNode(e.target.value); e.target.value = ""; });
  palette.setAttribute("aria-label", "Add a step");
  palette.style.width = "230px";

  root.append(
    head("Workflow builder", "Drag steps to arrange them. To connect, click a round port and then the next step.",
      action("Save", save),
      action("Test safely", async () => { if (dirty || !wf.id) await save(); runDialog(wf.id, watch, true); }),
      action("Duplicate", async () => {
        if (dirty || !wf.id) await save();
        const copy = await api(`/workflows/${wf.id}/duplicate`, { method: "POST", body: {} });
        toast("Copy created, switched off"); location.hash = `builder/${copy.id}`;
      }),
      action("History", async () => {
        if (!wf.id) throw new Error("Save the workflow first.");
        const list = await api(`/workflows/${wf.id}/versions`);
        openDialog(h("h2", { style: "margin-bottom:10px" }, "Version history"), list.length ? list.map((v) => h("div", { class: "row", style: "justify-content:space-between;margin-bottom:8px" },
          h("span", {}, `${v.snapshot.name}, ${v.snapshot.definition.nodes.length} steps. Replaced ${when(v.created_at)} by ${v.actor}`),
          action("Restore", async () => {
            if (dirty && !confirm("Discard your unsaved changes?")) return;
            await api(`/workflows/${wf.id}/versions/${v.id}/restore`, { method: "POST", body: {} });
            $("#dialog").close(); toast("Version restored"); render();
          }, "small"))) : h("p", {}, "Earlier versions appear after you change and save this workflow."));
      }),
      action("Save and run", async () => { if (dirty || !wf.id) await save(); runDialog(wf.id, watch); }, "primary")),
    h("div", { class: "row", style: "margin-bottom:12px" },
      h("input", { value: wf.name, "aria-label": "Workflow name", maxlength: 80, style: "max-width:340px", oninput: (e) => { wf.name = e.target.value; changed(); } }),
      palette,
      h("a", { href: "#triggers", class: "btn" }, "Set up trigger")),
    warning,
    h("div", { class: "builder" }, h("div", {}, h("div", { class: "canvas" }, stage), runBox), inspector));
  draw(); inspect();
};
