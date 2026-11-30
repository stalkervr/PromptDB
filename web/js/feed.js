/* Masonry feed with server-side pagination (spec §3). */

import { api } from "./api.js";
import { EVENTS, emit } from "./bus.js";
import { clear, copyText, debounce, el, formatDuration, icon } from "./dom.js";
import { notify } from "./toast.js";
import { navigate } from "./router.js";
import { pageSize, state } from "./state.js";

const feedEl = document.getElementById("feed");
const statusEl = document.getElementById("feed-status");
const sentinelEl = document.getElementById("feed-sentinel");

const TITLE_HEIGHT = 34;
const FALLBACK_RATIO = 4 / 3;
const FRAME_OFFSET = 0.1;

let context = { scope: "all", id: null };
let entries = new Map();
let columns = [];
let columnCount = 0;
let offset = 0;
let total = 0;
let loading = false;
let finished = false;
let failed = false;
let token = 0;

const observer = new IntersectionObserver(
  () => {
    if (columns.length && isVisible(sentinelEl)) loadNextPage();
  },
  { rootMargin: "900px 0px" }
);
observer.observe(sentinelEl);

// Videos without an extracted preview frame still deserve a thumbnail, so the
// browser paints one itself: a muted <video> pointed at "#t=0.1" asks for the
// first frame through the range-enabled /media endpoint. Cards outside the
// viewport never start a request.
const frameSources = new WeakMap();
const frameObserver = new IntersectionObserver(
  (records) => {
    for (const record of records) {
      const source = frameSources.get(record.target);
      if (!source) continue;
      frameSources.delete(record.target);
      frameObserver.unobserve(record.target);
      record.target.src = source;
      record.target.load();
    }
  },
  { rootMargin: "400px 0px" }
);

window.addEventListener("resize", debounce(() => layout(), 180));

export function setContext(next) {
  context = { ...context, ...next };
}

export function getContext() {
  return context;
}

export function orderedIds() {
  return [...entries.keys()];
}

export function reset() {
  token += 1;
  offset = 0;
  total = 0;
  finished = false;
  failed = false;
  loading = false;
  entries = new Map();
  clear(feedEl);
  frameObserver.disconnect();
  columns = [];
  columnCount = 0;
  renderStatus("idle");
  loadNextPage();
}

export function updateItem(item) {
  const entry = entries.get(item.id);
  if (!entry) return;
  entry.item = item;
  replaceCard(entry);
}

export function removeItem(id) {
  const entry = entries.get(id);
  if (!entry) return;
  const column = entry.column || columns[0];
  if (column) column.el.removeChild(entry.node);
  entries.delete(id);
  total = Math.max(0, total - 1);
  if (!entries.size) reset();
}

export function itemCount() {
  return entries.size;
}

// --------------------------------------------------------------------- loading
function requestParams() {
  const filters = state.filters;
  const params = new URLSearchParams();
  if (filters.q) params.set("q", filters.q);
  if (filters.type) params.set("type", filters.type);
  if (filters.sort) params.set("sort", filters.sort);
  if (filters.model) params.set("model", filters.model);
  if (filters.hasPrompt) params.set("has_prompt", "1");
  if (context.scope === "favorites") {
    params.set("favorite", "1");
    // Favorites is a place of its own: it is not limited to the home groups.
    params.set("home", "all");
  }
  if (context.scope === "ungrouped") {
    // The way back to materials that were never put into a group: they are on no
    // group page, and the curated home page cannot show them either.
    params.set("no_group", "1");
  }
  params.set("limit", String(pageSize()));
  params.set("offset", String(offset));
  return params;
}

