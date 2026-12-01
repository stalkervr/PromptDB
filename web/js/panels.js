/* Organization and preferences: groups (§6), tags (§7) and settings (§12.1). */

import { api } from "./api.js";
import { EVENTS, emit } from "./bus.js";
import { clear, debounce, el, formatBytes, formatDate, downloadUrl, icon } from "./dom.js";
import { openModal } from "./modal.js";
import { navigate } from "./router.js";
import { loadSettings, loadTagNames, state } from "./state.js";
import { currentMode, setMode, themeModes } from "./theme.js";
import { notify } from "./toast.js";

let panelEl = null;
let groupQuery = { q: "", sort: "name" };
let tagQuery = { q: "", sort: "popular" };

export function init(node) {
  panelEl = node;
}

export function hide() {
  if (!panelEl) return;
  panelEl.hidden = true;
  clear(panelEl);
}

// ---------------------------------------------------------------------- groups
export function showGroups() {
  const body = start({
    title: "Groups",
    hint: "Groups collect related materials. A material can belong to many groups; deleting a group never deletes its materials.",
    reload: () => showGroups(),
    actions: [el("button", { class: "button primary small", type: "button", onclick: () => groupDialog(null) }, [icon("plus", "small"), "New group"])],
    search: {
      placeholder: "Search groups",
      value: groupQuery.q,
      onInput: debounce((value) => {
        groupQuery.q = value;
        load();
      }, 250),
    },
    select: {
      value: groupQuery.sort,
      options: [
        ["name", "Name"],
        ["items_desc", "Largest"],
        ["created_desc", "Newest"],
      ],
      onChange: (value) => {
        groupQuery.sort = value;
        load();
      },
    },
  });

  async function load() {
    clear(body);
    body.append(el("div", { class: "spinner" }));
    try {
      const params = new URLSearchParams({ limit: "500", sort: groupQuery.sort });
      if (groupQuery.q) params.set("q", groupQuery.q);
      const [payload, stats] = await Promise.all([api.groups(params.toString()), api.stats()]);
      clear(body);
      if (!payload.groups.length && groupQuery.q) {
        body.append(empty("search", "No group matches", `No group contains “${groupQuery.q}”.`));
        return;
      }
      body.append(count(payload.total, "group"));
      if (!payload.groups.length) {
        body.append(
          empty(
            "groups",
            "No groups yet",
            "Create a group when you want to keep a set of materials together — until then every material waits under “No group”."
          )
        );
      }
      // "No group" comes first: a material without a group is on no group page,
      // so this tile is the only way back to it.
      const grid = el("div", { class: "panel-grid" });
      if (!groupQuery.q) grid.append(ungroupedTile(stats.ungrouped));
      for (const group of payload.groups) grid.append(groupTile(group));
      body.append(grid);
    } catch (error) {
      failed(body, error, () => showGroups());
    }
  }

  load();
}

function ungroupedTile(materials) {
  const open = () => navigate("/groups/none");
  const cover = el(
    "div",
    { class: "tile-cover", role: "link", tabindex: "0", "aria-label": "Open materials without a group" },
    el("div", { class: "tile-cover-empty" }, icon("archive"))
  );
  cover.addEventListener("click", open);
  cover.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open();
    }
  });

  return el("div", { class: "tile" }, [
    cover,
    el("div", { class: "tile-body" }, [
      el("div", { class: "tile-title", text: "No group" }),
      el("div", { class: "tile-muted", text: `${materials} material${materials === 1 ? "" : "s"}` }),
      el("div", { class: "tile-muted", text: "Materials that belong to no group. Open a card and pick a group to file it." }),
      el("div", { class: "tile-actions" }, [el("button", { class: "button small", type: "button", onclick: open }, "Open")]),
    ]),
  ]);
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

  return el("div", { class: "tile" }, [
    cover,
    el("div", { class: "tile-body" }, [
      el("div", { class: "tile-title", text: group.name }),
      el("div", { class: "tile-muted", text: `${group.item_count} material${group.item_count === 1 ? "" : "s"}` }),
      group.description ? el("div", { class: "tile-muted", text: group.description }) : null,
      el("div", { class: "tile-actions" }, [
        el("button", { class: "button small", type: "button", onclick: open }, "Open"),
        el("button", { class: "button small ghost", type: "button", onclick: () => groupDialog(group) }, [icon("edit", "small"), "Edit"]),
        el("button", { class: "button small danger", type: "button", onclick: () => confirmDeleteGroup(group) }, [icon("trash", "small"), "Delete"]),
      ]),
    ]),
  ]);
}

