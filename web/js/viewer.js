/* Item viewer modal: media, prompt copy, metadata (spec §4). */

import { api } from "./api.js";
import { EVENTS, emit } from "./bus.js";
import { clear, copyText, downloadUrl, el, formatBytes, formatDate, formatDuration, icon } from "./dom.js";
import { openModal } from "./modal.js";
import { loadTagNames } from "./state.js";
import { currentRoute, navigate } from "./router.js";
import { notify } from "./toast.js";

let viewer = null;

export function isViewerOpen() {
  return Boolean(viewer);
}

export function currentItemId() {
  return viewer ? viewer.item.id : null;
}

export async function openViewer(id, { ids = null, restoreHash = null } = {}) {
  if (viewer) {
    await showItem(id);
    return;
  }
  const list = ids && ids.length ? [...ids] : [id];
  const entry = {
    root: el("div", { class: "viewer" }),
    ids: list,
    index: Math.max(0, list.indexOf(id)),
    item: null,
    restoreHash: safeRestoreHash(restoreHash),
    skipHistory: false,
    close: null,
    editing: false,
  };
  viewer = entry;
  entry.close = openModal(entry.root, {
    labelledBy: "viewer-title",
    onClose: () => {
      if (viewer === entry) viewer = null;
      if (!entry.skipHistory && currentRoute().name === "item") navigate(entry.restoreHash, { replace: true });
    },
  });
  renderLoading();
  await load(id);
}

export function closeViewer({ preserveUrl = false } = {}) {
  if (!viewer) return;
  const entry = viewer;
  const target = entry.restoreHash;
  entry.skipHistory = true;
  entry.close();
  if (!preserveUrl && currentRoute().name === "item") navigate(target, { replace: true });
}

export async function showItem(id, { remember = false } = {}) {
  if (!viewer) return;
  const index = viewer.ids.indexOf(id);
  if (index !== -1) viewer.index = index;
  await load(id);
  if (remember) navigate(`/items/${id}`, { replace: true });
}

// --------------------------------------------------------------------- loading
function renderLoading() {
  const entry = viewer;
  if (!entry) return;
  clear(entry.root);
  entry.root.append(el("div", { class: "viewer-side" }, [
    el("div", { class: "viewer-head" }, [el("h2", { id: "viewer-title", text: "Loading material…" })]),
    el("div", { class: "viewer-body" }, [el("div", { class: "spinner" })]),
  ]));
}

async function load(id) {
  try {
    const item = await api.item(id);
    if (!viewer) return;
    viewer.item = item;
    viewer.editing = false;
    render();
  } catch (error) {
    if (!viewer) return;
    notify.error(error.message);
    if (currentItemId() === id) closeViewer();
  }
}

function render() {
  const entry = viewer;
  if (!entry || !entry.item) return;
  const previous = entry.root.querySelector(".viewer-body");
  const scrollTop = previous ? previous.scrollTop : 0;
  clear(entry.root);
  entry.root.append(stageNode(entry.item), sideNode(entry.item));
  const body = entry.root.querySelector(".viewer-body");
  if (body) body.scrollTop = scrollTop;
  if (!entry.editing) {
    const close = entry.root.querySelector("[data-close]");
    if (close) close.focus();
  }
}

function applyDetail(detail) {
  if (!viewer) return;
  viewer.item = detail;
  emit(EVENTS.itemUpdated, { item: detail });
  render();
}