async function loadNextPage() {
  if (loading || finished) return;
  loading = true;
  failed = false;
  const activeToken = token;
  renderStatus("loading");
  try {
    // Each scope has its own endpoint signature: group/tag routes take the id
    // first, the plain feed takes only the query string.
    const params = requestParams();
    const payload =
      context.scope === "group"
        ? await api.groupItems(context.id, params)
        : context.scope === "tag"
          ? await api.tagItems(context.id, params)
          : await api.items(params);
    if (activeToken !== token) return;
    total = payload.total;
    offset = payload.offset + payload.items.length;
    finished = !payload.has_more;
    appendItems(payload.items);
    renderStatus("idle");
  } catch (error) {
    if (activeToken !== token) return;
    failed = true;
    loading = false;
    renderStatus("error", error.message);
    notify.error(error.message);
    return;
  }
  loading = false;
  if (!finished && isVisible(sentinelEl)) loadNextPage();
}

function appendItems(items) {
  ensureColumns();
  const fresh = items.filter((item) => !entries.has(item.id));
  for (const item of fresh) {
    const entry = { item, node: null, column: null };
    entries.set(item.id, entry);
    entry.node = cardNode(entry);
    placeEntry(entry);
  }
  if (!entries.size) renderStatus("empty");
}

// ---------------------------------------------------------------------- layout
function desiredColumnCount() {
  const width = feedEl.clientWidth || document.documentElement.clientWidth;
  const target = Number(getComputedStyle(document.documentElement).getPropertyValue("--column-target")) || 200;
  const max = Number(getComputedStyle(document.documentElement).getPropertyValue("--max-columns")) || 8;
  return Math.max(1, Math.min(max, Math.floor(width / target) || 1));
}

function ensureColumns() {
  const wanted = desiredColumnCount();
  if (wanted === columnCount && columns.length === wanted) return;
  columnCount = wanted;
  columns = [];
  clear(feedEl);
  for (let index = 0; index < wanted; index += 1) {
    const columnEl = el("div", { class: "feed-column" });
    feedEl.append(columnEl);
    columns.push({ el: columnEl, height: 0 });
  }
  for (const entry of entries.values()) {
    if (entry.node && entry.node.parentNode) entry.node.parentNode.removeChild(entry.node);
  }
  for (const entry of entries.values()) placeEntry(entry);
}

function columnWidth() {
  const style = getComputedStyle(feedEl);
  const gap = parseFloat(style.columnGap || style.gap || "0") || 0;
  return (feedEl.clientWidth - gap * (columnCount - 1)) / Math.max(1, columnCount);
}

function estimatedHeight(item, width) {
  const ratio = item.aspect_ratio || FALLBACK_RATIO;
  const mediaHeight = width / ratio;
  return mediaHeight + (item.title ? TITLE_HEIGHT : 0);
}

function placeEntry(entry) {
  if (!columns.length) return;
  let target = columns[0];
  for (const column of columns) {
    if (column.height < target.height) target = column;
  }
  target.el.append(entry.node);
  entry.column = target;
  target.height += estimatedHeight(entry.item, columnWidth());
}

function layout() {
  if (!columns.length) return;
  const wanted = desiredColumnCount();
  if (wanted !== columnCount) {
    ensureColumns();
    return;
  }
  for (const column of columns) column.height = 0;
  const detached = [...entries.values()];
  for (const entry of detached) {
    if (entry.node.parentNode) entry.node.parentNode.removeChild(entry.node);
  }
  for (const entry of detached) placeEntry(entry);
}

function videoFrame(item) {
  if (item.media_type !== "video" || !item.file_url) return null;
  const video = el("video", {
    muted: true,
    playsinline: true,
    preload: "none",
    tabindex: "-1",
    "aria-hidden": "true",
    disablepictureinpicture: true,
  });
  video.muted = true;
  frameSources.set(video, `${item.file_url}#t=${FRAME_OFFSET}`);
  frameObserver.observe(video);
  return video;
}

function replaceCard(entry) {
  const column = entry.column;
  if (!column || !entry.node) return;
  const fresh = cardNode(entry);
  column.el.replaceChild(fresh, entry.node);
  entry.node = fresh;
}

