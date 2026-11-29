import { api } from "./api.js";
import { el } from "./dom.js";

export const state = {
  session: null,
  settings: null,
  stats: null,
  health: null,
  tagNames: null,
  filters: {
    q: "",
    type: "",
    favorite: false,
    sort: "created_desc",
    group: null,
    tag: null,
    model: "",
    hasPrompt: false,
  },
};

const listeners = new Set();

export function onChange(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function emit(kind) {
  for (const listener of listeners) listener(kind);
}

export function pageSize() {
  const value = Number(state.settings && state.settings.items_per_page);
  return Number.isFinite(value) && value > 0 ? value : 60;
}

export function thumbnailEdge() {
  const value = Number(state.settings && state.settings.thumbnail_max_edge);
  return Number.isFinite(value) && value > 0 ? value : 480;
}

export async function loadSession() {
  state.session = await api.session();
  return state.session;
}

export async function loadSettings() {
  state.settings = await api.settings();
  emit("settings");
  return state.settings;
}

export async function loadStats() {
  state.stats = await api.stats();
  emit("stats");
  return state.stats;
}

export async function loadTagNames({ force = false } = {}) {
  if (!force && state.tagNames) return state.tagNames;
  try {
    const payload = await api.tags("limit=300&sort=popular");
    state.tagNames = payload.tags.map((tag) => tag.name);
  } catch (error) {
    state.tagNames = state.tagNames || [];
  }
  renderSuggestions("tag-suggestions", state.tagNames);
  return state.tagNames;
}

export function renderSuggestions(id, values) {
  let list = document.getElementById(id);
  if (!list) {
    list = el("datalist", { id });
    document.body.append(list);
  }
  while (list.firstChild) list.removeChild(list.firstChild);
  for (const value of values) list.append(el("option", { value: String(value) }));
  return list;
}

export function resetFilters() {
  Object.assign(state.filters, { q: "", type: "", favorite: false, sort: "created_desc", group: null, tag: null, model: "", hasPrompt: false });
}
