/* Application boot: session, routing, filters, shortcuts (spec §3, §8, §10). */

import { api, clearCredentials, hasStoredCredentials, onSetupRequired, onUnauthorized, setCredentials } from "./api.js";
import { EVENTS, on } from "./bus.js";
import { clear, debounce, el, formatBytes, icon } from "./dom.js";
import * as feed from "./feed.js";
import { closeTopModal, isModalOpen, openModal } from "./modal.js";
import * as panels from "./panels.js";
import { currentRoute, navigate, onRoute } from "./router.js";
import { loadSession, loadSettings, loadStats, state } from "./state.js";
import { currentMode, nextMode } from "./theme.js";
import { isSetupOpen, openSetup } from "./setup.js";
import { notify } from "./toast.js";
import { closeViewer, currentItemId, isViewerOpen, openViewer } from "./viewer.js";
import { isUploadFormOpen, openUploadForm } from "./upload.js";

const els = {
  sidebar: document.getElementById("sidebar"),
  footer: document.getElementById("app-footer"),
  stats: document.getElementById("footer-stats"),
  menuToggle: document.getElementById("menu-toggle"),
  searchForm: document.getElementById("search-form"),
  searchInput: document.getElementById("search-input"),
  searchClear: document.getElementById("search-clear"),
  typeFilter: document.getElementById("type-filter"),
  sortSelect: document.getElementById("sort-select"),
  resetFilters: document.getElementById("reset-filters"),
  activeFilter: document.getElementById("active-filter"),
  feedView: document.getElementById("feed-view"),
  panelView: document.getElementById("panel-view"),
  addButton: document.getElementById("add-button"),
  themeToggle: document.getElementById("theme-toggle"),
  userButton: document.getElementById("user-button"),
};

let lastViewKey = null;
let viewHash = currentRoute().name === "item" ? "#/" : hashOf(currentRoute());
let loginOpen = false;

// ------------------------------------------------------------------------ boot
async function boot() {
  panels.init(els.panelView);
  wireControls();
  wireBus();
  wireDropTarget();
  syncTheme();
  onRoute((route) => {
    applyRoute(route);
  });

  try {
    state.health = await api.health();
  } catch (error) {
    notify.error(error.message);
  }

  let authorized = false;
  try {
    authorized = await ensureSession();
  } catch (error) {
    notify.error(error.message);
    return;
  }
  if (!authorized) return;

  try {
    await loadSettings();
  } catch (error) {
    notify.error(error.message);
  }

  syncFilterControls();
  await applyRoute(currentRoute());
  refreshStats();
}

async function ensureSession() {
  const session = await loadSession();
  if (session.setup_required) {
    // An instance nobody has configured has no feed to show: the first-run window
    // is the whole application at this point, and booting stops here.
    openSetup();
    return false;
  }
  if (!session.auth_enabled || session.authenticated) return true;
  requireLogin(hasStoredCredentials() ? "The saved credentials were rejected by the server." : "");
  return false;
}

// ---------------------------------------------------------------------- views
function hashOf(route) {
  return `#${route.path || "/"}`;
}

function applyRoute(route) {
  if (route.name === "item") {
    if (isViewerOpen()) {
      if (currentItemId() !== route.id) openViewer(route.id);
      return;
    }
    openViewer(route.id, { ids: feed.orderedIds(), restoreHash: viewHash });
    return;
  }

  if (isViewerOpen()) closeViewer();
  viewHash = hashOf(route);
  closeNav();
  setActiveNav(route);
  document.title = documentTitle(route);

  if (route.name === "groups") {
    openPanel();
    panels.showGroups();
    return;
  }
  if (route.name === "tags") {
    openPanel();
    panels.showTags();
    return;
  }
  if (route.name === "favorites") {
    openFeed({ scope: "favorites", id: null }, "favorites");
    return;
  }
  if (route.name === "group") {
    openFeed({ scope: "group", id: route.id }, `group:${route.id}`);
    return;
  }
  if (route.name === "ungrouped") {
    openFeed({ scope: "ungrouped", id: null }, "ungrouped");
    return;
  }
  if (route.name === "tag") {
    openFeed({ scope: "tag", id: route.id }, `tag:${route.id}`);
    return;
  }
  if (route.name === "settings") {
    openPanel();
    panels.showSettings();
    return;
  }
  openFeed({ scope: "all", id: null }, "all");
}