// ------------------------------------------------------------------ card nodes
function cardNode(entry) {
  const item = entry.item;
  const title = item.title || "";
  const mediaUrl = item.thumb_url || item.preview_url || (item.media_type === "image" ? item.file_url : null);

  const media = el("div", {
    class: "card-media",
    role: "link",
    tabindex: "0",
    "aria-label": title ? `Open ${title}` : `Open material ${item.id}`,
  });
  const placeholder = el("div", { class: "card-media-placeholder" });
  if (mediaUrl) {
    const image = el("img", {
      src: mediaUrl,
      alt: title || `Material ${item.id}`,
      loading: "lazy",
      decoding: "async",
    });
    image.style.aspectRatio = String(item.aspect_ratio || FALLBACK_RATIO);
    image.addEventListener("load", () => placeholder.classList.add("is-done"));
    image.addEventListener("error", () => {
      placeholder.classList.remove("is-done");
      placeholder.style.background = "var(--surface-muted)";
      placeholder.append(icon("image"));
      image.remove();
    });
    media.append(placeholder, image);
  } else {
    placeholder.style.aspectRatio = String(item.aspect_ratio || FALLBACK_RATIO);
    placeholder.append(icon("video"));
    media.append(placeholder);
    const frame = videoFrame(item);
    if (frame) {
      frame.style.aspectRatio = String(item.aspect_ratio || FALLBACK_RATIO);
      frame.addEventListener("loadeddata", () => placeholder.classList.add("is-done"));
      frame.addEventListener("error", () => frame.remove());
      media.append(frame);
    }
  }

  const open = () => emit(EVENTS.openItem, { id: item.id });
  media.addEventListener("click", open);
  media.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open();
    }
  });

  const card = el("article", { class: "card" }, [media]);

  if (item.media_type === "video") {
    const badge = el("span", { class: "badge" }, [icon("video", "small"), el("span", { text: formatDuration(item.duration) || "Video" })]);
    card.append(badge);
  }
  const actions = el("div", { class: "card-actions" });
  if (item.has_prompt) {
    actions.append(
      el("button", {
        class: "icon-button",
        type: "button",
        title: "Copy prompt",
        "aria-label": "Copy prompt",
        onclick: (event) => {
          event.stopPropagation();
          quickCopy(item.id);
        },
      }, [icon("copy", "small")])
    );
  }
  const favoriteButton = el("button", {
    class: `icon-button${item.is_favorite ? " is-favorite" : ""}`,
    type: "button",
    title: item.is_favorite ? "Remove from favorites" : "Add to favorites",
    "aria-label": item.is_favorite ? "Remove from favorites" : "Add to favorites",
    "aria-pressed": item.is_favorite ? "true" : "false",
    onclick: (event) => {
      event.stopPropagation();
      toggleFavorite(entry);
    },
  }, [icon("heart", "small")]);
  actions.append(favoriteButton);
  card.append(actions);

  if (title) {
    const meta = item.width && item.height ? `${item.width}×${item.height}` : "";
    card.append(el("div", { class: "card-title" }, [el("span", { text: title }), meta ? el("span", { class: "card-meta", text: meta }) : null]));
  }
  if (item.is_favorite) card.classList.add("card-favorite-always");
  return card;
}

async function quickCopy(id) {
  try {
    const detail = await api.item(id);
    if (!detail.prompt) {
      notify.info("This material has no prompt text");
      return;
    }
    const copied = await copyText(detail.prompt);
    notify[copied ? "success" : "error"](copied ? "Prompt copied to clipboard" : "Clipboard is not available in this browser");
  } catch (error) {
    notify.error(error.message);
  }
}