// ------------------------------------------------------------------ media side
function stageNode(item) {
  const stage = el("div", { class: "viewer-stage" });
  const scroll = el("div", { class: "viewer-stage-scroll" });
  const pan = attachPan(stage, scroll);
  let zoomTarget = null;

  if (item.media_type === "video") {
    const video = el("video", { src: item.file_url, controls: "", playsinline: "", preload: "metadata" });
    const poster = item.preview_url || item.thumb_url;
    if (poster) video.setAttribute("poster", poster);
    if (item.width && item.height) video.style.aspectRatio = `${item.width} / ${item.height}`;
    scroll.append(video);
  } else {
    const image = el("img", {
      src: cacheBusted(item.file_url, item.updated_at),
      alt: item.title || `Material ${item.id}`,
      decoding: "async",
      draggable: "false",
    });
    if (item.width && item.height) image.style.aspectRatio = `${item.width} / ${item.height}`;
    image.addEventListener("click", () => {
      if (pan.consumeDrag()) return;
      toggleZoom(stage, image);
    });
    scroll.append(image);
    zoomTarget = image;
  }

  // The controls are a sibling of the scroll box: inside it, an absolutely
  // positioned overlay slides away with zoomed media instead of holding the
  // stage edge.
  stage.append(scroll);
  stage.append(
    el("div", { class: "viewer-stage-bar" }, [
      navButton("left", "Previous material", () => step(-1)),
      el("button", {
        class: "icon-button",
        type: "button",
        title: zoomTarget ? "Toggle full size" : "Zoom is not available for video",
        "aria-label": "Toggle full size",
        disabled: zoomTarget ? null : "",
        onclick: () => zoomTarget && toggleZoom(stage, zoomTarget),
      }, [icon("zoom", "small")]),
      el("button", {
        class: "icon-button",
        type: "button",
        title: "Download original",
        "aria-label": "Download original",
        onclick: () => downloadUrl(`${item.file_url}?download=1`),
      }, [icon("download", "small")]),
      navButton("right", "Next material", () => step(1)),
    ])
  );
  return stage;
}

function navButton(name, label, onClick) {
  return el(
    "button",
    { class: "icon-button", type: "button", title: label, "aria-label": label, onclick: onClick },
    [icon(name, "small")]
  );
}

// A zoomed image usually overflows in one direction only, so its scrollbars
// cannot reach the rest of it: dragging with the left button pans both axes.
// A drag is never mistaken for the click that leaves zoom mode.
function attachPan(stage, scroll) {
  let gesture = null;
  let dragged = false;

  scroll.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || !stage.classList.contains("is-zoomed")) return;
    gesture = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      left: scroll.scrollLeft,
      top: scroll.scrollTop,
    };
  });

  scroll.addEventListener("pointermove", (event) => {
    if (!gesture || event.pointerId !== gesture.id) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    if (!dragged) {
      if (Math.abs(dx) + Math.abs(dy) < 4) return;
      dragged = true;
      stage.classList.add("is-panning");
      scroll.setPointerCapture?.(event.pointerId);
    }
    scroll.scrollLeft = gesture.left - dx;
    scroll.scrollTop = gesture.top - dy;
    event.preventDefault();
  });

  const release = (event) => {
    if (!gesture || event.pointerId !== gesture.id) return;
    if (scroll.hasPointerCapture?.(event.pointerId)) scroll.releasePointerCapture(event.pointerId);
    gesture = null;
    stage.classList.remove("is-panning");
  };

  scroll.addEventListener("pointerup", release);
  scroll.addEventListener("pointercancel", release);

  return {
    consumeDrag() {
      const value = dragged;
      dragged = false;
      return value;
    },
  };
}

function toggleZoom(stage, image) {
  const zoomed = !stage.classList.contains("is-zoomed");
  stage.classList.toggle("is-zoomed", zoomed);
  if (!zoomed) {
    const box = stage.querySelector(".viewer-stage-scroll");
    if (box) {
      box.scrollLeft = 0;
      box.scrollTop = 0;
    }
  }
  if (zoomed) {
    const natural = image.naturalWidth || image.clientWidth * 2;
    image.style.width = `${Math.round(Math.max(image.clientWidth * 1.8, Math.min(natural, image.clientWidth * 4)))}px`;
    image.style.height = "auto";
    image.scrollIntoView({ block: "nearest", inline: "nearest" });
  } else {
    image.style.width = "";
    image.style.height = "";
  }
}

