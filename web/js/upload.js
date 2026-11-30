/* Adding materials: file picker, the upload form, quick drag-and-drop (spec §5). */

import { api } from "./api.js";
import { EVENTS, emit } from "./bus.js";
import { clear, el, formatBytes, icon } from "./dom.js";
import { openModal } from "./modal.js";
import { loadTagNames, state } from "./state.js";
import { notify } from "./toast.js";

export const ACCEPT = "image/png,image/jpeg,image/webp,image/gif,image/bmp,image/avif,video/mp4,video/quicktime,video/webm";

const HINT_FIELDS = ["prompt", "negative_prompt", "model_name", "seed", "sampler", "steps", "cfg_scale"];
const BATCH_HINT = "Empty fields are filled from each file's own parameters. A value you type here is used for every file in the list.";
const CORE_FIELDS = ["prompt", "negative_prompt"];

let picker = null;
let pending = null;
let formSession = null;

export function pickFiles(accept = ACCEPT) {
  const input = ensurePicker();
  input.accept = accept;
  return new Promise((resolve) => {
    if (pending) pending([]);
    pending = resolve;
    input.click();
  });
}

function ensurePicker() {
  if (picker) return picker;
  picker = document.createElement("input");
  picker.type = "file";
  picker.multiple = true;
  picker.className = "visually-hidden";
  picker.tabIndex = -1;
  picker.setAttribute("aria-hidden", "true");
  picker.addEventListener("change", () => {
    const resolve = pending;
    pending = null;
    const files = filesFrom(picker);
    picker.value = "";
    if (resolve) resolve(files);
  });
  picker.addEventListener("cancel", () => {
    const resolve = pending;
    pending = null;
    if (resolve) resolve([]);
  });
  document.body.append(picker);
  return picker;
}

function filesFrom(input) {
  return input.files ? [...input.files] : [];
}

// ------------------------------------------------------------------- pipeline
export async function createFromUpload(file, fields = {}) {
  const upload = await api.upload(file);
  return createItemFromUpload(upload, fields);
}

export async function createItemFromUpload(upload, fields = {}) {
  const body = {
    upload_id: upload.upload_id,
    title: fields.title !== undefined ? fields.title : titleFromName(upload.original_name),
    use_metadata_hints: fields.useMetadataHints !== false,
  };
  for (const key of ["description", "prompt", "negative_prompt", "model_name", "seed", "sampler", "steps", "cfg_scale", "extra_parameters"]) {
    const value = fields[key];
    if (value !== undefined && value !== null && value !== "") body[key] = value;
  }
  if (fields.isFavorite !== undefined) body.is_favorite = Boolean(fields.isFavorite);
  if (Array.isArray(fields.groups)) body.groups = fields.groups;
  if (Array.isArray(fields.tags)) body.tags = fields.tags;
  return api.createItem(body);
}

export async function quickAdd(files, { onCreated = null } = {}) {
  if (!files.length) return 0;
  const started = Date.now();
  let created = 0;
  const problems = [];
  for (const file of files) {
    try {
      const item = await createFromUpload(file);
      created += 1;
      if (onCreated) onCreated(item, file);
    } catch (error) {
      problems.push(`${file.name}: ${error.message}`);
    }
  }
  if (created) {
    const seconds = Math.max(1, Math.round((Date.now() - started) / 1000));
    notify.success(`Added ${created} material${created === 1 ? "" : "s"} in ${seconds}s`);
    emit(EVENTS.dataChanged, { reason: "upload" });
    emit(EVENTS.requestReload, {});
  }
  for (const problem of problems) notify.error(problem);
  return created;
}

export function titleFromName(name) {
  const withoutExtension = String(name || "").replace(/\.[^./\\]+$/, "");
  const spaced = withoutExtension.replace(/[-_]+/g, " ").replace(/\s+/g, " ").trim();
  return spaced.slice(0, 200);
}

// --------------------------------------------------------------- upload modal
export function isUploadFormOpen() {
  return Boolean(formSession);
}

export function openUploadForm(files = []) {
  if (formSession) {
    formSession.stage(files);
    return formSession;
  }
  return buildForm(files);
}

