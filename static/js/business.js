"use strict";
/* CRM, support, tasks, knowledge and conversations. */
const LABEL = (v) => String(v).replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

async function recordForm(entity, record, after) {
  const schema = await api("/schema");
  const spec = schema[entity];
  const refs = {};
  for (const f of spec.fields.filter((x) => x.ref)) refs[f.key] = await api(`/r/${f.ref}`);
  const fields = spec.fields.map((f) => f.ref
    ? { ...f, kind: "select", options: [["", "None"], ...refs[f.key].map((r) => [r.id, r[schema[f.ref].title]])] }
    : f.kind === "select" ? { ...f, options: f.options.map((o) => [o, LABEL(o)]) } : f);
  formDialog(`${record.id ? "Edit" : "New"} ${spec.label.toLowerCase()}`, fields, record, async (data) => {
    await api(record.id ? `/r/${entity}/${record.id}` : `/r/${entity}`, { method: record.id ? "PUT" : "POST", body: data });
    toast("Saved");
    (after || render)();
  });
}

const newButton = (entity, label) => canEdit() ? action(label, () => recordForm(entity, {}), "primary") : "";
const rowActions = (entity, r) => canEdit() ? h("div", { class: "row" },
  action("Edit", () => recordForm(entity, r), "small"),
  action("Delete", async () => {
    if (!confirm("Delete this record?")) return;
    await api(`/r/${entity}/${r.id}`, { method: "DELETE" });
    render();
  }, "small danger")) : "";

/* Table with a live filter backed by the API. */
async function recordTable(entity, columns) {
  const box = h("div");
  const load = async (q = "") => {
    const rows = await api(`/r/${entity}?q=${encodeURIComponent(q)}`);
    box.replaceChildren(rows.length
      ? table([...columns.map(LABEL), ""], rows.map((r) => h("tr", {}, columns.map((c) => h("td", {}, c === "status" ? LABEL(r[c]) : r[c] || "")), h("td", {}, rowActions(entity, r)))))
      : empty(q ? "No matches." : "Nothing here yet."));
  };
  const filter = h("input", { type: "search", placeholder: `Filter ${entity}`, "aria-label": `Filter ${entity}`, style: "max-width:300px;margin-bottom:10px", oninput: (e) => load(e.target.value).catch((x) => toast(x.message, "error")) });
  await load();
  return h("section", { class: "panel" }, filter, box);
}

/* Board grouped by a select field; moving a card saves it. */
async function board(entity, key, describe) {
  const [schema, rows] = await Promise.all([api("/schema"), api(`/r/${entity}`)]);
  const spec = schema[entity];
  const options = spec.fields.find((f) => f.key === key).options;
  if (!rows.length) return h("section", { class: "panel" }, empty(`No ${entity} yet.`));
  return h("div", { class: "board" }, options.map((option) => {
    const mine = rows.filter((r) => r[key] === option);
    return h("section", { class: "col" }, h("h3", {}, `${LABEL(option)} (${mine.length})`), mine.map((r) => {
      const move = select(options.map((o) => [o, LABEL(o)]), r[key], async (e) => {
        try { await api(`/r/${entity}/${r.id}`, { method: "PUT", body: { [key]: e.target.value } }); render(); }
        catch (err) { toast(err.message, "error"); }
      });
      move.setAttribute("aria-label", `Move ${r[spec.title]}`);
      move.disabled = !canEdit();
      return h("article", { class: "item" }, h("b", {}, r[spec.title]), h("span", { class: "muted" }, describe(r)), move, rowActions(entity, r));
    }));
  }));
}

views.crm = async (root, tab) => {
  const deals = tab === "deals";
  root.append(tabsFor([["crm", "Contacts"], ["crm/deals", "Deals"]], deals ? "crm/deals" : "crm"),
    head("CRM", deals ? "Your sales pipeline by stage." : "People and companies you work with.", deals ? newButton("deals", "New deal") : newButton("contacts", "New contact")),
    deals ? await board("deals", "stage", (r) => Number(r.value).toLocaleString())
      : await recordTable("contacts", ["name", "email", "company", "status"]));
};

views.tasks = async (root, tab) => {
  const projects = tab === "projects";
  root.append(tabsFor([["tasks", "Tasks"], ["tasks/projects", "Projects"]], projects ? "tasks/projects" : "tasks"),
    head("Tasks and projects", projects ? "Group related tasks." : "Move tasks as work progresses.", projects ? newButton("projects", "New project") : newButton("tasks", "New task")),
    projects ? await recordTable("projects", ["name", "status", "description"])
      : await board("tasks", "status", (r) => [LABEL(r.priority), r.assignee, r.due_date].filter(Boolean).join(", ")));
};

