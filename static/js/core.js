"use strict";
/* Shared helpers. All dynamic text goes through textContent, never innerHTML. */
const $ = (sel, root = document) => root.querySelector(sel);
const views = {};
let pollTimer = null;

function h(tag, attrs = {}, ...children) {
  const svg = ["svg", "path", "rect", "text", "g", "circle"].includes(tag);
  const el = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "value") el.dataset.value = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  if (attrs && attrs.value !== undefined && attrs.value !== null) el.value = attrs.value;
  return el;
}

const token = {
  get() { try { return sessionStorage.getItem("tryweex_token") || ""; } catch { return this.mem || ""; } },
  set(v) { this.mem = v; try { sessionStorage.setItem("tryweex_token", v); } catch {} },
};

async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  if (token.get()) headers.Authorization = `Bearer ${token.get()}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(`/api${path}`, { method, headers, body: form || (body !== undefined ? JSON.stringify(body) : undefined) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ")
      : data.detail;
    const err = new Error(detail || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function toast(message, type = "") {
  const el = h("div", { class: `toast ${type}` }, message);
  $("#toasts").append(el);
  setTimeout(() => el.remove(), type ? 7000 : 3500);
}

/* A button that shows it is busy and reports failures. */
function action(label, fn, cls = "") {
  return h("button", { class: cls, type: "button", onclick: async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try { await fn(); } catch (err) { toast(err.message, "error"); }
    btn.disabled = false;
  } }, label);
}

const field = (label, control) => h("label", {}, label, control);
const select = (options, value, onchange) =>
  h("select", { value, onchange }, options.map((o) => Array.isArray(o) ? h("option", { value: o[0] }, o[1]) : h("option", { value: o }, o)));
const pretty = (v) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
const when = (iso) => (iso ? new Date(iso).toLocaleString() : "Not scheduled");
const STATUS = { succeeded: "Succeeded", failed: "Failed", running: "Running", queued: "Queued", waiting_approval: "Waiting for approval", rejected: "Rejected" };
const statusTag = (s) => h("span", { class: `status ${s}` }, STATUS[s] || s);
const head = (title, sub, ...buttons) =>
  h("div", { class: "head" }, h("div", {}, h("h1", {}, title), h("p", { class: "muted" }, sub)), h("div", { class: "row" }, buttons));
const empty = (text, button) => h("div", { class: "empty" }, h("p", {}, text), button);
const table = (cols, rows) => h("div", { class: "table" }, h("table", {},
  h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c)))), h("tbody", {}, rows)));

function openDialog(...content) {
  const dlg = $("#dialog");
  dlg.replaceChildren(...content.flat(), h("div", { class: "row", style: "margin-top:14px" },
    h("button", { type: "button", onclick: () => dlg.close() }, "Close")));
  if (!dlg.open) dlg.showModal();
}

/* Poll only while the current view is on screen. */
function poll(fn, ms) {
  clearTimeout(pollTimer);
  const route = location.hash;
  pollTimer = setTimeout(async () => {
    if (location.hash !== route) return;
    try { await fn(); } catch (err) { toast(err.message, "error"); }
  }, ms);
}

async function updateBadge() {
  try {
    const n = (await api("/approvals")).length;
    const badge = $("#badge");
    if (badge) { badge.textContent = n; badge.hidden = !n; }
  } catch {}
}

let me = null;
const isAdmin = () => me?.role === "admin";
const canEdit = () => me && me.role !== "viewer";

function gate(message) {
  const email = h("input", { type: "email", autocomplete: "username" });
  const password = h("input", { type: "password", autocomplete: "current-password" });
  const key = h("input", { type: "password" });
  const code = h("input", { inputMode: "numeric", autocomplete: "one-time-code", maxLength: 7 });
  const error = h("p", { class: "status failed" });
  $("#main").replaceChildren(h("form", { class: "gate panel view", onsubmit: async (e) => {
    e.preventDefault();
    try {
      if (key.value.trim()) token.set(key.value.trim());
      else {
        const res = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: email.value, password: password.value, code: code.value }) });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Sign-in failed");
        token.set(data.token);
      }
      render();
    } catch (err) { error.textContent = err.message; }
  } }, h("h2", {}, "Sign in to TRYWEEX"), h("p", { class: "muted" }, "Created by Mohib Ullah"), h("p", { class: "muted" }, message),
  field("Email", email), field("Password", password), field("Authenticator code (if you turned on two-step sign-in)", code),
  h("p", { class: "muted" }, "First time, or the server owner? Use the access token instead."),
  field("Access token (ADMIN_TOKEN)", key), error, h("button", { class: "primary" }, "Sign in")));
}

/* Tabs shared by pages with more than one view. */
const tabsFor = (items, current) => h("nav", { class: "seg", "aria-label": "Sections" },
  items.map(([hash, label]) => h("a", { class: "btn small", href: `#${hash}`, "aria-current": hash === current ? "page" : null,
    style: hash === current ? "background:var(--blue);border-color:var(--blue);color:#fff" : null }, label)));