async function step(delta) {
  if (!viewer) return;
  const next = viewer.index + delta;
  if (next < 0 || next >= viewer.ids.length) {
    const atEdge = delta < 0 ? "This is the first material in the list" : "You reached the end of the list";
    notify.info(atEdge);
    return;
  }
  viewer.index = next;
  await showItem(viewer.ids[next], { remember: true });
}

// ------------------------------------------------------------------- info side
function sideNode(item) {
  const head = el("div", { class: "viewer-head" }, [
    el("h2", { id: "viewer-title", text: item.title || `Material #${item.id}` }),
    viewer.ids.length > 1 ? el("span", { class: "viewer-counter", text: `${viewer.index + 1} / ${viewer.ids.length}` }) : null,
    favoriteButton(item),
    el("button", {
      class: "icon-button",
      type: "button",
      title: "Close (Esc)",
      "aria-label": "Close",
      "data-close": "",
      onclick: () => closeViewer(),
    }, [icon("close")]),
  ]);

  const body = el("div", { class: "viewer-body" }, viewer.editing
    ? [editSection(item), relationSection(item)]
    : [actionsNode(item), promptSection(item), descriptionSection(item), workflowSection(item), metaSection(item), relationSection(item)]);
  return el("div", { class: "viewer-side" }, [head, body]);
}

function favoriteButton(item) {
  return el("button", {
    class: `icon-button${item.is_favorite ? " is-favorite" : ""}`,
    type: "button",
    title: item.is_favorite ? "Remove from favorites" : "Add to favorites",
    "aria-label": item.is_favorite ? "Remove from favorites" : "Add to favorites",
    "aria-pressed": item.is_favorite ? "true" : "false",
    onclick: (event) => toggleFavorite(event.currentTarget, item),
  }, [icon("heart")]);
}

async function toggleFavorite(button, item) {
  const next = !item.is_favorite;
  button.disabled = true;
  try {
    await api.setFavorite(item.id, next);
    item.is_favorite = next;
    button.classList.toggle("is-favorite", next);
    button.setAttribute("aria-pressed", next ? "true" : "false");
    emit(EVENTS.itemUpdated, { item });
    emit(EVENTS.dataChanged, { reason: "favorite" });
  } catch (error) {
    notify.error(error.message);
  } finally {
    button.disabled = false;
  }
}

function actionsNode(item) {
  const actions = el("div", { class: "viewer-actions" });
  if (item.prompt) {
    actions.append(el("button", { class: "button primary", type: "button", onclick: () => copy(item.prompt, "Prompt") }, [icon("copy", "small"), "Copy prompt"]));
  }
  if (item.prompt || item.negative_prompt || hasParameters(item)) {
    actions.append(el("button", { class: "button", type: "button", onclick: () => copy(composePrompt(item), "Prompt with parameters") }, [icon("copy", "small"), "Copy with parameters"]));
  }
  actions.append(el("button", { class: "button", type: "button", onclick: () => downloadUrl(`${item.file_url}?download=1`) }, [icon("download", "small"), "Download"]));
  actions.append(el("button", { class: "button", type: "button", onclick: () => startEdit() }, [icon("edit", "small"), "Edit"]));
  actions.append(el("button", { class: "button danger", type: "button", onclick: () => confirmDelete(item) }, [icon("trash", "small"), "Delete"]));
  return actions;
}

function promptSection(item) {
  const blocks = [];
  if (item.prompt) blocks.push(promptBlock("Prompt", item.prompt, false));
  if (item.negative_prompt) blocks.push(promptBlock("Negative prompt", item.negative_prompt, true));
  if (!blocks.length) {
    return el("div", { class: "prompt-block is-secondary" }, [
      el("header", {}, [el("h3", { text: "Prompt" })]),
      el("pre", { text: "No prompt stored for this material yet." }),
    ]);
  }
  return el("div", { class: "viewer-section" }, blocks);
}