function openFeed({ scope, id }, key) {
  els.feedView.hidden = false;
  panels.hide();
  const mustReload = key !== lastViewKey;
  lastViewKey = key;
  state.filters.favorite = scope === "favorites";
  feed.setContext({ scope, id });
  renderScopeBar(scope, id);
  if (mustReload) feed.reset();
}

function openPanel() {
  els.feedView.hidden = true;
  lastViewKey = null;
  els.activeFilter.hidden = true;
  clear(els.activeFilter);
}

function documentTitle(route) {
  const labels = { home: "Library", favorites: "Favorites", groups: "Groups", ungrouped: "No group", tags: "Tags", item: "Material" };
  const label = labels[route.name];
  return label ? `${label} · PromptDB` : "PromptDB — AI prompt library";
}

function setActiveNav(route) {
  const path = route.path || "/";
  for (const link of els.sidebar.querySelectorAll(".nav-item")) {
    const href = link.getAttribute("href").replace(/^#/, "");
    // Opening a card belongs to the library entry only: matching every link left
    // the whole rail flagged at once.
    const active = href === path || (href !== "/" && path.startsWith(href)) || (route.name === "item" && href === "/");
    link.classList.toggle("is-active", active);
  }
}

// --------------------------------------------------------- scoped feed headers
async function renderScopeBar(scope, id) {
  const bar = els.activeFilter;
  clear(bar);
  const parts = [];

  if (scope === "favorites") {
    parts.push(labelled("heart", "Favorites"));
    const stats = state.stats;
    if (stats) parts.push(muted(`${stats.favorites} saved`));
  } else if (scope === "ungrouped") {
    parts.push(labelled("archive", "No group"));
    const stats = state.stats;
    if (stats) parts.push(muted(`${stats.ungrouped} without a group`));
    parts.push(link("All groups", "#/groups"));
  } else if (scope === "group" || scope === "tag") {
    try {
      const info = await panels.scopeInfo(scope, id);
      const context = feed.getContext();
      if (context.scope !== scope || context.id !== id) return;
      parts.push(labelled(scope === "group" ? "groups" : "tags", info.kind === "group" ? "Group" : "Tag", info.title));
      if (info.count !== null) parts.push(muted(`${info.count} material${info.count === 1 ? "" : "s"}`));
      parts.push(link(scope === "group" ? "All groups" : "All tags", scope === "group" ? "#/groups" : "#/tags"));
    } catch (error) {
      notify.error(error.message);
    }
  }

  if (state.filters.type) parts.push(muted(state.filters.type === "image" ? "Images only" : "Videos only"));
  if (state.filters.q) parts.push(muted(`Search: “${state.filters.q}”`));

  if (!parts.length) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  for (const part of parts) bar.append(part);
}

function labelled(iconName, kind, title) {
  const wrapper = el("span", { class: "filter-label" }, [icon(iconName, "small"), el("span", { text: `${kind}:` })]);
  if (title) wrapper.append(el("strong", { text: title }));
  return wrapper;
}

function muted(text) {
  return el("span", { class: "filter-muted", text });
}

function link(text, href) {
  return el("a", { href, text });
}

// ---------------------------------------------------------------------- filters
function wireControls() {
  const searchNow = debounce(() => applySearch(els.searchInput.value), 250);

  els.searchInput.addEventListener("input", () => {
    els.searchClear.hidden = !els.searchInput.value;
    searchNow();
  });
  els.searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    searchNow.cancel();
    applySearch(els.searchInput.value);
  });
  els.searchClear.addEventListener("click", () => {
    els.searchInput.value = "";
    els.searchClear.hidden = true;
    applySearch("");
  });

  els.typeFilter.addEventListener("click", (event) => {
    const chip = event.target.closest(".chip");
    if (!chip) return;
    const type = chip.dataset.type || "";
    if (type === state.filters.type) return;
    state.filters.type = type;
    syncFilterControls();
    const context = feed.getContext();
    renderScopeBar(context.scope, context.id);
    feed.reset();
  });

  els.sortSelect.addEventListener("change", () => {
    state.filters.sort = els.sortSelect.value;
    syncFilterControls();
    feed.reset();
  });

  els.resetFilters.addEventListener("click", () => {
    els.searchInput.value = "";
    state.filters.q = "";
    state.filters.type = "";
    state.filters.sort = "created_desc";
    syncFilterControls();
    const context = feed.getContext();
    renderScopeBar(context.scope, context.id);
    feed.reset();
  });

  els.addButton.addEventListener("click", () => addFiles());
  els.themeToggle.addEventListener("click", () => {
    nextMode();
    syncTheme();
  });
  els.userButton.addEventListener("click", () => showAccount());
  els.menuToggle.addEventListener("click", () => {
    const open = !document.body.classList.contains("nav-open");
    document.body.classList.toggle("nav-open", open);
    els.menuToggle.setAttribute("aria-expanded", open ? "true" : "false");
  });

  document.addEventListener("click", (event) => {
    if (!document.body.classList.contains("nav-open")) return;
    if (event.target.closest("#sidebar") || event.target.closest("#menu-toggle")) return;
    closeNav();
  });

  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (isModalOpen()) {
        // The window that configures the instance cannot be dismissed: there is
        // nothing behind it.
        if (isSetupOpen()) return;
        closeTopModal();
        return;
      }
      closeNav();
      return;
    }
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement && document.activeElement.tagName) || "");
    if (event.key === "/" && !typing) {
      event.preventDefault();
      els.searchInput.focus();
      els.searchInput.select();
    }
    if ((event.key === "n" || event.key === "a") && !typing && !isModalOpen()) {
      event.preventDefault();
      addFiles();
    }
  });
}