function buildForm(initialFiles) {
  const session = {
    root: el("div", { class: "modal upload-modal" }),
    entries: [],
    controls: {},
    tags: [],
    extraGroups: [],
    statusEl: el("div", { class: "upload-status", text: "No files selected yet." }),
    close: null,
    saving: false,
    stage: null,
    groupRows: [],
    touched: new Set(),
    prefilled: new Set(),
  };
  formSession = session;

  const queue = el("div", { class: "upload-queue" });
  const groupList = el("div", { class: "group-picker", text: "Loading groups…" });
  const newGroupField = el("input", { type: "text", placeholder: "New group name", "aria-label": "New group name" });
  const tagChips = el("div", { class: "chip-list" });
  const tagField = el("input", { type: "text", list: "tag-suggestions", placeholder: "Type a tag, press Enter" });
  tagField.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== ",") return;
    event.preventDefault();
    addTags(tagField.value);
    tagField.value = "";
  });

  const fields = {
    prompt: textareaField("Prompt", "The text that produced this material."),
    negative_prompt: textareaField("Negative prompt", ""),
    description: textareaField("Description", "Your own notes."),
    extra_parameters: textareaField("Extra parameters", "Free text or JSON, for example {\"lora\": \"add-detail:0.6\"}"),
    model_name: inputField("text", "Model"),
    seed: inputField("text", "Seed"),
    sampler: inputField("text", "Sampler"),
    steps: inputField("number", "Steps"),
    cfg_scale: inputField("number", "CFG scale"),
  };
  const favorite = checkboxField("Add to favorites");
  for (const [key, field] of Object.entries(fields)) {
    session.controls[key] = field.input;
    // The form is shared by the whole queue, so only what the user typed by hand
    // may travel to every file. Values copied from a file's metadata stay with
    // that file: the server fills them in per upload.
    field.input.addEventListener("input", () => session.touched.add(key));
  }
  session.controls.favorite = favorite.input;

  const saveButton = el("button", { class: "button primary", type: "button" }, [icon("plus", "small"), "Save to library"]);
  saveButton.disabled = true;
  saveButton.addEventListener("click", () => save(session, saveButton));

  const choose = () => pickFiles().then((picked) => session.stage(picked));
  const drop = el("div", { class: "dropzone", tabindex: "0", role: "button" }, [
    icon("image"),
    el("strong", { text: "Choose files or drop them here" }),
    el("span", { class: "hint", text: dropHint() }),
  ]);
  drop.addEventListener("click", choose);
  drop.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      choose();
    }
  });
  drop.addEventListener("dragover", (event) => {
    event.preventDefault();
    drop.classList.add("is-over");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("is-over"));
  drop.addEventListener("drop", (event) => {
    event.preventDefault();
    drop.classList.remove("is-over");
    session.stage(event.dataTransfer && event.dataTransfer.files ? [...event.dataTransfer.files] : []);
  });

  const groupField = el("div", { class: "field" }, [
    el("label", { text: "Groups" }),
    groupList,
    el("div", { class: "inline-form" }, [newGroupField, el("button", { class: "button small ghost", type: "button", onclick: () => addGroup(newGroupField) }, "Add group")]),
  ]);
  const tagFieldWrap = el("div", { class: "field" }, [
    el("label", { text: "Tags" }),
    tagChips,
    el("div", { class: "inline-form" }, [tagField, el("span", { class: "hint", text: "Unknown tags are created automatically." })]),
  ]);

  // Only the prompts and the group picker stay on the surface; everything else
  // is secondary and lives in a collapsed block. Hidden fields still hold the
  // values prefilled from file metadata, so nothing is lost on save.
  const advancedGrid = el("div", { class: "form-grid", id: "upload-advanced" }, [
    wide(fields.description.wrap),
    wide(tagFieldWrap),
    fields.model_name.wrap,
    fields.seed.wrap,
    fields.sampler.wrap,
    fields.steps.wrap,
    fields.cfg_scale.wrap,
    wide(fields.extra_parameters.wrap),
    wide(favorite.wrap),
  ]);
  advancedGrid.hidden = true;

  const advancedNote = el("span", { class: "advanced-note", hidden: true });
  const advancedToggle = el("button", { class: "button small ghost advanced-toggle", type: "button", "aria-expanded": "false", "aria-controls": "upload-advanced" }, [icon("chevron", "small"), "More fields", advancedNote]);
  session.advancedNote = advancedNote;
  advancedToggle.addEventListener("click", () => {
    const open = advancedGrid.hidden;
    advancedGrid.hidden = !open;
    advancedToggle.classList.toggle("is-open", open);
    advancedToggle.setAttribute("aria-expanded", open ? "true" : "false");
    // The body scrolls, so bring whatever just changed back into the viewport.
    const target = open ? advancedGrid : advancedToggle;
    requestAnimationFrame(() => target.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  });

  session.root.append(
    el("div", { class: "modal-head" }, [
      el("h2", { id: "upload-title", text: "Add materials" }),
      el("button", { class: "icon-button", type: "button", title: "Close (Esc)", "aria-label": "Close", onclick: () => session.close() }, [icon("close")]),
    ]),
    el("div", { class: "modal-scroll upload-body" }, [
      drop,
      el("div", { class: "upload-status-row" }, [
        session.statusEl,
        el("button", { class: "button small ghost", type: "button", onclick: choose }, "Choose files"),
      ]),
      queue,
      el("p", { class: "hint", text: BATCH_HINT }),
      el("div", { class: "form-grid" }, [
        wide(fields.prompt.wrap),
        wide(fields.negative_prompt.wrap),
        wide(groupField),
      ]),
      el("div", { class: "advanced-head" }, [advancedToggle]),
      advancedGrid,
    ]),
    el("div", { class: "modal-actions" }, [
      el("button", { class: "button", type: "button", onclick: () => session.close() }, "Cancel"),
      saveButton,
    ])
  );

  function addGroup(field) {
    const name = field.value.trim();
    if (!name) return;
    if (!session.extraGroups.some((existing) => existing.toLowerCase() === name.toLowerCase())) session.extraGroups.push(name);
    field.value = "";
    renderGroupPicker(session);
  }

  function addTags(value) {
    for (const part of String(value || "").split(",")) {
      const name = part.trim();
      if (!name) continue;
      if (session.tags.some((existing) => existing.toLowerCase() === name.toLowerCase())) continue;
      session.tags.push(name);
    }
    renderTagChips(session);
  }

  session.stage = (files) => stageFiles(session, files);
  session.sharedValues = () => sharedValues(session, tagField);
  session.renderTagChips = () => renderTagChips(session);
  session.saveButton = saveButton;

  session.close = openModal(session.root, {
    dismissible: false,
    labelledBy: "upload-title",
    onClose: () => {
      formSession = null;
      disposeSession(session);
    },
  });

  renderTagChips(session);
  refreshStatus(session);
  loadGroups(session);
  loadTagNames();
  if (initialFiles.length) session.stage(initialFiles);
  return session;
}

function sharedValues(session, tagField) {
  const groups = [];
  for (const checkbox of session.root.querySelectorAll(".group-picker input[type=checkbox]")) {
    if (checkbox.checked) groups.push(checkbox.value);
  }
  for (const name of session.extraGroups) {
    if (!groups.some((group) => String(group).toLowerCase() === name.toLowerCase())) groups.push(name);
  }
  const pendingTag = tagField.value.trim();
  const tags = pendingTag ? [...session.tags, pendingTag] : [...session.tags];
  const value = (key) => (session.touched.has(key) ? session.controls[key].value.trim() : "");
  return {
    title: undefined,
    prompt: value("prompt"),
    negative_prompt: value("negative_prompt"),
    description: value("description"),
    extra_parameters: value("extra_parameters"),
    model_name: value("model_name"),
    seed: value("seed"),
    sampler: value("sampler"),
    steps: value("steps"),
    cfg_scale: value("cfg_scale"),
    isFavorite: session.controls.favorite.checked,
    groups,
    tags,
  };
}

async function save(session, saveButton) {
  const ready = session.entries.filter((entry) => entry.upload && !entry.item);
  if (!ready.length) {
    notify.error("Choose at least one file first.");
    return;
  }
  const values = session.sharedValues();
  session.saving = true;
  saveButton.disabled = true;
  let created = 0;
  let failed = 0;
  for (const entry of ready) {
    setEntryState(entry, "saving", "Saving…");
    try {
      entry.item = await createItemFromUpload(entry.upload, { ...values, title: entry.titleInput.value.trim() });
      entry.uploadId = null;
      created += 1;
      setEntryState(entry, "done", "Saved");
      dropAutoFilled(session);
      refreshSharedPrefill(session);
      emit(EVENTS.itemUpdated, { item: entry.item });
    } catch (error) {
      failed += 1;
      setEntryState(entry, "error", error.message);
    }
    refreshStatus(session);
  }
  session.saving = false;
  if (created) {
    notify.success(`Added ${created} material${created === 1 ? "" : "s"} to the library`);
    emit(EVENTS.dataChanged, { reason: "upload" });
    emit(EVENTS.requestReload, {});
  }
  if (failed) notify.error(`${failed} file${failed === 1 ? "" : "s"} could not be saved — see the list for details.`);
  refreshStatus(session);
  if (created && !failed) session.close();
}

// ---------------------------------------------------------------- staging
function stageFiles(session, files) {
  for (const file of files || []) {
    if (!file) continue;
    if (file.size === 0) {
      notify.error(`${file.name}: the file is empty.`);
      continue;
    }
    const limit = maxUploadBytes();
    if (limit && file.size > limit) {
      notify.error(`${file.name}: larger than the ${formatBytes(limit)} upload limit.`);
      continue;
    }
    const entry = addEntry(session, file);
    stageEntry(session, entry);
  }
  if (pendingCount(session) > 1) dropAutoFilled(session);
}

function pendingCount(session) {
  // Files still in the queue, including the ones whose upload has not finished:
  // a second file is known about before its metadata arrives.
  return session.entries.filter((entry) => !entry.item).length;
}

function refreshSharedPrefill(session) {
  const waiting = session.entries.filter((candidate) => !candidate.item && candidate.upload);
  if (waiting.length === 1) prefillFromHints(session, waiting[0].upload.metadata_hints || {});
}

function dropAutoFilled(session) {
  for (const key of session.prefilled) {
    if (session.touched.has(key)) continue;
    const control = session.controls[key];
    if (control) control.value = "";
  }
  session.prefilled.clear();
  if (session.advancedNote) session.advancedNote.hidden = true;
}

function addEntry(session, file) {
  const preview = document.createElement(file.type.startsWith("video/") ? "video" : "img");
  preview.alt = "";
  preview.muted = true;
  const objectUrl = URL.createObjectURL(file);
  preview.src = objectUrl;
  const titleInput = el("input", { type: "text", value: titleFromName(file.name), "aria-label": "Title" });
  const stateEl = el("div", { class: "state", text: "Uploading…" });
  const entry = { file, preview, titleInput, stateEl, objectUrl, upload: null, uploadId: null, item: null, uploading: true, error: "", row: null };
  entry.row = el("div", { class: "upload-item" }, [
    preview,
    el("div", { class: "upload-meta" }, [
      el("div", { class: "name", text: `${file.name} · ${formatBytes(file.size)}` }),
      titleInput,
      stateEl,
    ]),
    el("button", { class: "icon-button", type: "button", title: "Remove this file", "aria-label": "Remove this file", onclick: () => removeEntry(session, entry) }, [
      icon("trash", "small"),
    ]),
  ]);
  session.entries.push(entry);
  session.root.querySelector(".upload-queue").append(entry.row);
  refreshStatus(session);
  return entry;
}

async function stageEntry(session, entry) {
  try {
    const upload = await api.upload(entry.file);
    if (!session.entries.includes(entry)) return;
    entry.upload = upload;
    entry.uploadId = upload.upload_id;
    entry.uploading = false;
    const found = prefillFromHints(session, upload.metadata_hints || {});
    const detail = describeUpload(upload);
    setEntryState(entry, "ready", found ? `${detail} · parameters found in file metadata` : detail);
  } catch (error) {
    if (!session.entries.includes(entry)) return;
    entry.uploading = false;
    setEntryState(entry, "error", error.message);
  }
  refreshStatus(session);
}

function prefillFromHints(session, hints) {
  // Prefilling only makes sense while the queue holds a single file; with two or
  // more files waiting, the form cannot show every file's own parameters at once.
  const single = pendingCount(session) <= 1;
  let used = false;
  let hidden = 0;
  for (const key of HINT_FIELDS) {
    const control = session.controls[key];
    const value = hints[key];
    if (!control || value === undefined || value === null || value === "") continue;
    if (!single) {
      used = true;
      if (!CORE_FIELDS.includes(key)) hidden += 1;
      continue;
    }
    if (control.value.trim() || session.touched.has(key)) continue;
    control.value = String(value);
    session.prefilled.add(key);
    used = true;
    if (!CORE_FIELDS.includes(key)) hidden += 1;
  }
  const note = session.advancedNote;
  if (note) {
    if (!hidden) {
      note.hidden = true;
    } else {
      note.textContent = single ? `${hidden} filled from file` : "kept per file";
      note.hidden = false;
    }
  }
  return used;
}

function describeUpload(upload) {
  const bits = [upload.mime_type || "file"];
  if (upload.width && upload.height) bits.push(`${upload.width}×${upload.height}`);
  return bits.join(" · ");
}

function setEntryState(entry, kind, message) {
  entry.row.classList.toggle("is-error", kind === "error");
  entry.row.classList.toggle("is-done", kind === "done");
  entry.error = kind === "error" ? message : "";
  entry.stateEl.textContent = message;
}

function removeEntry(session, entry) {
  const index = session.entries.indexOf(entry);
  if (index !== -1) session.entries.splice(index, 1);
  entry.row.remove();
  if (entry.objectUrl) URL.revokeObjectURL(entry.objectUrl);
  if (entry.uploadId && !entry.item) api.cancelUpload(entry.uploadId).catch(() => undefined);
  refreshSharedPrefill(session);
  refreshStatus(session);
}

function disposeSession(session) {
  for (const entry of session.entries) {
    if (entry.objectUrl) URL.revokeObjectURL(entry.objectUrl);
    if (entry.uploadId && !entry.item) api.cancelUpload(entry.uploadId).catch(() => undefined);
  }
}

function refreshStatus(session) {
  const saved = session.entries.filter((entry) => entry.item).length;
  const staged = session.entries.filter((entry) => entry.upload && !entry.item).length;
  const failed = session.entries.filter((entry) => entry.error).length;
  const parts = [];
  if (saved) parts.push(`${saved} saved`);
  if (staged) parts.push(`${staged} ready to save`);
  if (failed) parts.push(`${failed} failed`);
  if (session.entries.some((entry) => entry.uploading)) parts.push("uploading…");
  session.statusEl.textContent = parts.length ? parts.join(" · ") : "No files selected yet.";
  if (session.saveButton && !session.saving) session.saveButton.disabled = staged === 0;
}

function renderTagChips(session) {
  const container = session.root.querySelector(".field .chip-list");
  if (!container) return;
  clear(container);
  if (!session.tags.length) {
    container.append(el("span", { class: "tile-muted", text: "No tags chosen yet." }));
    return;
  }
  for (const tag of session.tags) {
    container.append(
      el("span", { class: "tag-pill is-removable" }, [
        el("span", { text: tag }),
        el("button", {
          class: "chip-remove",
          type: "button",
          title: `Remove tag ${tag}`,
          "aria-label": `Remove tag ${tag}`,
          onclick: () => {
            session.tags = session.tags.filter((existing) => existing !== tag);
            renderTagChips(session);
          },
        }, [icon("close", "small")]),
      ])
    );
  }
}

async function loadGroups(session) {
  const container = session.root.querySelector(".group-picker");
  try {
    session.groupRows = (await api.groups("limit=500&sort=name")).groups;
    renderGroupPicker(session);
  } catch (error) {
    clear(container);
    container.append(el("span", { class: "field-error", text: error.message }));
  }
}

function renderGroupPicker(session) {
  const container = session.root.querySelector(".group-picker");
  if (!container) return;
  const groups = session.groupRows || [];
  clear(container);
  if (!groups.length && !session.extraGroups.length) {
    container.append(el("span", { class: "tile-muted", text: "No groups yet — create one below." }));
    return;
  }
  for (const group of groups) {
    container.append(
      el("label", { class: "group-option" }, [
        el("input", { type: "checkbox", value: String(group.id) }),
        el("span", { text: group.name }),
        el("span", { class: "count", text: String(group.item_count) }),
      ])
    );
  }
  for (const name of session.extraGroups) {
    container.append(el("span", { class: "tag-pill", text: name }));
  }
}

function maxUploadBytes() {
  const mb = Number(state.settings && state.settings.max_upload_mb);
  return Number.isFinite(mb) && mb > 0 ? mb * 1024 * 1024 : 0;
}

function dropHint() {
  const mb = Number(state.settings && state.settings.max_upload_mb);
  return `JPG, PNG, WEBP, GIF, AVIF, MP4, WEBM, MOV.${mb ? ` Up to ${mb} MB per file.` : ""}`;
}

// ------------------------------------------------------------------- builders
function inputField(type, label) {
  const input = el("input", { type });
  return { wrap: el("div", { class: "field" }, [el("label", { text: label }), input]), input };
}

function textareaField(label, placeholder) {
  const input = el("textarea", { rows: "4" });
  if (placeholder) input.placeholder = placeholder;
  return { wrap: el("div", { class: "field" }, [el("label", { text: label }), input]), input };
}

function checkboxField(label) {
  const input = el("input", { type: "checkbox" });
  return { wrap: el("label", { class: "check" }, [input, el("span", { text: label })]), input };
}

function wide(node) {
  node.classList.add("wide");
  return node;
}