const automationTabs = (current) => tabsFor([["automation", "Workflows"], ["triggers", "Triggers"], ["history", "History"], ["monitoring", "Monitoring"]], current);

/* A validated modal form. fields: [{key,label,kind,options,required}] */
function formDialog(title, fields, values, onSave, submit = "Save") {
  const controls = fields.map((f) => {
    const value = values[f.key] ?? f.default ?? "";
    let control;
    if (f.kind === "select") control = select(f.options, value || null);
    else if (f.kind === "textarea") control = h("textarea", { value });
    else control = h("input", { type: { number: "number", date: "date", password: "password" }[f.kind] || "text",
      value, required: f.required, min: f.kind === "number" ? 0 : null, step: f.kind === "number" ? "any" : null });
    return [f, control];
  });
  const dlg = $("#dialog");
  dlg.replaceChildren(h("form", { onsubmit: async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(controls.map(([f, c]) => [f.key, f.kind === "number" ? Number(c.value || 0) : c.value === "" ? null : c.value]));
    try { await onSave(data); dlg.close(); dlg.replaceChildren(); } catch (err) { toast(err.message, "error"); }
  } }, h("h2", { style: "margin-bottom:14px" }, title), controls.map(([f, c]) => field(f.label, c)),
  h("div", { class: "row" }, h("button", { class: "primary" }, submit),
    h("button", { type: "button", onclick: () => dlg.close() }, "Cancel"))));
  dlg.showModal();
}

let renderId = 0;
async function render() {
  clearTimeout(pollTimer);
  const id = ++renderId;
  let [name, arg] = (location.hash.slice(1) || "overview").split("/");
  if (name === "dashboard") name = "overview";
  const view = views[name] || views.overview;
  const navName = { run: "automation", triggers: "automation", history: "automation", monitoring: "automation" }[name] || name;
  const current = name === "builder" && arg === "new" ? "builder/new" : name === "builder" ? "automation" : navName;
  document.querySelectorAll("#nav a").forEach((a) => a.toggleAttribute("aria-current", false));
  $(`#nav a[href="#${current}"]`)?.setAttribute("aria-current", "page");
  $("#shell").classList.remove("menu-open");
  const box = h("div", { class: "view" }, h("div", { class: "loading", "aria-label": "Loading" }));
  $("#main").replaceChildren(box);
  try {
    me = await api("/me");
    const content = h("div", { class: "view" });
    await view(content, arg);
    if (id !== renderId) return;
    $("#main").replaceChildren(content);
    updateBadge();
    window.refreshNotifications?.();
  } catch (err) {
    if (id !== renderId) return;
    if (err.status === 401 || err.status === 503) gate(err.message);
    else box.replaceChildren(empty(err.message, h("button", { onclick: render }, "Try again")));
  }
}
addEventListener("hashchange", render);
addEventListener("DOMContentLoaded", render);