function promptBlock(label, text, secondary) {
  return el("div", { class: `prompt-block${secondary ? " is-secondary" : ""}` }, [
    el("header", {}, [
      el("h3", { text: label }),
      el("button", { class: "icon-button", type: "button", title: `Copy ${label.toLowerCase()}`, "aria-label": `Copy ${label.toLowerCase()}`, onclick: () => copy(text, label) }, [icon("copy", "small")]),
    ]),
    el("pre", { text }),
  ]);
}

function descriptionSection(item) {
  if (!item.description) return null;
  return el("div", { class: "prompt-block" }, [el("header", {}, [el("h3", { text: "Description" })]), el("pre", { text: item.description })]);
}

// ComfyUI keeps its whole graph inside the exported file. The payload only says
// that it exists and how big it is, so the block appears exactly where a copy or
// a download is possible.
function workflowSection(item) {
  const stored = item.workflow;
  if (!stored) return null;
  const label = stored.kind === "workflow" ? "ComfyUI workflow" : "ComfyUI prompt";
  const note = `${stored.kind === "workflow" ? "Graph of the run, stored inside the file" : "Run parameters stored inside the file"} · ${formatBytes(stored.bytes)}`;
  return el("div", { class: "prompt-block" }, [
    el("header", {}, [el("h3", { text: label })]),
    el("p", { text: note }),
    el("div", { class: "viewer-actions" }, [
      el("button", { class: "button", type: "button", onclick: () => copyWorkflow(item) }, [icon("copy", "small"), "Copy workflow"]),
      el("button", { class: "button", type: "button", onclick: () => downloadUrl(`/api/items/${item.id}/workflow?download=1`) }, [icon("download", "small"), "Download .json"]),
    ]),
  ]);
}

async function copyWorkflow(item) {
  try {
    const text = await api.workflowText(item.id);
    await copy(text, "ComfyUI workflow");
  } catch (error) {
    notify.error(error.message || "The workflow could not be read from this file");
  }
}

// The reader wants the identity of a run first: model, seed, sampler, scheduler,
// LoRA. The custom save node and a ComfyUI graph put many more keys in
// extra_parameters than anyone wants to scroll past, so the scheduler and the LoRA
// move up next to the sampler, sampling keys stay inline while there are only a
// handful of them, and everything else folds behind the same control the upload
// form uses.
const LORA_KEYS = ["lora", "loras", "lora_name", "lora_names"];
const SAMPLING_PREFIX = "sampler.";
const INLINE_SAMPLING_LIMIT = 4;
// A run stores the scheduler under a name of its own choosing: a graph says
// "scheduler", the save node says "sheduler_1". The leaf is matched on either
// spelling instead of one exact word.
const SCHEDULER_HINTS = ["schedu", "shedu"];

function extraEntries(extra) {
  if (extra === null || extra === undefined || extra === "") return [];
  if (Array.isArray(extra)) return extra.map((value, index) => [`#${index + 1}`, value]);
  if (typeof extra !== "object") return [["value", extra]];
  return Object.entries(extra);
}

