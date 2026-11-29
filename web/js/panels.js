/* Read-only organization panels: groups grid and tag cloud (spec §6-§7). */

import { api } from "./api.js";
import { clear, el, icon } from "./dom.js";
import { navigate } from "./router.js";
import { notify } from "./toast.js";

let panelEl = null;

export function init(node) {
  panelEl = node;
}

export function hide() {
  if (!panelEl) return;
  panelEl.hidden = true;
  clear(panelEl);
}

export async function showGroups() {
  const body = start("Groups", "Groups collect related materials. A material can belong to many groups at once.", showGroups);
  try {
    const payload = await api.groups("limit=500");
    clear(body);
    if (!payload.groups.length) {
      body.append(empty("groups", "No groups yet", "Create a group when you want to keep a set of materials together."));
      return;
    }
    const grid = el("div", { class: "panel-grid" });
    for (const group of payload.groups) grid.append(groupTile(group));
    body.append(count(payload.total, "group"), grid);
  } catch (error) {
    failed(body, error, showGroups);
  }
}

export async function showTags() {
  const body = start("Tags", "Tags are free-form labels. Click a tag to open a feed scoped to it.", showTags);
  try {
    const payload = await api.tags("limit=500&sort=popular");
    clear(body);
    if (!payload.tags.length) {
      body.append(empty("tags", "No tags yet", "Add tags from the viewer of any material to build this cloud."));
      return;
    }
    const cloud = el("div", { class: "tag-cloud" });
    for (const tag of payload.tags) {
      cloud.append(
        el("button", { class: "tag-pill", type: "button", onclick: () => navigate(`/tags/${tag.id}`) }, [
          el("span", { text: tag.name }),
          el("span", { class: "count", text: String(tag.count) }),
        ])
      );
    }
    body.append(count(payload.total, "tag"), cloud);
  } catch (error) {
    failed(body, error, showTags);
  }
}

// ------------------------------------------------------------------ scope data
export async function scopeInfo(scope, id) {
  if (scope === "group") {
    const group = await api.group(id);
    return { title: group.name, description: group.description, count: group.item_count, kind: "group" };
  }
  if (scope === "tag") {
    const tag = await api.tag(id);
    return { title: tag.name, description: "", count: tag.count, kind: "tag" };
  }
  return { title: "", description: "", count: null, kind: scope };
}

// --------------------------------------------------------------------- builders
function start(title, hint, reload) {
  if (!panelEl) return null;
  panelEl.hidden = false;
  clear(panelEl);
  panelEl.append(el("div", { class: "panel-head" }, [el("h1", { text: title })]));
  if (hint) panelEl.append(el("p", { class: "tile-muted", text: hint }));
  const body = el("div", { class: "panel-body" }, [el("div", { class: "spinner" })]);
  panelEl.append(el("div", { class: "panel-actions" }, reloadButton(reload)), body);
  return body;
}

function reloadButton(reload) {
  return el("button", { class: "button ghost small", type: "button", onclick: () => reload() }, [icon("settings", "small"), "Reload"]);
}

function groupTile(group) {
  const open = () => navigate(`/groups/${group.id}`);
  const cover = el("div", { class: "tile-cover", role: "link", tabindex: "0", "aria-label": `Open group ${group.name}` });
  if (group.cover_thumb_url) {
    cover.append(el("img", { src: group.cover_thumb_url, alt: "", loading: "lazy", decoding: "async" }));
  } else {
    cover.append(el("div", { class: "tile-cover-empty" }, icon("groups")));
  }
  cover.addEventListener("click", open);
  cover.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open();
    }
  });

  const actions = el("div", { class: "tile-actions" }, [
    el("button", { class: "button small", type: "button", onclick: open }, "Open"),
  ]);

  return el("div", { class: "tile" }, [
    cover,
    el("div", { class: "tile-body" }, [
      el("div", { class: "tile-title", text: group.name }),
      el("div", { class: "tile-muted", text: `${group.item_count} material${group.item_count === 1 ? "" : "s"}` }),
      group.description ? el("div", { class: "tile-muted", text: group.description }) : null,
      actions,
    ]),
  ]);
}

function count(total, noun) {
  return el("div", { class: "tile-muted", text: `${total} ${noun}${total === 1 ? "" : "s"}` });
}

function empty(iconName, title, text) {
  return el("div", { class: "empty" }, [
    el("div", { class: "empty-art" }, icon(iconName)),
    el("h2", { text: title }),
    el("p", { text: text }),
  ]);
}

function failed(body, error, reload) {
  clear(body);
  body.append(el("div", { class: "empty" }, [
    el("div", { class: "empty-art" }, icon("settings")),
    el("h2", { text: "Could not load this view" }),
    el("p", { text: error.message }),
    el("div", { class: "modal-actions" }, el("button", { class: "button", type: "button", onclick: () => reload() }, "Try again")),
  ]));
  notify.error(error.message);
}
