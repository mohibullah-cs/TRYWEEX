"use strict";
/* Automation marketplace: search, categories, preview, install and manage templates. */
views.marketplace = async (root) => {
  const [templates, types] = await Promise.all([api("/templates"), api("/node-types")]);
  const categories = ["All", ...new Set(templates.map((t) => t.category))];
  let category = "All", query = "";
  const grid = h("div", { class: "market" });
  const chips = h("div", { class: "chips" });
  const steps = (t) => t.definition.nodes.map((n) => n.name);

  const install = async (t) => {
    const saved = await api(`/templates/${t.id}/install`, { method: "POST", body: {} });
    $("#dialog").close();
    toast("Installed. Customize it, then test safely.");
    location.hash = `builder/${saved.id}`;
  };
  const preview = (t) => openDialog(h("h2", {}, t.name), h("p", { class: "muted", style: "margin:6px 0 14px" }, t.description),
    h("ol", { class: "steps" }, t.definition.nodes.map((n) => h("li", {}, h("h3", {}, n.name), h("p", { class: "muted" }, types[n.type].label)))),
    h("p", { style: "margin-bottom:12px" }, t.requires.length ? `Needs: ${t.requires.join(", ")}` : "Needs no credentials."),
    canEdit() ? action("Install and customize", () => install(t), "primary") : "");

  const COLORS = { Support: "#ff7a7e", Productivity: "#6ea8ff", Sales: "#6ea8ff", Marketing: "#ff7a7e", Finance: "#6ea8ff", Operations: "#ff7a7e" };
  const card = (t) => h("article", { class: "product", style: `--c:${COLORS[t.category]}` },
    h("div", { class: "cover" }, h("span", { class: "pill" }, t.category), h("h3", {}, t.name),
      h("ol", { class: "flow", "aria-label": "Steps" }, steps(t).slice(0, 3).map((s) => h("li", {}, s)))),
    h("div", { class: "info" }, h("p", {}, t.description),
      h("small", { class: "muted" }, `${t.definition.nodes.length} steps. ${t.requires.length ? `Needs ${t.requires.join(", ")}` : "No credentials needed"}`),
      t.installed ? h("small", { class: "status ready" }, `Installed ${t.installed} time${t.installed === 1 ? "" : "s"}`) : "",
      h("div", { class: "row", style: "justify-content:space-between" }, action("Preview", async () => preview(t), "small"),
        canEdit() ? action("Install", () => install(t), "small solid") : "")));

  const paint = () => {
    const found = templates.filter((t) => (category === "All" || t.category === category)
      && `${t.name} ${t.description} ${steps(t).join(" ")}`.toLowerCase().includes(query));
    chips.replaceChildren(...categories.map((c) => h("button", { type: "button", class: "chip", "aria-pressed": String(c === category), onclick: () => { category = c; paint(); } }, c)));
    grid.replaceChildren(...(found.length ? found.map(card) : [empty("No template matches. Try another word or category.")]));
  };
  const search = h("input", { type: "search", "aria-label": "Search templates", placeholder: "Search workflows by title or description", oninput: (e) => { query = e.target.value.trim().toLowerCase(); paint(); } });
  root.append(h("section", { class: "market-hero" }, h("h1", {}, "Find your perfect workflow"),
    h("p", { class: "muted" }, "Preview a ready-made automation, install it, then make it yours."), search,
    h("div", { class: "stats" }, [`${templates.length} templates`, `${categories.length - 1} categories`,
      `${templates.filter((t) => !t.requires.length).length} need no credentials`].map((s) => h("span", {}, s)))),
  chips, grid);
  paint();
};