function displayValue(value) {
  if (Array.isArray(value)) return value.map((entry) => displayValue(entry)).join(", ");
  if (value !== null && typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function definitionList(rows) {
  const list = el("dl", { class: "meta-list" });
  for (const [label, value] of rows) {
    if (value === null || value === undefined || value === "") continue;
    list.append(el("dt", { text: String(label) }), el("dd", { text: displayValue(value) }));
  }
  return list;
}

function isSamplingKey(key) {
  return String(key).toLowerCase().startsWith(SAMPLING_PREFIX);
}

function isSchedulerKey(key) {
  const leaf = String(key).toLowerCase().split(".").pop();
  return SCHEDULER_HINTS.some((hint) => leaf.includes(hint));
}

// One scheduler is simply "Scheduler"; a double sampling run names each of them so
// the value can be read against the sampler it belongs to.
function schedulerLabel(key, index, total) {
  const digits = /\d+/.exec(String(key));
  if (digits) return `Scheduler ${digits[0]}`;
  return total === 1 ? "Scheduler" : `Scheduler ${index + 1}`;
}

function schedulerRows(entries) {
  return entries.map(([key, value], index) => [schedulerLabel(key, index, entries.length), displayValue(value)]);
}

let foldSequence = 0;

function foldSection(label, entries) {
  foldSequence += 1;
  const id = `viewer-fold-${foldSequence}`;
  const list = definitionList(entries);
  list.id = id;
  list.hidden = true;
  const toggle = el("button", { class: "button small ghost advanced-toggle", type: "button", "aria-expanded": "false", "aria-controls": id }, [icon("chevron", "small"), `${label} (${entries.length})`]);
  toggle.addEventListener("click", () => {
    const open = list.hidden;
    list.hidden = !open;
    toggle.classList.toggle("is-open", open);
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    requestAnimationFrame(() => (open ? list : toggle).scrollIntoView({ block: "nearest", behavior: "smooth" }));
  });
  return el("div", { class: "meta-fold" }, [toggle, list]);
}

function metaSection(item) {
  const entries = extraEntries(item.extra_parameters);
  const loraIndex = entries.findIndex(([key]) => LORA_KEYS.includes(String(key).toLowerCase()));
  const lora = loraIndex >= 0 ? displayValue(entries[loraIndex][1]) : "";
  const rest = loraIndex >= 0 ? entries.filter((_, index) => index !== loraIndex) : entries;
  const schedulers = rest.filter(([key]) => isSchedulerKey(key));
  const sampling = rest.filter(([key]) => isSamplingKey(key) && !isSchedulerKey(key));
  const others = rest.filter(([key]) => !isSamplingKey(key) && !isSchedulerKey(key));

  const rows = [
    ["Type", item.media_type === "video" ? "Video" : "Image"],
    ["Format", item.mime_type || ""],
    ["File size", formatBytes(item.file_size)],
  ];
  if (item.width && item.height) rows.push(["Dimensions", `${item.width} × ${item.height} px`]);
  if (item.media_type === "video" && item.duration) rows.push(["Duration", formatDuration(item.duration)]);
  if (item.model_name) rows.push(["Model", item.model_name]);
  if (item.seed) rows.push(["Seed", String(item.seed)]);
  if (item.sampler) rows.push(["Sampler", item.sampler]);
  rows.push(...schedulerRows(schedulers));
  if (lora) rows.push(["LoRA", lora]);
  if (item.steps !== null && item.steps !== undefined) rows.push(["Steps", String(item.steps)]);
  if (item.cfg_scale !== null && item.cfg_scale !== undefined) rows.push(["CFG scale", String(item.cfg_scale)]);
  if (sampling.length && sampling.length <= INLINE_SAMPLING_LIMIT) rows.push(...sampling);
  if (item.file_name) rows.push(["Original file", item.file_name]);
  rows.push(["Added", formatDate(item.created_at)], ["Updated", formatDate(item.updated_at)], ["ID", `#${item.id}`]);

  const blocks = [definitionList(rows)];
  if (sampling.length > INLINE_SAMPLING_LIMIT) blocks.push(foldSection("Sampling parameters", sampling));
  if (others.length) blocks.push(foldSection("Extra parameters", others));
  return el("div", {}, [el("div", { class: "section-label", text: "Parameters" }), el("div", { class: "meta-stack" }, blocks)]);
}

function relationSection(item) {
  return el("div", { class: "viewer-section" }, [
    chipSection("Groups", item.groups || [], {
      onOpen: (group) => openScope(`/groups/${group.id}`),
      onRemove: (group) => removeFromGroup(item, group),
      addControl: el("button", { class: "button small ghost", type: "button", onclick: () => pickGroups(item) }, "Add to group"),
    }),
    chipSection("Tags", item.tags || [], {
      onOpen: (tag) => openScope(`/tags/${tag.id}`),
      onRemove: (tag) => removeTag(item, tag),
      addControl: tagInput(item),
    }),
  ]);
}

function chipSection(label, values, options) {
  const list = el("div", { class: "chip-list" });
  const kind = label.toLowerCase();
  for (const value of values) {
    list.append(
      el("span", { class: "tag-pill is-removable" }, [
        el("button", { class: "chip-name", type: "button", title: `Open ${kind} ${value.name}`, onclick: () => options.onOpen(value) }, [el("span", { text: value.name })]),
        el("button", {
          class: "chip-remove",
          type: "button",
          title: `Remove ${kind} ${value.name}`,
          "aria-label": `Remove ${kind} ${value.name}`,
          onclick: () => options.onRemove(value),
        }, [icon("close", "small")]),
      ])
    );
  }
  if (!values.length) list.append(el("span", { class: "tile-muted", text: "None yet" }));
  return el("div", {}, [el("div", { class: "section-label", text: label }), list, el("div", { class: "inline-form" }, options.addControl)]);
}

function tagInput(item) {
  loadTagNames();
  const input = el("input", { type: "text", class: "chip-input", list: "tag-suggestions", placeholder: "Add a tag, press Enter" });
  input.addEventListener("keydown", async (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    const name = input.value.trim();
    if (!name) return;
    input.value = "";
    input.disabled = true;
    try {
      applyDetail(await api.addTag(item.id, name));
      emit(EVENTS.dataChanged, { reason: "tags" });
    } catch (error) {
      notify.error(error.message);
    } finally {
      input.disabled = false;
    }
  });
  return input;
}

async function removeFromGroup(item, group) {
  try {
    applyDetail(await api.removeFromGroup(item.id, group.id));
    emit(EVENTS.dataChanged, { reason: "groups" });
  } catch (error) {
    notify.error(error.message);
  }
}

async function removeTag(item, tag) {
  try {
    applyDetail(await api.removeTag(item.id, tag.id));
    emit(EVENTS.dataChanged, { reason: "tags" });
  } catch (error) {
    notify.error(error.message);
  }
}

async function pickGroups(item) {
  let groups = [];
  try {
    groups = (await api.groups("limit=500&sort=name")).groups;
  } catch (error) {
    notify.error(error.message);
    return;
  }
  const member = new Set((item.groups || []).map((group) => group.id));
  const rows = new Map();
  const list = el("div", { class: "group-picker" });
  for (const group of groups) {
    const checkbox = el("input", { type: "checkbox", checked: member.has(group.id) ? "checked" : null });
    rows.set(group.id, checkbox);
    list.append(
      el("label", { class: "group-option" }, [
        checkbox,
        el("span", { text: group.name }),
        el("span", { class: "count", text: String(group.item_count) }),
      ])
    );
  }
  if (!groups.length) list.append(el("span", { class: "tile-muted", text: "No groups yet — create one below." }));

  const nameField = el("input", { type: "text", placeholder: "New group name", "aria-label": "New group name" });
  const errorEl = el("p", { class: "field-error", hidden: true });
  const apply = el("button", { class: "button primary", type: "button" }, "Apply");
  const titleId = "group-picker-title";
  apply.addEventListener("click", async () => {
    apply.disabled = true;
    try {
      let detail = viewer && viewer.item;
      for (const [id, checkbox] of rows) {
        if (checkbox.checked && !member.has(id)) detail = await api.addToGroup(item.id, id);
        else if (!checkbox.checked && member.has(id)) detail = await api.removeFromGroup(item.id, id);
      }
      const name = nameField.value.trim();
      if (name) detail = await api.addToGroup(item.id, name);
      if (detail) applyDetail(detail);
      emit(EVENTS.dataChanged, { reason: "groups" });
      closeThis();
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
      apply.disabled = false;
    }
  });

  const node = el("div", { class: "modal" }, [
    el("div", { class: "modal-head" }, [el("h2", { id: titleId, text: "Move to group" })]),
    el("div", { class: "modal-scroll" }, list),
    el("div", { class: "field" }, [el("label", { text: "Create and add a new group" }), nameField]),
    errorEl,
    el("div", { class: "modal-actions" }, [el("button", { class: "button", type: "button", onclick: () => closeThis() }, "Cancel"), apply]),
  ]);
  const closeThis = openModal(node, { labelledBy: titleId });
}

// ---------------------------------------------------------------- edit + delete
function startEdit() {
  if (!viewer) return;
  viewer.editing = true;
  render();
  const first = viewer.root.querySelector(".viewer-edit input, .viewer-edit textarea");
  if (first) first.focus();
}

function editSection(item) {
  const controls = {};
  const add = (key, label, options = {}) => {
    const input = options.multiline
      ? el("textarea", { rows: String(options.rows || 4) })
      : el("input", { type: options.type || "text" });
    if (options.max) input.maxLength = options.max;
    if (options.min !== undefined) input.min = String(options.min);
    if (options.maxValue !== undefined) input.max = String(options.maxValue);
    if (options.step) input.step = options.step;
    input.value = valueFor(item, key, options);
    controls[key] = input;
    return el("div", { class: "field" }, [el("label", { text: label }), input]);
  };

  const errorEl = el("p", { class: "field-error", hidden: true });
  const save = el("button", { class: "button primary", type: "button" }, [icon("copy", "small"), "Save changes"]);
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      const detail = await api.updateItem(item.id, collectEdit(controls));
      viewer.editing = false;
      applyDetail(detail);
      emit(EVENTS.dataChanged, { reason: "edit" });
      notify.success("Changes saved");
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
      save.disabled = false;
    }
  });

  return el("div", { class: "viewer-section viewer-edit" }, [
    el("div", { class: "section-label", text: "Edit material" }),
    el("div", { class: "form-grid" }, [
      wide(add("title", "Title", { max: 200 })),
      wide(add("prompt", "Prompt", { multiline: true, rows: 6, max: 32000 })),
      wide(add("negative_prompt", "Negative prompt", { multiline: true, rows: 3, max: 32000 })),
      wide(add("description", "Description", { multiline: true, rows: 3, max: 8000 })),
      add("model_name", "Model", { max: 120 }),
      add("seed", "Seed", { max: 64 }),
      add("sampler", "Sampler", { max: 64 }),
      add("steps", "Steps", { type: "number", min: 0, maxValue: 10000 }),
      add("cfg_scale", "CFG scale", { type: "number", min: 0, maxValue: 1000, step: "0.1" }),
      wide(add("extra_parameters", "Extra parameters", { multiline: true, rows: 3 })),
    ]),
    el("p", { class: "hint", text: "The file itself is not replaced here — upload the material again to change the image or video." }),
    errorEl,
    el("div", { class: "modal-actions" }, [
      el("button", { class: "button", type: "button", onclick: () => { viewer.editing = false; render(); } }, "Cancel"),
      save,
    ]),
  ]);
}