async function toggleFavorite(entry) {
  const next = !entry.item.is_favorite;
  try {
    await api.setFavorite(entry.item.id, next);
    entry.item = { ...entry.item, is_favorite: next };
    entry.node.classList.toggle("card-favorite-always", next);
    const button = entry.node.querySelector(".card-actions .icon-button:last-child");
    if (button) {
      button.classList.toggle("is-favorite", next);
      button.setAttribute("aria-pressed", next ? "true" : "false");
    }
    emit(EVENTS.dataChanged, { reason: "favorite" });
    if (context.scope === "favorites" && !next) removeItem(entry.item.id);
  } catch (error) {
    notify.error(error.message);
  }
}

// --------------------------------------------------------------------- status
function renderStatus(kind, message = "") {
  clear(statusEl);
  if (kind === "loading") {
    statusEl.append(el("div", { class: "spinner" }), el("span", { text: "Loading materials…" }));
    return;
  }
  if (kind === "error") {
    statusEl.append(
      el("p", { text: message || "Could not load the library." }),
      el("button", { class: "button", type: "button", onclick: () => reset() }, "Try again")
    );
    return;
  }
  if (kind === "empty" || (!entries.size && !loading && !failed)) {
    statusEl.append(emptyState());
    return;
  }
  if (finished && entries.size) {
    const where =
      context.scope === "ungrouped"
        ? " without a group"
        : context.scope === "all" && homeCuration()
          ? " from the groups shown here"
          : " in this view";
    statusEl.append(el("span", { text: `${total} material${total === 1 ? "" : "s"}${where}` }));
  }
}

function homeCuration() {
  const ids = state.settings && state.settings.home_group_ids;
  return Array.isArray(ids) ? ids : null;
}

function emptyState() {
  const scope = context.scope;
  const searching = Boolean(state.filters.q);
  const populated = !state.stats || state.stats.items > 0;
  const curated = scope === "all" && !searching && populated && homeCuration() !== null;
  const copy = searching
    ? { title: "Nothing found", text: "Try a different wording, or clear the filters to see the whole library." }
    : scope === "favorites"
      ? { title: "No favorites yet", text: "Tap the heart on any card to keep it here." }
      : scope === "group"
        ? { title: "This group is empty", text: "Open a material and add it to this group." }
        : scope === "tag"
          ? { title: "No materials with this tag", text: "Add the tag to a material from its viewer." }
          : scope === "ungrouped"
          ? { title: "Nothing is without a group", text: "Every material belongs to at least one group. Something you never grouped shows up here." }
          : curated
          ? {
              title: "Home shows the groups you pick",
              text: state.settings.home_group_ids.length
                ? "The groups shown on this page hold no materials yet. Choose other groups in Settings, or open the Groups page to see everything."
                : "No group is shown on the home page. Pick the groups you want to see in Settings — the whole library stays on the Groups page.",
            }
          : { title: "Your library is empty", text: "Add your first image or video to start the collection." };

  const actions = el("div", { class: "modal-actions" });
  if (searching) {
    actions.append(el("button", { class: "button", type: "button", onclick: () => emit(EVENTS.requestReload, { clearFilters: true }) }, "Clear filters"));
  } else if (curated) {
    actions.append(el("button", { class: "button primary", type: "button", onclick: () => navigate("/settings") }, [icon("settings", "small"), "Choose groups"]));
  } else if (scope === "ungrouped") {
    actions.append(el("button", { class: "button", type: "button", onclick: () => navigate("/groups") }, "Back to groups"));
  } else if (scope === "all") {
    actions.append(el("button", { class: "button primary", type: "button", onclick: () => emit(EVENTS.requestAdd) }, [icon("plus", "small"), "Add material"]));
  }
  return el("div", { class: "empty" }, [
    el("div", { class: "empty-art" }, icon(scope === "favorites" ? "heart" : scope === "ungrouped" ? "archive" : "image")),
    el("h2", { text: copy.title }),
    el("p", { text: copy.text }),
    actions,
  ]);
}

function isVisible(node) {
  if (feedEl.offsetParent === null) return false;  // the feed view is hidden
  const rect = node.getBoundingClientRect();
  return rect.bottom < window.innerHeight + 900 && rect.top > -900;
}
