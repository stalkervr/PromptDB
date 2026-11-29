/* Item viewer modal: media, prompt copy, metadata (spec §4). */

import { api } from "./api.js";
import { EVENTS, emit } from "./bus.js";
import { clear, copyText, downloadUrl, el, formatBytes, formatDate, formatDuration, icon } from "./dom.js";
import { openModal } from "./modal.js";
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

export function closeViewer() {
  if (!viewer) return;
  const entry = viewer;
  entry.skipHistory = true;
  entry.close();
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
    render();
  } catch (error) {
    if (!viewer) return;
    notify.error(error.message);
    if (currentItemId() === id) closeViewer();
  }
}

function render() {
  const entry = viewer;
  const item = entry.item;
  clear(entry.root);
  entry.root.append(stageNode(item), sideNode(item));
  const close = entry.root.querySelector("[data-close]");
  if (close) close.focus();
}

// ------------------------------------------------------------------ media side
function stageNode(item) {
  const stage = el("div", { class: "viewer-stage" });
  let zoomTarget = null;

  if (item.media_type === "video") {
    const video = el("video", { src: item.file_url, controls: "", playsinline: "", preload: "metadata" });
    const poster = item.preview_url || item.thumb_url;
    if (poster) video.setAttribute("poster", poster);
    if (item.width && item.height) video.style.aspectRatio = `${item.width} / ${item.height}`;
    stage.append(video);
  } else {
    const image = el("img", { src: cacheBusted(item.file_url, item.updated_at), alt: item.title || `Material ${item.id}`, decoding: "async" });
    if (item.width && item.height) image.style.aspectRatio = `${item.width} / ${item.height}`;
    image.addEventListener("click", () => toggleZoom(stage, image));
    stage.append(image);
    zoomTarget = image;
  }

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

function toggleZoom(stage, image) {
  const zoomed = !stage.classList.contains("is-zoomed");
  stage.classList.toggle("is-zoomed", zoomed);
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

  const body = el("div", { class: "viewer-body" }, [
    actionsNode(item),
    promptSection(item),
    descriptionSection(item),
    metaSection(item),
    relationSection(item),
  ]);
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

function metaSection(item) {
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
  if (item.steps !== null && item.steps !== undefined) rows.push(["Steps", String(item.steps)]);
  if (item.cfg_scale !== null && item.cfg_scale !== undefined) rows.push(["CFG scale", String(item.cfg_scale)]);
  if (item.file_name) rows.push(["Original file", item.file_name]);
  rows.push(["Added", formatDate(item.created_at)], ["Updated", formatDate(item.updated_at)], ["ID", `#${item.id}`]);

  const list = el("dl", { class: "meta-list" });
  for (const [label, value] of rows) {
    if (!value) continue;
    list.append(el("dt", { text: label }), el("dd", { text: String(value) }));
  }

  const extra = extraSection(item.extra_parameters);
  return el("div", {}, [el("div", { class: "section-label", text: "Parameters" }), el("div", {}, [list, extra])]);
}

function extraSection(extra) {
  if (!extra) return null;
  const entries = typeof extra === "object" ? Object.entries(extra) : [["value", String(extra)]];
  if (!entries.length) return null;
  const list = el("dl", { class: "meta-list" });
  for (const [key, value] of entries) {
    if (value === null || value === undefined || value === "") continue;
    list.append(el("dt", { text: String(key) }), el("dd", { text: String(value) }));
  }
  return el("div", {}, [el("div", { class: "section-label", text: "Extra parameters" }), list]);
}

function relationSection(item) {
  const blocks = [
    chipSection("Groups", item.groups, (group) => openScope(`/groups/${group.id}`)),
    chipSection("Tags", item.tags, (tag) => openScope(`/tags/${tag.id}`)),
  ];
  return el("div", { class: "viewer-section" }, blocks);
}

function chipSection(label, values, onClick) {
  const list = el("div", { class: "chip-list" });
  for (const value of values || []) {
    list.append(el("button", { class: "tag-pill", type: "button", onclick: () => onClick(value) }, [el("span", { text: value.name })]));
  }
  if (!list.childNodes.length) list.append(el("span", { class: "tile-muted", text: "None yet" }));
  return el("div", {}, [el("div", { class: "section-label", text: label }), list]);
}

function openScope(path) {
  closeViewer();
  navigate(path);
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