function valueFor(item, key, options) {
  if (key === "extra_parameters") {
    const extra = item.extra_parameters;
    if (!extra) return "";
    return typeof extra === "string" ? extra : JSON.stringify(extra, null, 2);
  }
  const value = item[key];
  return value === null || value === undefined ? "" : String(value);
}

function collectEdit(controls) {
  const body = {};
  for (const [key, input] of Object.entries(controls)) body[key] = input.value.trim();
  if (body.steps !== "") body.steps = Number(body.steps);
  if (body.cfg_scale !== "") body.cfg_scale = Number(body.cfg_scale);
  return body;
}

function confirmDelete(item) {
  const title = item.title || `Material #${item.id}`;
  const titleId = "confirm-delete-title";
  const remove = el("button", { class: "button danger", type: "button" }, [icon("trash", "small"), "Delete for good"]);
  const node = el("div", { class: "modal confirm" }, [
    el("div", { class: "modal-head" }, [el("h2", { id: titleId, text: "Delete this material?" })]),
    el("div", { class: "modal-body" }, [
      el("p", { text: `“${title}” will be removed from the library together with its file, thumbnail and preview. This cannot be undone.` }),
    ]),
    el("div", { class: "modal-actions" }, [
      el("button", { class: "button", type: "button", onclick: () => closeThis() }, "Keep it"),
      remove,
    ]),
  ]);
  const closeThis = openModal(node, { labelledBy: titleId });
  remove.addEventListener("click", async () => {
    remove.disabled = true;
    try {
      await api.deleteItem(item.id);
      emit(EVENTS.itemRemoved, { id: item.id });
      emit(EVENTS.dataChanged, { reason: "delete" });
      closeThis();
      closeViewer();
      notify.success(`“${title}” deleted`);
    } catch (error) {
      remove.disabled = false;
      notify.error(error.message);
    }
  });
}