views.support = async (root, id) => {
  if (!id) {
    root.append(head("Customer support", "Tickets from your team and workflows.", newButton("tickets", "New ticket")),
      await ticketList());
    return;
  }
  const data = await api(`/tickets/${id}/thread`);
  const t = data.ticket;
  const body = h("textarea", { placeholder: "Write a reply or an internal note" });
  const sources = h("p", { class: "muted" });
  const send = (kind) => async () => {
    if (!body.value.trim()) throw new Error("Write something first.");
    if (kind === "reply" && !confirm("Email this reply to the customer now?")) return;
    await api(`/tickets/${id}/messages`, { method: "POST", body: { body: body.value, kind } });
    toast(kind === "reply" ? "Reply sent" : "Saved");
    render();
  };
  root.append(head(t.subject, `${LABEL(t.status)}, ${t.priority} priority. ${data.contact?.name || t.requester_email || "No requester"}`,
    h("a", { class: "btn", href: "#support" }, "All tickets"), canEdit() ? action("Edit ticket", () => recordForm("tickets", t)) : ""),
  h("section", { class: "panel stack" }, t.description ? h("div", { class: "msg" }, t.description) : "",
    h("div", { class: "thread" }, data.messages.map((m) => h("div", { class: `msg ${m.kind === "note" ? "note" : m.kind === "reply" ? "user" : ""}` },
      h("small", {}, `${m.author}, ${LABEL(m.kind)}, ${when(m.created_at)}`), m.body))),
    canEdit() ? [body, h("div", { class: "row" },
      action("Draft with AI", async () => {
        const out = await api(`/tickets/${id}/draft`, { method: "POST", body: {} });
        body.value = out.text;
        sources.textContent = out.sources.length ? `Based on: ${[...new Set(out.sources)].join(", ")}` : "No knowledge base match; check this draft carefully.";
      }),
      action("Save note", send("note")), action("Log customer message", send("customer")), action("Send email reply", send("reply"), "primary")), sources] : ""));
};

async function ticketList() {
  const rows = await api("/r/tickets");
  return h("section", { class: "panel" }, rows.length ? table(["Subject", "Priority", "Status", ""], rows.map((r) => h("tr", {},
    h("td", {}, h("a", { href: `#support/${r.id}` }, r.subject)), h("td", {}, LABEL(r.priority)), h("td", {}, LABEL(r.status)), h("td", {}, rowActions("tickets", r)))))
    : empty("No tickets yet."));
}

views.knowledge = async (root, id) => {
  if (id) {
    const doc = await api(`/knowledge/${id}`);
    root.append(head(doc.title, `Added ${when(doc.created_at)}`, h("a", { class: "btn", href: "#knowledge" }, "All documents")),
      h("section", { class: "panel" }, h("pre", { style: "max-height:70vh" }, doc.content)));
    return;
  }
  const docs = await api("/knowledge");
  const title = h("input", { maxlength: 200 });
  const content = h("textarea", { rows: 7 });
  const file = h("input", { type: "file", accept: ".pdf,.docx,.txt,.md,.csv,.json,.log,.eml", onchange: async () => {
    if (!file.files[0]) return;
    const form = new FormData();
    form.append("file", file.files[0]);
    try {
      const out = await api("/documents", { method: "POST", form });
      content.value = out.text; title.value = out.filename;
      if (out.truncated) toast("Only the first 40,000 characters were loaded");
    } catch (err) { toast(err.message, "error"); }
  } });
  const question = h("input", { placeholder: "Ask a question about your documents", "aria-label": "Question" });
  const answer = h("div");
  root.append(head("Knowledge base", "Agents and support drafts search these documents."),
    h("div", { class: "cols" },
      h("section", { class: "panel" }, h("h2", {}, "Ask your documents"), question, h("div", { class: "row", style: "margin-top:9px" },
        action("Ask", async () => {
          answer.replaceChildren(h("div", { class: "loading" }));
          try {
            const out = await api("/knowledge/ask", { method: "POST", body: { question: question.value } });
            answer.replaceChildren(h("pre", {}, out.text), ...out.sources.map((s) => h("p", {}, `[${s.n}] `, h("a", { href: `#knowledge/${s.id}` }, s.title))));
          } catch (err) { answer.replaceChildren(h("p", { class: "status failed" }, err.message)); }
        }, "primary"),
        action("Search only", async () => {
          const hits = await api(`/knowledge/search?q=${encodeURIComponent(question.value)}`);
          answer.replaceChildren(...(hits.length ? hits.map((x) => h("div", {}, h("h3", {}, h("a", { href: `#knowledge/${x.doc_id}` }, x.title)), h("pre", {}, x.text))) : [empty("No matching passages.")]));
        })), answer),
      canEdit() ? h("section", { class: "panel" }, h("h2", {}, "Add a document"), field("From a file (max 5 MB)", file), field("Title", title), field("Text", content),
        action("Add to knowledge base", async () => {
          await api("/knowledge", { method: "POST", body: { title: title.value, content: content.value } });
          toast("Document indexed"); render();
        }, "primary")) : ""),
    h("section", { class: "panel", style: "margin-top:16px" }, h("h2", {}, "Documents"), docs.length ? table(["Title", "Characters", "Added", ""], docs.map((d) => h("tr", {},
      h("td", {}, h("a", { href: `#knowledge/${d.id}` }, d.title)), h("td", {}, d.characters.toLocaleString()), h("td", {}, when(d.created_at)),
      h("td", {}, canEdit() ? action("Delete", async () => { if (confirm("Delete this document?")) { await api(`/knowledge/${d.id}`, { method: "DELETE" }); render(); } }, "small danger") : ""))))
      : empty("No documents yet.")));
};