function groupDialog(group) {
  const isNew = !group;
  const nameField = el("input", { type: "text", maxlength: "120", value: group ? group.name : "", "data-autofocus": "" });
  const descriptionField = el("textarea", { rows: "3" });
  descriptionField.value = group && group.description ? group.description : "";
  const errorEl = el("p", { class: "field-error", hidden: true });
  const save = el("button", { class: "button primary", type: "button" }, isNew ? "Create group" : "Save changes");
  const titleId = "group-dialog-title";
  let cover = group ? group.cover_media_id || null : null;
  let coverTouched = false;

  const body = el("div", { class: "modal-body" }, [
    el("div", { class: "field" }, [el("label", { text: "Name" }), nameField]),
    el("div", { class: "field" }, [el("label", { text: "Description" }), descriptionField]),
    errorEl,
  ]);
  const node = el("div", { class: "modal" }, [
    el("div", { class: "modal-head" }, [
      el("h2", { id: titleId, text: isNew ? "New group" : "Edit group" }),
      el("button", { class: "icon-button", type: "button", title: "Close", "aria-label": "Close", onclick: () => closeThis() }, [icon("close")]),
    ]),
    body,
    el("div", { class: "modal-actions" }, [el("button", { class: "button", type: "button", onclick: () => closeThis() }, "Cancel"), save]),
  ]);
  const closeThis = openModal(node, { labelledBy: titleId });

  if (!isNew) body.insertBefore(coverSection(), errorEl);

  save.addEventListener("click", async () => {
    const name = nameField.value.trim();
    if (!name) {
      errorEl.hidden = false;
      errorEl.textContent = "A group needs a name.";
      return;
    }
    save.disabled = true;
    const body = { name, description: descriptionField.value.trim() };
    if (coverTouched) body.cover_media_id = cover;
    try {
      if (isNew) {
        await api.createGroup(body);
        notify.success(`Group “${name}” created`);
      } else {
        await api.updateGroup(group.id, body);
        notify.success("Group updated");
      }
      emit(EVENTS.dataChanged, { reason: "groups" });
      closeThis();
      showGroups();
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
      save.disabled = false;
      nameField.focus();
    }
  });

  function coverSection() {
    const strip = el("div", { class: "cover-strip" }, [el("span", { class: "tile-muted", text: "Loading materials…" })]);
    const reset = el("button", { class: "button small ghost", type: "button", onclick: () => choose(null) }, "Use the newest material");
    choose(null, false);
    return el("div", { class: "field" }, [
      el("label", { text: "Cover" }),
      strip,
      el("div", { class: "inline-form" }, [reset, el("span", { class: "hint", text: "Click a material to pin it as the group cover." })]),
    ]);

    function choose(mediaId, mark = true) {
      cover = mediaId;
      if (mark) coverTouched = true;
      for (const choice of strip.querySelectorAll(".cover-choice")) {
        choice.classList.toggle("is-current", Number(choice.dataset.media) === Number(mediaId));
      }
    }

    api
      .groupItems(group.id, "limit=24")
      .then((payload) => {
        clear(strip);
        if (!payload.items.length) {
          strip.append(el("span", { class: "tile-muted", text: "This group has no materials yet, so there is nothing to pin." }));
          reset.disabled = true;
          return;
        }
        for (const item of payload.items) {
          const thumb = item.thumb_url || item.preview_url;
          const button = el("button", { class: "cover-choice", type: "button", title: item.title || `Material #${item.id}`, dataset: { media: String(item.id) } });
          if (thumb) button.append(el("img", { src: thumb, alt: "", loading: "lazy", decoding: "async" }));
          else button.append(el("span", { text: `#${item.id}` }));
          button.classList.toggle("is-current", Number(item.id) === Number(cover));
          button.addEventListener("click", () => choose(item.id));
          strip.append(button);
        }
      })
      .catch((error) => {
        clear(strip);
        strip.append(el("span", { class: "field-error", text: error.message }));
        reset.disabled = true;
      });
  }
}

function confirmDeleteGroup(group) {
  const titleId = "confirm-group-title";
  const remove = el("button", { class: "button danger", type: "button" }, [icon("trash", "small"), "Delete group"]);
  const closeThis = openModal(
    el("div", { class: "modal confirm" }, [
      el("div", { class: "modal-head" }, [el("h2", { id: titleId, text: `Delete “${group.name}”?` })]),
      el("div", { class: "modal-body" }, [
        el("p", {
          text: `The group and its ${group.item_count} link${group.item_count === 1 ? "" : "s"} disappear. The materials themselves stay in the library.`,
        }),
      ]),
      el("div", { class: "modal-actions" }, [
        el("button", { class: "button", type: "button", onclick: () => closeThis() }, "Keep it"),
        remove,
      ]),
    ]),
    { labelledBy: titleId }
  );

  remove.addEventListener("click", async () => {
    remove.disabled = true;
    try {
      await api.deleteGroup(group.id);
      notify.success(`Group “${group.name}” deleted`);
      emit(EVENTS.dataChanged, { reason: "groups" });
      if (isScopeRoute("group", group.id)) navigate("/groups", { replace: true });
      closeThis();
      showGroups();
    } catch (error) {
      remove.disabled = false;
      notify.error(error.message);
    }
  });
}