function openScope(path) {
  closeViewer({ preserveUrl: true });
  navigate(path);
}

function wide(node) {
  node.classList.add("wide");
  return node;
}

// --------------------------------------------------------------------- clipboard
export function composePrompt(item) {
  const lines = [];
  if (item.prompt) lines.push(item.prompt);
  if (item.negative_prompt) lines.push(`Negative prompt: ${item.negative_prompt}`);
  const params = [];
  if (item.model_name) params.push(`Model: ${item.model_name}`);
  if (item.seed) params.push(`Seed: ${item.seed}`);
  if (item.sampler) params.push(`Sampler: ${item.sampler}`);
  if (item.steps !== null && item.steps !== undefined) params.push(`Steps: ${item.steps}`);
  if (item.cfg_scale !== null && item.cfg_scale !== undefined) params.push(`CFG: ${item.cfg_scale}`);
  if (item.width && item.height) params.push(`Size: ${item.width}x${item.height}`);
  if (params.length) lines.push(params.join(", "));
  return lines.join("\n");
}

function hasParameters(item) {
  return Boolean(item.model_name || item.seed || item.sampler || item.extra_parameters);
}

async function copy(text, label) {
  const copied = await copyText(text);
  notify[copied ? "success" : "error"](copied ? `${label} copied to clipboard` : "Clipboard is not available in this browser");
}