function applySearch(value) {
  const query = String(value || "").trim();
  if (query === state.filters.q) return;
  state.filters.q = query;
  syncFilterControls();
  const context = feed.getContext();
  renderScopeBar(context.scope, context.id);
  feed.reset();
}

function syncFilterControls() {
  for (const chip of els.typeFilter.querySelectorAll(".chip")) {
    chip.setAttribute("aria-pressed", (chip.dataset.type || "") === state.filters.type ? "true" : "false");
  }
  els.sortSelect.value = state.filters.sort;
  const dirty = Boolean(state.filters.q) || Boolean(state.filters.type) || state.filters.sort !== "created_desc";
  els.resetFilters.hidden = !dirty;
}

function syncTheme() {
  const mode = currentMode();
  els.themeToggle.setAttribute("aria-label", `Theme: ${mode} (click to change)`);
  els.themeToggle.title = `Theme: ${mode}`;
}

function closeNav() {
  document.body.classList.remove("nav-open");
  els.menuToggle.setAttribute("aria-expanded", "false");
}

// ------------------------------------------------------------------------ stats
async function refreshStats() {
  try {
    await loadStats();
  } catch (error) {
    return;
  }
  renderStats();
}

function renderStats() {
  const stats = state.stats;
  clear(els.stats);
  els.footer.hidden = !stats;
  if (!stats) return;
  const rows = [
    ["Materials", stats.items],
    ["Favorites", stats.favorites],
    ["Groups", stats.groups],
    ["Tags", stats.tags],
  ];
  for (const [label, value] of rows) {
    els.stats.append(el("div", { class: "stat-row" }, [el("span", { text: label }), el("strong", { text: String(value) })]));
  }
  // Storage is the only figure with an exact size, so it reads better on the
  // far side of the bar than as a fifth item in the group.
  if (stats.storage) {
    const tail = el("div", { class: "stat-row stat-tail" }, [el("span", { text: "On disk" }), el("strong", { text: formatBytes(stats.storage.total_bytes) })]);
    els.stats.append(tail);
  }
  navCount("#/favorites", stats.favorites);
  navCount("#/groups", stats.groups);
  navCount("#/tags", stats.tags);
}

function navCount(href, value) {
  const link = els.sidebar.querySelector(`[href="${href}"]`);
  if (!link) return;
  const existing = link.querySelector(".count");
  if (existing) existing.remove();
  if (value) link.append(el("span", { class: "count", text: String(value) }));
}

// ------------------------------------------------------------------ add files
function addFiles(files = []) {
  openUploadForm(files);
}

function wireDropTarget() {
  const overlay = el("div", { class: "drop-target" }, [
    el("div", { class: "drop-target-card" }, [icon("plus"), el("span", { text: "Drop files to add them to the library" })]),
  ]);
  document.body.append(overlay);

  const hasFiles = (event) => Boolean(event.dataTransfer) && Array.from(event.dataTransfer.types || []).includes("Files");
  document.addEventListener("dragover", (event) => {
    if (!hasFiles(event) || isUploadFormOpen()) return;
    event.preventDefault();
    overlay.classList.add("is-over");
  });
  document.addEventListener("dragleave", (event) => {
    if (event.relatedTarget === null) overlay.classList.remove("is-over");
  });
  document.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    overlay.classList.remove("is-over");
    if (isUploadFormOpen()) return;
    event.preventDefault();
    addFiles([...event.dataTransfer.files]);
  });
}