/* One chat component, used by the assistant page and the side panel. */
function chatBox({ conversationId = null, messages = [], page = () => "", knowledge = true } = {}) {
  let id = conversationId;
  const bubble = (role, content) => h("div", { class: `msg ${role === "user" ? "user" : ""}` }, content);
  const thread = h("div", { class: "thread", "aria-live": "polite" }, messages.length ? messages.map((m) => bubble(m.role, m.content)) : empty("Ask about automations, or about your documents."));
  const input = h("textarea", { rows: 3, maxlength: 8000, "aria-label": "Message", placeholder: "Type a message" });
  const use = h("input", { type: "checkbox" });
  use.checked = knowledge;
  const send = async () => {
    const message = input.value.trim();
    if (!message) return;
    thread.querySelector(".empty")?.remove();
    const mine = bubble("user", message), wait = h("div", { class: "loading" });
    thread.append(mine, wait);
    input.value = "";
    try {
      const out = await api("/chat", { method: "POST", body: { message, conversation_id: id, use_knowledge: use.checked, page: page() } });
      id = out.conversation_id;
      thread.append(bubble("assistant", out.reply + (out.sources.length ? `\n\nSources: ${out.sources.join(", ")}` : "")));
    } catch (err) {
      mine.remove(); input.value = message;
      thread.append(h("p", { class: "status failed" }, err.message));
    }
    wait.remove();
    thread.scrollTop = thread.scrollHeight;
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  return [thread, h("label", { class: "check" }, use, "Use the knowledge base"), input, action("Send", send, "primary")];
}

views.assistant = async (root, arg) => {
  const tabs = tabsFor([["assistant", "Chat"], ["assistant/tools", "Text tools"]], arg === "tools" ? "assistant/tools" : "assistant");
  root.append(tabs);
  if (arg === "tools") return textTools(root);
  const convo = arg ? await api(`/conversations/${arg}`) : null;
  root.append(head("AI assistant", convo ? convo.title : "A new conversation.", convo ? h("a", { class: "btn", href: "#assistant" }, "New conversation") : "", h("a", { class: "btn", href: "#conversations" }, "History")),
    h("section", { class: "panel stack", style: "height:min(66vh,640px)" }, chatBox({ conversationId: convo?.id, messages: convo?.messages || [] })));
};

views.conversations = async (root) => {
  const list = await api("/conversations");
  root.append(head("Conversations", "Your saved assistant chats.", h("a", { class: "btn primary", href: "#assistant" }, "New conversation")),
    h("section", { class: "panel" }, list.length ? table(["Title", "Messages", "Updated", ""], list.map((c) => h("tr", {},
      h("td", {}, h("a", { href: `#assistant/${c.id}` }, c.title)), h("td", {}, String(c.messages)), h("td", {}, when(c.updated_at)),
      h("td", {}, action("Delete", async () => { if (confirm("Delete this conversation?")) { await api(`/conversations/${c.id}`, { method: "DELETE" }); render(); } }, "small danger")))))
      : empty("No conversations yet.")));
};