// -------------------------------------------------------------- keyboard + hash
document.addEventListener("keydown", (event) => {
  if (!viewer) return;
  const tag = (document.activeElement && document.activeElement.tagName) || "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (event.key === "ArrowLeft") {
    event.preventDefault();
    step(-1);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    step(1);
  } else if (event.key.toLowerCase() === "c" && viewer.item && viewer.item.prompt) {
    event.preventDefault();
    copy(viewer.item.prompt, "Prompt");
  } else if (event.key.toLowerCase() === "f" && viewer.item) {
    event.preventDefault();
    const button = viewer.root.querySelector(".viewer-head .icon-button");
    if (button) toggleFavorite(button, viewer.item);
  } else if (event.key.toLowerCase() === "e" && viewer.item && !viewer.editing) {
    event.preventDefault();
    startEdit();
  } else if (event.key === "Delete" && viewer.item && !viewer.editing) {
    event.preventDefault();
    confirmDelete(viewer.item);
  }
});

function cacheBusted(url, version) {
  if (!url) return url;
  if (!version) return url;
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}v=${encodeURIComponent(version)}`;
}

function safeRestoreHash(restoreHash) {
  if (restoreHash && !/^#\/items\//.test(restoreHash)) return restoreHash;
  return restoreHashFromLocation();
}

function restoreHashFromLocation() {
  const route = currentRoute();
  return route.name === "item" ? "#/" : `#${route.path || "/"}`;
}