// ---------------------------------------------------------------- session ui
function requireLogin(message = "") {
  if (loginOpen || isModalOpen()) return;
  loginOpen = true;
  const titleId = "login-title";
  const userField = el("input", {
    type: "text",
    name: "username",
    autocomplete: "username",
    value: (state.session && state.session.username) || "admin",
    "data-autofocus": "",
  });
  const passField = el("input", { type: "password", name: "password", autocomplete: "current-password" });
  const errorEl = el("p", { class: "field-error", hidden: true });
  const submit = el("button", { class: "button primary", type: "submit", text: "Sign in" });

  const form = el("form", { class: "inline-form", onsubmit: submitLogin }, [
    el("div", { class: "field" }, [el("label", { text: "Username" }), userField]),
    el("div", { class: "field" }, [el("label", { text: "Password" }), passField]),
    errorEl,
    el("div", { class: "modal-actions" }, submit),
  ]);

  const node = el("div", { class: "login" }, [
    el("h2", { id: titleId, text: "Sign in to PromptDB" }),
    el("div", { class: "modal-body" }, [
      el("p", { text: message || "This library is protected. Enter the credentials configured on the server." }),
      form,
    ]),
  ]);
  form._error = errorEl;
  form._submit = submit;
  form._fields = { userField, passField };
  openModal(node, {
    dismissible: false,
    labelledBy: titleId,
    onClose: () => {
      loginOpen = false;
    },
  });
}

async function submitLogin(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const { userField, passField } = form._fields;
  const username = userField.value.trim();
  const password = passField.value;
  form._submit.disabled = true;
  try {
    await api.login(username, password);
    setCredentials(username, password);
    window.location.reload();
  } catch (error) {
    form._error.hidden = false;
    form._error.textContent = error.status === 401 ? "Wrong username or password." : error.message;
    form._submit.disabled = false;
    passField.focus();
    passField.select();
  }
}

function showAccount() {
  const accountId = "account-title";
  const session = state.session || {};
  const health = state.health || {};
  const rows = [
    ["Signed in as", session.username || "—"],
    ["Authentication", session.auth_enabled ? "HTTP Basic + session cookie" : "disabled"],
    ["Server", health.version ? `PromptDB ${health.version}` : "—"],
    ["Search engine", health.search_engine === "fts5" ? "SQLite FTS5" : "LIKE fallback"],
  ];
  if (state.stats && state.stats.storage) rows.push(["Library on disk", formatBytes(state.stats.storage.total_bytes)]);

  const list = el("dl", { class: "kv" });
  for (const [label, value] of rows) list.append(el("dt", { text: label }), el("dd", { text: String(value) }));

  const actions = el("div", { class: "modal-actions" });
  if (session.auth_enabled) {
    actions.append(el("button", { class: "button danger", type: "button", onclick: signOut }, [icon("logout", "small"), "Sign out"]));
  }
  actions.append(el("button", { class: "button", type: "button", onclick: () => closeTopModal() }, "Close"));

  openModal(el("div", { class: "modal" }, [
    el("div", { class: "modal-head" }, [el("h2", { id: accountId, text: "Account" })]),
    el("div", { class: "modal-body" }, list),
    actions,
  ]), { labelledBy: accountId });
}

async function signOut() {
  try {
    await api.logout();
    clearCredentials();
    window.location.reload();
  } catch (error) {
    notify.error(error.message);
  }
}

// ----------------------------------------------------------------- bus wiring
function wireBus() {
  on(EVENTS.openItem, ({ id }) => {
    if (isViewerOpen() || !id) return;
    openViewer(id, { ids: feed.orderedIds(), restoreHash: viewHash });
  });
  on(EVENTS.itemUpdated, ({ item }) => feed.updateItem(item));
  on(EVENTS.itemRemoved, ({ id }) => feed.removeItem(id));
  on(EVENTS.requestAdd, () => addFiles());
  on(EVENTS.requestReload, (detail) => {
    if (detail.clearFilters) {
      els.searchInput.value = "";
      state.filters.q = "";
      state.filters.type = "";
      syncFilterControls();
      const context = feed.getContext();
      renderScopeBar(context.scope, context.id);
    }
    feed.reset();
  });
  on(EVENTS.dataChanged, () => refreshStats());
  onUnauthorized(() => {
    if (state.session && state.session.auth_enabled) requireLogin("Your session expired — sign in again.");
  });
  onSetupRequired(() => {
    openSetup();
  });
}

boot();