function isScopeRoute(kind, id) {
  const path = window.location.hash.replace(/^#/, "");
  return path === `/${kind}s/${id}`;
}

// ----------------------------------------------------------------------- tags
export function showTags() {
  const body = start({
    title: "Tags",
    hint: "Tags are free-form labels, independent from groups. Renaming a tag onto an existing one merges them.",
    reload: () => showTags(),
    actions: [el("button", { class: "button primary small", type: "button", onclick: () => tagDialog(null) }, [icon("plus", "small"), "New tag"])],
    search: {
      placeholder: "Search tags",
      value: tagQuery.q,
      onInput: debounce((value) => {
        tagQuery.q = value;
        load();
      }, 250),
    },
    select: {
      value: tagQuery.sort,
      options: [
        ["popular", "Most used"],
        ["name", "Name"],
        ["created_desc", "Newest"],
      ],
      onChange: (value) => {
        tagQuery.sort = value;
        load();
      },
    },
  });

  async function load() {
    clear(body);
    body.append(el("div", { class: "spinner" }));
    try {
      const params = new URLSearchParams({ limit: "500", sort: tagQuery.sort });
      if (tagQuery.q) params.set("q", tagQuery.q);
      const payload = await api.tags(params.toString());
      clear(body);
      if (!payload.tags.length) {
        body.append(
          tagQuery.q
            ? empty("search", "No tag matches", `No tag contains “${tagQuery.q}”.`)
            : empty("tags", "No tags yet", "Add tags from the viewer of any material to build this cloud.")
        );
        return;
      }
      body.append(count(payload.total, "tag"));
      const cloud = el("div", { class: "tag-cloud" });
      for (const tag of payload.tags) cloud.append(tagPill(tag));
      body.append(cloud);
    } catch (error) {
      failed(body, error, () => showTags());
    }
  }

  load();
}

function tagPill(tag) {
  return el("span", { class: "tag-pill is-manageable" }, [
    el("button", { class: "chip-name", type: "button", title: `Open materials tagged ${tag.name}`, onclick: () => navigate(`/tags/${tag.id}`) }, [
      el("span", { text: tag.name }),
      el("span", { class: "count", text: String(tag.count) }),
    ]),
    el("button", {
      class: "chip-remove",
      type: "button",
      title: `Manage tag ${tag.name}`,
      "aria-label": `Manage tag ${tag.name}`,
      onclick: () => tagDialog(tag),
    }, [icon("edit", "small")]),
  ]);
}

function tagDialog(tag) {
  const isNew = !tag;
  const nameField = el("input", { type: "text", maxlength: "120", value: tag ? tag.name : "", "data-autofocus": "" });
  const errorEl = el("p", { class: "field-error", hidden: true });
  const save = el("button", { class: "button primary", type: "button" }, isNew ? "Create tag" : "Save");
  const titleId = "tag-dialog-title";
  const actions = el("div", { class: "modal-actions" });

  const node = el("div", { class: "modal" }, [
    el("div", { class: "modal-head" }, [
      el("h2", { id: titleId, text: isNew ? "New tag" : `Tag “${tag.name}”` }),
      el("button", { class: "icon-button", type: "button", title: "Close", "aria-label": "Close", onclick: () => closeThis() }, [icon("close")]),
    ]),
    el("div", { class: "modal-body" }, [
      el("div", { class: "field" }, [
        el("label", { text: "Name" }),
        nameField,
        isNew ? null : el("span", { class: "hint", text: "Renaming onto an existing tag merges the two and keeps every material." }),
      ]),
      errorEl,
    ]),
    actions,
  ]);
  actions.append(
    el("button", { class: "button", type: "button", onclick: () => closeThis() }, "Cancel"),
    ...(isNew ? [] : [el("button", { class: "button danger", type: "button", onclick: () => confirmDeleteTag(tag, closeThis) }, [icon("trash", "small"), "Delete"])]),
    save
  );
  const closeThis = openModal(node, { labelledBy: titleId });

  save.addEventListener("click", async () => {
    const name = nameField.value.trim();
    if (!name) {
      errorEl.hidden = false;
      errorEl.textContent = "A tag needs a name.";
      return;
    }
    save.disabled = true;
    try {
      if (isNew) {
        await api.createTag(name);
        notify.success(`Tag “${name}” created`);
      } else {
        const result = await api.updateTag(tag.id, { name });
        notify.success(Number(result.id) === Number(tag.id) ? "Tag updated" : `Merged into “${result.name}”`);
      }
      await loadTagNames({ force: true });
      emit(EVENTS.dataChanged, { reason: "tags" });
      closeThis();
      showTags();
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
      save.disabled = false;
      nameField.focus();
    }
  });
}

function confirmDeleteTag(tag, closeMenu) {
  const titleId = "confirm-tag-title";
  const remove = el("button", { class: "button danger", type: "button" }, [icon("trash", "small"), "Delete tag"]);
  const closeThis = openModal(
    el("div", { class: "modal confirm" }, [
      el("div", { class: "modal-head" }, [el("h2", { id: titleId, text: `Delete “${tag.name}”?` })]),
      el("div", { class: "modal-body" }, [
        el("p", { text: `The tag is removed from ${tag.count} material${tag.count === 1 ? "" : "s"}. The materials stay in the library.` }),
      ]),
      el("div", { class: "modal-actions" }, [
        el("button", { class: "button", type: "button", onclick: () => closeThis() }, "Keep it"),
        remove,
      ]),
    ]),
    { labelledBy: titleId }
  );

  remove.addEventListener("click", async () => {
    remove.disabled = true;
    try {
      await api.deleteTag(tag.id);
      notify.success(`Tag “${tag.name}” deleted`);
      await loadTagNames({ force: true });
      emit(EVENTS.dataChanged, { reason: "tags" });
      if (isScopeRoute("tag", tag.id)) navigate("/tags", { replace: true });
      closeThis();
      if (closeMenu) closeMenu();
      showTags();
    } catch (error) {
      remove.disabled = false;
      notify.error(error.message);
    }
  });
}

// ------------------------------------------------------------------- settings
export async function showSettings() {
  const body = start({ title: "Settings", hint: "Preferences are stored in the library database and apply to every device.", reload: () => showSettings() });

  const storageCard = el("div", { class: "card-block" }, [el("h3", { text: "Storage" }), el("div", { class: "spinner" })]);
  const libraryCard = settingsForm();
  const homeCard = el("div", { class: "card-block wide" }, [el("h3", { text: "Home page" }), el("div", { class: "spinner" })]);
  const appearanceCard = appearanceControls();
  const serverCard = el("div", { class: "card-block" }, [el("h3", { text: "Server" }), el("div", { class: "kv" }, [el("span", { class: "tile-muted", text: "Loading…" })])]);

  body.append(el("div", { class: "settings-grid" }, [appearanceCard, libraryCard, storageCard, serverCard, homeCard, clearCard(), backupsCard()]));

  try {
    if (!state.settings) await loadSettings();
    await renderHomeGroups(homeCard, state.settings);
  } catch (error) {
    clear(homeCard);
    homeCard.append(el("h3", { text: "Home page" }), el("p", { class: "field-error", text: error.message }));
  }

  try {
    const stats = await api.stats();
    renderStorage(storageCard, stats);
  } catch (error) {
    clear(storageCard);
    storageCard.append(el("h3", { text: "Storage" }), el("p", { class: "field-error", text: error.message }));
  }

  try {
    if (!state.settings) await loadSettings();
    renderServer(serverCard, state.settings);
  } catch (error) {
    clear(serverCard);
    serverCard.append(el("h3", { text: "Server" }), el("p", { class: "field-error", text: error.message }));
  }
}

function settingsForm() {
  const current = state.settings || {};
  const pageField = el("input", { type: "number", min: "1", max: "500", value: String(current.items_per_page || 60) });
  const thumbField = el("input", { type: "number", min: "64", max: "2048", step: "16", value: String(current.thumbnail_max_edge || 480) });
  const errorEl = el("p", { class: "field-error", hidden: true });
  const save = el("button", { class: "button primary", type: "button" }, "Save settings");

  save.addEventListener("click", async () => {
    save.disabled = true;
    errorEl.hidden = true;
    try {
      state.settings = await api.saveSettings({ items_per_page: pageField.value, thumbnail_max_edge: thumbField.value });
      pageField.value = String(state.settings.items_per_page);
      thumbField.value = String(state.settings.thumbnail_max_edge);
      notify.success("Settings saved — thumbnails are generated with the new size from now on");
      emit(EVENTS.requestReload, {});
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });

  return el("div", { class: "card-block" }, [
    el("h3", { text: "Library" }),
    el("div", { class: "field" }, [el("label", { text: "Materials per page" }), pageField, el("span", { class: "hint", text: "1–500. The feed loads one page at a time while scrolling." })]),
    el("div", { class: "field" }, [el("label", { text: "Thumbnail max edge (px)" }), thumbField, el("span", { class: "hint", text: "64–2048. Existing thumbnails keep their size until the library is reprocessed." })]),
    el("div", { class: "field" }, [
      el("label", { text: "Upload limit" }),
      el("input", { type: "text", value: `${current.max_upload_mb || "?"} MB per file`, disabled: "" }),
      el("span", { class: "hint", text: "Set with PROMPTDB_MAX_UPLOAD_MB in the server environment." }),
    ]),
    errorEl,
    el("div", { class: "modal-actions" }, save),
  ]);
}

// The home feed shows only these groups (groups.show_on_home). Empty selection
// means an empty home page: curation is the user's call, not a fallback.
async function renderHomeGroups(card, settings) {
  clear(card);
  const payload = await api.groups("limit=500&sort=name");
  const selected = new Set((settings.home_group_ids || []).map(Number));

  const rows = [];
  const list = el("div", { class: "home-list" });
  for (const group of payload.groups) {
    const box = el("input", { type: "checkbox" });
    box.checked = selected.has(Number(group.id));
    rows.push(box);
    list.append(
      el("label", { class: "home-row" }, [
        box,
        el("span", { class: "home-name", text: group.name }),
        el("span", { class: "home-count tile-muted", text: `${group.item_count} material${group.item_count === 1 ? "" : "s"}` }),
      ])
    );
  }

  const errorEl = el("p", { class: "field-error", hidden: true });
  const save = el("button", { class: "button primary", type: "button" }, "Save groups");
  const pickAll = (on) => {
    for (const box of rows) box.checked = on;
  };

  save.addEventListener("click", async () => {
    save.disabled = true;
    errorEl.hidden = true;
    const chosen = rows.map((box, index) => (box.checked ? Number(payload.groups[index].id) : null)).filter((id) => id !== null);
    try {
      state.settings = await api.saveSettings({ home_group_ids: chosen });
      notify.success(
        chosen.length ? `Home page shows ${chosen.length} group${chosen.length === 1 ? "" : "s"}` : "Home page is empty until you pick a group"
      );
      emit(EVENTS.requestReload, {});
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });

  card.append(
    el("h3", { text: "Home page" }),
    el("p", {
      class: "hint",
      text: "The home feed shows materials of the groups you tick. Everything stays available on the Groups page and in Favorites.",
    }),
    payload.groups.length
      ? list
      : el("p", { class: "hint", text: "No groups yet — put a material into a group first." }),
    el("div", { class: "tile-actions" }, [
      el("button", { class: "button ghost small", type: "button", onclick: () => pickAll(true) }, "Show all"),
      el("button", { class: "button ghost small", type: "button", onclick: () => pickAll(false) }, "Show none"),
    ]),
    errorEl,
    el("div", { class: "modal-actions" }, save)
  );
}

function appearanceControls() {
  const mode = currentMode();
  const buttons = el("div", { class: "segmented" });
  for (const option of themeModes()) {
    const label = option === "system" ? "System" : option === "light" ? "Light" : "Dark";
    buttons.append(
      el("button", {
        class: "chip",
        type: "button",
        dataset: { mode: option },
        "aria-pressed": option === mode ? "true" : "false",
        onclick: () => {
          setMode(option);
          for (const chipNode of buttons.querySelectorAll(".chip")) {
            chipNode.setAttribute("aria-pressed", chipNode.dataset.mode === option ? "true" : "false");
          }
          notify.info(`Theme: ${label}`);
        },
      }, [icon("theme", "small"), el("span", { text: label })])
    );
  }
  return el("div", { class: "card-block" }, [
    el("h3", { text: "Appearance" }),
    el("p", { class: "hint", text: "Light and dark palettes follow the specification; “System” follows the OS setting." }),
    buttons,
  ]);
}

function renderStorage(card, stats) {
  clear(card);
  const list = el("dl", { class: "kv" });
  const kinds = (stats.storage && stats.storage.kinds) || {};
  const labels = { originals: "Original files", thumbs: "Thumbnails", previews: "Video previews", uploads: "Pending uploads" };
  for (const [key, label] of Object.entries(labels)) {
    const entry = kinds[key];
    list.append(el("dt", { text: label }), el("dd", { text: entry ? `${formatBytes(entry.bytes)} · ${entry.files} file${entry.files === 1 ? "" : "s"}` : "—" }));
  }
  if (stats.storage) list.append(el("dt", { text: "Database" }), el("dd", { text: formatBytes(stats.storage.database_bytes) }));
  list.append(el("dt", { text: "Total" }), el("dd", { text: formatBytes((stats.storage && stats.storage.total_bytes) || 0) }));

  card.append(
    el("h3", { text: "Storage" }),
    el("div", { class: "stat-chips" }, [
      chip("image", `${stats.images} images`),
      chip("video", `${stats.videos} videos`),
      chip("settings", `${stats.with_prompt} with prompt`),
    ]),
    list,
    el("div", { class: "modal-actions" }, el("button", { class: "button ghost small", type: "button", onclick: () => showSettings() }, [icon("settings", "small"), "Refresh"]))
  );
}

function renderServer(card, settings) {
  clear(card);
  const list = el("dl", { class: "kv" });
  const rows = [
    ["PromptDB version", settings.version || "—"],
    ["Search engine", settings.search_engine === "fts5" ? "SQLite FTS5" : "LIKE fallback"],
    ["Authentication", settings.auth_enabled ? `enabled · user ${settings.username || ""}` : "disabled"],
    ["Upload limit", `${settings.max_upload_mb || "?"} MB`],
  ];
  for (const [label, value] of rows) list.append(el("dt", { text: label }), el("dd", { text: String(value) }));
  card.append(
    el("h3", { text: "Server" }),
    list,
    el("p", { class: "hint", text: "The Backups card below makes and restores copies from here; scripts/backup.sh does the same from the shell." })
  );
}

// -------------------------------------------------------------------- backups
function backupsCard() {
  const card = el("div", { class: "card-block wide" }, [el("h3", { text: "Backups" }), el("div", { class: "spinner" })]);
  const stalled = (error) => {
    clear(card);
    card.append(el("h3", { text: "Backups" }), el("p", { class: "field-error", text: error.message }));
  };
  api.backups().then((info) => renderBackups(card, info)).catch(stalled);
  return card;
}

function renderBackups(card, info) {
  clear(card);

  const dirField = el("input", { type: "text", value: info.dir || "", spellcheck: "false", placeholder: "/var/backups/promptdb" });
  const keepField = el("input", { type: "number", min: "0", max: String(info.max_keep), value: String(info.keep) });
  const timeField = el("input", { type: "time", value: info.auto_time || "00:00" });
  const auto = el("button", { class: "chip", type: "button", "aria-pressed": info.auto_enabled ? "true" : "false" }, [
    icon("archive", "small"),
    el("span", { text: "Daily copy" }),
  ]);
  auto.addEventListener("click", () => {
    auto.setAttribute("aria-pressed", auto.getAttribute("aria-pressed") === "true" ? "false" : "true");
  });

  const errorEl = el("p", { class: "field-error", hidden: true });
  const save = el("button", { class: "button small", type: "button" }, "Save");
  const create = el("button", { class: "button primary small", type: "button" }, [icon("archive", "small"), "Create backup now"]);
  const setBusy = (busy) => {
    save.disabled = busy;
    create.disabled = busy;
  };

  // An empty folder field means "keep the one the server already uses"; sending
  // "" back would be read as a request to reset it.
  const folder = () => dirField.value.trim();

  save.addEventListener("click", async () => {
    setBusy(true);
    errorEl.hidden = true;
    try {
      const body = { keep: keepField.value, auto_enabled: auto.getAttribute("aria-pressed") === "true" };
      if (folder()) body.dir = folder();
      if (timeField.value) body.auto_time = timeField.value;
      renderBackups(card, await api.saveBackupSettings(body));
      notify.success("Backup settings saved");
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
      setBusy(false);
    }
  });

  create.addEventListener("click", async () => {
    setBusy(true);
    errorEl.hidden = true;
    try {
      const body = {};
      if (folder()) body.dir = folder();
      if (keepField.value !== "") body.keep = keepField.value;
      const result = await api.createBackup(body);
      const removed = result.pruned || [];
      notify.success(removed.length ? `${result.archive.name} · removed ${removed.join(", ")}` : `${result.archive.name} saved`);
      renderBackups(card, result);
    } catch (error) {
      errorEl.hidden = false;
      errorEl.textContent = error.message;
      setBusy(false);
    }
  });

  const when = info.auto_enabled && info.next_run ? `Next automatic copy: ${formatDate(info.next_run)}.` : "";
  card.append(
    el("h3", { text: "Backups" }),
    el("p", { class: "hint", text: "One .tar.gz per copy: the database, every original file and a manifest — see docs/BACKUP.md." }),
    el("div", { class: "field" }, [
      el("label", { text: "Backup folder" }),
      dirField,
      el("span", {
        class: "hint",
        // A typed path is a path inside the container, so the folder the process can
        // actually write is named next to the field rather than guessed by the operator.
        text:
          "A folder on the server, never inside the data folder. A relative path is taken from the folder above it." +
          (info.writable_roots && info.writable_roots.length
            ? ` This process writes to: ${info.writable_roots.join(", ")} — in a container the disk is chosen on the host, by the mounted folder, so a path outside these cannot be created.`
            : ""),
      }),
    ]),
    el("div", { class: "field" }, [
      el("label", { text: "Copies to keep" }),
      keepField,
      el("span", { class: "hint", text: "0 keeps every copy. Older ones are removed as soon as a new one is written." }),
    ]),
    el("div", { class: "backup-schedule" }, [
      el("div", { class: "field" }, [el("label", { text: "Automatic at" }), timeField]),
      auto,
    ]),
    el("p", {
      class: "hint",
      text: info.auto_enabled
        ? `${when} The schedule lives in the library, so the app has to be running at that minute — nothing is installed on the host.`
        : "Automatic copies are off. The schedule lives in the library, so the app has to be running at that minute — nothing is installed on the host.",
    }),
    el("div", { class: "modal-actions" }, [save, create]),
    errorEl,
    archiveList(card, info),
    el("p", {
      class: "hint",
      text:
        info.last && info.last.file
          ? `Last copy made here: ${info.last.file} · ${info.last.status} · ${formatDate(info.last.run)}`
          : "No copy has been made from the app yet.",
    })
  );
}

function archiveList(card, info) {
  const list = el("div", { class: "backup-list" });
  if (!info.archives.length) {
    list.append(el("p", { class: "hint", text: info.exists ? "This folder holds no copies yet." : "The folder is created together with the first copy." }));
    return list;
  }
  for (const archive of info.archives) {
    list.append(
      el("div", { class: "backup-row" }, [
        el("div", { class: "backup-id" }, [
          el("span", { class: "backup-file", text: archive.name, title: archive.name }),
          el("span", { class: "hint", text: `${formatBytes(archive.bytes)} · ${formatDate(archive.modified_at)}` }),
        ]),
        el("div", { class: "backup-actions" }, [
          el("button", {
            class: "button ghost small",
            type: "button",
            title: "Download this copy",
            onclick: () => downloadUrl(api.backupDownloadUrl(archive.name)),
          }, icon("download", "small")),
          el("button", { class: "button ghost small", type: "button", onclick: () => restoreDialog(archive) }, [icon("left", "small"), "Restore"]),
          el("button", { class: "button ghost small", type: "button", title: "Delete this copy", onclick: () => removeDialog(card, archive) }, icon("trash", "small")),
        ]),
      ])
    );
  }
  return list;
}

function restoreDialog(archive) {
  ask({
    titleId: "backup-restore-title",
    title: "Restore this copy?",
    lines: [
      `${archive.name} (${formatBytes(archive.bytes)}) becomes the live library: its materials, groups and tags replace whatever is there now.`,
      "The current library is written to the backup folder first, so a restore can be undone the same way.",
    ],
    actionLabel: "Replace the library",
    actionIcon: "left",
    onConfirm: async () => {
      const result = await api.restoreBackup(archive.name);
      notify.success(`Restored ${result.from}`);
      window.location.reload();
    },
  });
}

function removeDialog(card, archive) {
  ask({
    titleId: "backup-remove-title",
    title: "Delete this copy?",
    lines: [`${archive.name} (${formatBytes(archive.bytes)}) will be removed from the backup folder.`],
    actionLabel: "Delete the copy",
    actionIcon: "trash",
    onConfirm: async () => {
      const info = await api.deleteBackup(archive.name);
      notify.success(`${archive.name} deleted`);
      renderBackups(card, info);
    },
  });
}

// ------------------------------------------------------------------- clear library
function plural(count, noun) {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function clearCard() {
  const card = el("div", { class: "card-block wide" }, [el("h3", { text: "Clear library" }), el("div", { class: "spinner" })]);
  loadClear(card);
  return card;
}

function loadClear(card) {
  Promise.all([api.groups("limit=500&sort=name"), api.stats()])
    .then(([payload, stats]) => renderClear(card, payload.groups, stats))
    .catch((error) => {
      clear(card);
      card.append(el("h3", { text: "Clear library" }), el("p", { class: "field-error", text: error.message }));
    });
}

function renderClear(card, groups, stats) {
  clear(card);

  const rows = [];
  const list = el("div", { class: "home-list" });
  const addRow = (name, total, ids) => {
    const box = el("input", { type: "checkbox" });
    rows.push({ box, name, total, ids });
    box.addEventListener("change", refreshNote);
    list.append(
      el("label", { class: "home-row" }, [
        box,
        el("span", { class: "home-name", text: name }),
        el("span", { class: "home-count tile-muted", text: plural(total, "material") }),
      ])
    );
  };
  for (const group of groups) addRow(group.name, group.item_count, [String(group.id)]);
  addRow("No group", stats.ungrouped, ["none"]);

  const copyFirst = el("input", { type: "checkbox" });
  copyFirst.checked = true;

  const note = el("span", { class: "hint" });
  const chosen = () => rows.filter((row) => row.box.checked);
  const clearSelected = el("button", { class: "button danger", type: "button" }, [icon("trash", "small"), "Clear the selection"]);
  const clearEverything = el("button", { class: "button danger ghost", type: "button" }, [icon("trash", "small"), "Clear everything"]);

  function refreshNote() {
    const picked = chosen();
    const total = picked.reduce((sum, row) => sum + row.total, 0);
    note.textContent = picked.length
      ? `${plural(picked.length, "group")} selected · up to ${plural(total, "material")}`
      : "Tick a group, or \u201cNo group\u201d for the materials that never got one.";
    clearSelected.disabled = !picked.length;
  }
  refreshNote();

  const scopeLines = (names) => [
    `${names.join(", ")} — the materials of these listings will be removed from the library, together with their original files, thumbnails and previews.`,
    "The groups and tags themselves stay, so the structure you built survives.",
    copyFirst.checked
      ? "A safety copy of the whole library is written first: restore it from the Backups card below if you change your mind."
      : "No safety copy will be written, and this cannot be undone.",
  ];

  clearSelected.addEventListener("click", () => {
    const picked = chosen();
    if (!picked.length) return;
    ask({
      titleId: "clear-selected-title",
      title: "Clear the selected materials?",
      lines: scopeLines(picked.map((row) => `\u201c${row.name}\u201d`)),
      actionLabel: "Remove them",
      actionIcon: "trash",
      onConfirm: async () => runClear(card, { group_ids: picked.flatMap((row) => row.ids), backup: copyFirst.checked }),
    });
  });

  clearEverything.addEventListener("click", () => {
    ask({
      titleId: "clear-all-title",
      title: "Empty the whole library?",
      lines: [
        "Every material, its original file, its thumbnails and its previews are removed. Nothing is left in the feed.",
        "Groups and tags stay; only what is inside them goes away.",
        copyFirst.checked
          ? "A safety copy of the whole library is written first: restore it from the Backups card below if you change your mind."
          : "No safety copy will be written, and this cannot be undone.",
      ],
      actionLabel: "Empty the library",
      actionIcon: "trash",
      confirmWord: "clear",
      onConfirm: async () => runClear(card, { all: true, backup: copyFirst.checked }),
    });
  });

  card.append(
    el("h3", { text: "Clear library" }),
    el("p", {
      class: "hint",
      text: "Removes materials and the files they were stored with. Clearing a group also removes materials that belong to another group as well.",
    }),
    list,
    el("label", { class: "check" }, [copyFirst, el("span", { text: "Write a safety copy first" })]),
    note,
    el("div", { class: "modal-actions" }, [clearEverything, clearSelected])
  );
}

async function runClear(card, body) {
  const result = await api.clearLibrary(body);
  notify.success(result.backup ? `${plural(result.removed, "material")} removed · safety copy ${result.backup}` : `${plural(result.removed, "material")} removed`);
  emit(EVENTS.dataChanged, { reason: "clear" });
  emit(EVENTS.requestReload, { reason: "clear" });
  loadClear(card);
}

function ask({ titleId, title, lines, actionLabel, actionIcon, confirmWord = null, onConfirm }) {
  const action = el("button", { class: "button danger", type: "button" }, [icon(actionIcon, "small"), actionLabel]);
  const body = lines.map((text) => el("p", { text }));
  let unlock = null;
  if (confirmWord) {
    // A wipe of the whole library deserves more than one click: the button stays
    // dead until the word is typed.
    unlock = el("input", { type: "text", autocomplete: "off", spellcheck: "false", placeholder: confirmWord, "aria-label": `Type ${confirmWord} to confirm` });
    action.disabled = true;
    unlock.addEventListener("input", () => {
      action.disabled = unlock.value.trim().toLowerCase() !== confirmWord;
    });
    body.push(el("div", { class: "field" }, [el("label", { text: `Type \u201c${confirmWord}\u201d to confirm` }), unlock]));
  }
  const node = el("div", { class: "modal confirm" }, [
    el("div", { class: "modal-head" }, [el("h2", { id: titleId, text: title })]),
    el("div", { class: "modal-body" }, body),
    el("div", { class: "modal-actions" }, [el("button", { class: "button", type: "button", onclick: () => closeThis() }, "Cancel"), action]),
  ]);
  const closeThis = openModal(node, { labelledBy: titleId });
  if (unlock) requestAnimationFrame(() => unlock.focus());
  action.addEventListener("click", async () => {
    action.disabled = true;
    try {
      await onConfirm();
      closeThis();
    } catch (error) {
      action.disabled = false;
      notify.error(error.message);
    }
  });
}

// --------------------------------------------------------------- scope header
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

// --------------------------------------------------------------------- shared
function start({ title, hint, reload, actions = [], search = null, select = null }) {
  if (!panelEl) return null;
  panelEl.hidden = false;
  clear(panelEl);

  const head = el("div", { class: "panel-head" }, [el("h1", { text: title })]);
  if (search) {
    const input = el("input", { type: "search", class: "panel-search", placeholder: search.placeholder, value: search.value || "" });
    input.addEventListener("input", () => search.onInput(input.value));
    head.append(el("div", { class: "inline-form" }, input));
  }
  if (select) {
    const dropdown = el("select", { class: "panel-select" });
    for (const [value, label] of select.options) {
      const option = el("option", { value, text: label });
      if (value === select.value) option.selected = true;
      dropdown.append(option);
    }
    dropdown.addEventListener("change", () => select.onChange(dropdown.value));
    head.append(dropdown);
  }
  head.append(el("span", { class: "spacer" }));

  panelEl.append(head);
  if (hint) panelEl.append(el("p", { class: "tile-muted", text: hint }));
  panelEl.append(el("div", { class: "panel-actions" }, [...actions, el("button", { class: "button ghost small", type: "button", onclick: () => reload() }, [icon("settings", "small"), "Reload"])]));
  const body = el("div", { class: "panel-body" });
  panelEl.append(body);
  return body;
}

function chip(iconName, text) {
  return el("span", { class: "tag-pill" }, [icon(iconName, "small"), el("span", { text })]);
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
  body.append(
    el("div", { class: "empty" }, [
      el("div", { class: "empty-art" }, icon("settings")),
      el("h2", { text: "Could not load this view" }),
      el("p", { text: error.message }),
      el("div", { class: "modal-actions" }, el("button", { class: "button", type: "button", onclick: () => reload() }, "Try again")),
    ])
  );
  notify.error(error.message);
}
