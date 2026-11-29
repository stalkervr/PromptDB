/* Uploads: file picker, push to the server, create library items (spec §5). */

import { api } from "./api.js";
import { notify } from "./toast.js";

export const ACCEPT = "image/png,image/jpeg,image/webp,image/gif,image/bmp,image/avif,video/mp4,video/quicktime,video/webm";

let picker = null;
let pending = null;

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
  const body = {
    upload_id: upload.upload_id,
    title: fields.title !== undefined ? fields.title : titleFromName(upload.original_name),
    use_metadata_hints: fields.useMetadataHints !== false,
  };
  for (const key of ["description", "prompt", "negative_prompt", "model_name", "seed", "sampler", "steps", "cfg_scale", "is_favorite"]) {
    const value = fields[key === "is_favorite" ? "isFavorite" : key];
    if (value !== undefined && value !== null && value !== "") body[key] = value;
  }
  if (Array.isArray(fields.groups) && fields.groups.length) body.groups = fields.groups;
  if (Array.isArray(fields.tags) && fields.tags.length) body.tags = fields.tags;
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
  }
  for (const problem of problems) notify.error(problem);
  return created;
}

export function titleFromName(name) {
  const withoutExtension = String(name || "").replace(/\.[^./\\]+$/, "");
  const spaced = withoutExtension.replace(/[-_]+/g, " ").replace(/\s+/g, " ").trim();
  return spaced.slice(0, 200);
}
