"use strict";
/* Sidebar, global search, notifications and the contextual AI panel. */
(() => {
  const ICONS = { overview: "M3 11l9-7 9 7v9H3z", assistant: "M4 5h16v11H9l-5 4z", agents: "M12 3v3M6 7h12v11H6zM9 11h.01M15 11h.01M9 15h6",
    automation: "M5 6h5v5H5zM14 13h5v5h-5zM10 8h6v5", "builder/new": "M12 5v14M5 12h14", marketplace: "M4 9l1-5h14l1 5M4 9v11h16V9M9 20v-6h6v6", support: "M4 13v-2a8 8 0 0116 0v2M4 13h4v5H4zM16 13h4v5h-4z",
    crm: "M12 12a4 4 0 100-8 4 4 0 000 8zM4 20c1-5 15-5 16 0", tasks: "M4 6l2 2 3-4M11 6h9M4 14l2 2 3-4M11 14h9", knowledge: "M5 4h13v16H6a1 1 0 01-1-1zM9 8h5M9 12h5",
    conversations: "M3 5h13v9H8l-5 4zM19 9h2v10l-4-3h-6", approvals: "M12 3l8 3v6c0 5-4 8-8 9-4-1-8-4-8-9V6zM8 12l3 3 5-6", analytics: "M4 20V10M10 20V4M16 20v-7M21 20H3",
    integrations: "M9 3v5M15 3v5M6 8h12v4a6 6 0 01-12 0zM12 18v3", activity: "M3 12h4l3-8 4 16 3-8h4", settings: "M4 7h9M19 7h1M16 4v6M4 17h1M11 17h9M8 14v6", about: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 11v6M12 7h.01" };
  const NAMES = { overview: "Overview", assistant: "AI Assistant", agents: "AI Agents", automation: "Workflow Automation", "builder/new": "Workflow Builder", marketplace: "Marketplace", support: "Customer Support",
    crm: "CRM", tasks: "Tasks & Projects", knowledge: "Knowledge Base", conversations: "Conversations", approvals: "Approvals", analytics: "Analytics",
    integrations: "Integrations", activity: "Activity Logs", settings: "Settings", about: "About TRYWEEX" };
  const shell = $("#shell");
  $("#nav").append(...Object.entries(NAMES).map(([key, name]) => h("a", { href: `#${key}`, title: name },
    h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("path", { d: ICONS[key] })), h("span", { class: "word" }, name),
    key === "approvals" ? h("span", { class: "badge", id: "badge", hidden: true }) : null)));

  const store = { get(k) { try { return localStorage.getItem(k); } catch { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch {} } };
  shell.classList.toggle("collapsed", store.get("tw_collapsed") === "1");
  $("#menu").addEventListener("click", () => {
    if (matchMedia("(max-width:860px)").matches) shell.classList.toggle("menu-open");
    else store.set("tw_collapsed", shell.classList.toggle("collapsed") ? "1" : "0");
  });

  const results = $("#results"), search = $("#search");
  let timer, seq = 0;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    const mine = ++seq;
    timer = setTimeout(async () => {
      const q = search.value.trim();
      if (q.length < 2) { results.hidden = true; return; }
      try {
        const found = await api(`/search?q=${encodeURIComponent(q)}`);
        if (mine !== seq) return;
        results.replaceChildren(...(found.length ? found.map((r) => h("a", { href: r.link }, r.title, h("small", {}, r.type))) : [empty("No matches.")]));
        results.hidden = false;
      } catch (err) { toast(err.message, "error"); }
    }, 250);
  });

  const notes = $("#notes"), unread = $("#unread");
  window.refreshNotifications = async () => {
    try {
      const data = await api("/notifications");
      unread.textContent = data.unread; unread.hidden = !data.unread;
      notes.replaceChildren(...(data.items.length ? data.items.map((n) => h("a", { href: n.link, class: n.is_read ? "" : "unread" }, n.title, h("small", {}, when(n.created_at)))) : [empty("No notifications.")]));
    } catch {}
  };
  $("#bell").addEventListener("click", async () => {
    notes.hidden = !notes.hidden;
    if (notes.hidden) return;
    await window.refreshNotifications();
    if (canEdit()) await api("/notifications/read", { method: "POST", body: {} }).catch(() => {});
    unread.hidden = true;
  });
  setInterval(() => { if (me && token.get()) window.refreshNotifications(); }, 20000);

  const ai = $("#ai"), toggle = $("#aiToggle");
  const setPanel = (open) => {
    shell.classList.toggle("ai-open", open);
    toggle.setAttribute("aria-pressed", String(open));
    if (open && !ai.children.length) {
      ai.append(h("div", { class: "row", style: "justify-content:space-between" }, h("h2", {}, "Ask AI"), h("button", { type: "button", class: "small", onclick: () => setPanel(false) }, "Close")),
        ...chatBox({ page: () => (location.hash.slice(1) || "overview").split("/")[0], knowledge: false }));
    }
  };
  toggle.addEventListener("click", () => setPanel(!shell.classList.contains("ai-open")));
  /* Command palette: Ctrl+K or Cmd+K. */
  async function palette() {
    if (!me) return;
    const list = h("div", { class: "palette-list", role: "listbox" });
    const input = h("input", { type: "search", "aria-label": "Command palette", placeholder: "Go to a page or search records" });
    const pages = Object.entries(NAMES).map(([k, title]) => ({ title, type: "Page", link: `#${k}` }));
    let items = pages, active = 0, run = 0;
    const dlg = $("#dialog");
    const open = (item) => { dlg.close(); location.hash = item.link.slice(1); };
    const paint = () => list.replaceChildren(...(items.length ? items.map((item, i) => h("a", { href: item.link, role: "option", "aria-selected": String(i === active),
      onclick: (e) => { e.preventDefault(); open(item); } }, h("span", {}, item.title), h("small", {}, item.type))) : [empty("No matches.")]));
    input.addEventListener("input", async () => {
      const q = input.value.trim(), mine = ++run;
      items = pages.filter((p) => p.title.toLowerCase().includes(q.toLowerCase()));
      active = 0; paint();
      if (q.length < 2) return;
      const found = await api(`/search?q=${encodeURIComponent(q)}`).catch(() => []);
      if (mine === run) { items = [...items, ...found]; paint(); }
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        active = (active + (e.key === "ArrowDown" ? 1 : -1) + items.length) % (items.length || 1);
        paint(); list.children[active]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter" && items[active]) { e.preventDefault(); open(items[active]); }
    });
    dlg.replaceChildren(input, list);
    paint(); dlg.showModal(); input.focus();
  }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (!$("#dialog").open) palette(); }
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".search") || e.target.closest("#results a")) results.hidden = true;
    if (!e.target.closest(".bell") || e.target.closest("#notes a")) notes.hidden = true;
  });
})();
