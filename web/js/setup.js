/* The first-run window (spec §14): the instance configures itself in the browser.

Until this form is answered the server serves nothing else, so for that one moment
the window *is* the application. It asks for what the environment used to have to
say: the one account, where the library and its copies live, how often a copy is
written, and on which address the app listens. The answers go into the database, so
a recreated container starts as the instance its owner set up.
*/

import { api } from "./api.js";
import { el, icon } from "./dom.js";
import { openModal } from "./modal.js";
import { notify } from "./toast.js";

let closeWindow = null;

export function isSetupOpen() {
  return closeWindow !== null;
}

export async function openSetup() {
  if (closeWindow) return;
  let status;
  try {
    status = await api.setupStatus();
  } catch (error) {
    notify.error(error.message);
    return;
  }
  build(status.suggestions || {});
}

function build(suggested) {
  const limits = suggested.limits || {};
  const library = limits.library || {};
  const roots = (suggested.writable_roots || []).join(", ");
  // The deployment decides the two folders when it fixes them (a container mounts its
  // disk), so the window shows where they are instead of asking for a path that cannot be
  // created here. The values still appear: an operator has to know which folder to mount.
  const foldersFixed = suggested.fixed_folders === true;

  const username = inputField("text", "Username", {
    value: suggested.username || "admin",
    autocomplete: "username",
    maxlength: limits.username_max,
    "data-autofocus": "",
  });
  const password = inputField("password", "Password", { autocomplete: "new-password" });
  const repeated = inputField("password", "Repeat the password", { autocomplete: "new-password" });
  const askPassword = checkboxField("Ask for this password when opening the library");
  askPassword.input.checked = suggested.auth_enabled !== false;

  const dataDir = foldersFixed ? null : inputField("text", "Data folder", { value: suggested.data_dir, spellcheck: "false" });
  const backupDir = foldersFixed ? null : inputField("text", "Backup folder", { value: suggested.backup_dir, spellcheck: "false" });
  const autoBackup = checkboxField("Write a copy automatically");
  autoBackup.input.checked = suggested.backup_auto_enabled !== false;
  const backupTime = inputField("time", "At", { value: suggested.backup_time || "00:00" });
  const keep = inputField("number", "Copies to keep", {
    value: number(suggested.backup_keep, 3),
    min: "0",
    max: limits.keep_max,
  });

  const perPage = inputField("number", "Materials per page", {
    value: number(suggested.items_per_page, 60),
    min: rangeMin(library.items_per_page, 1),
    max: rangeMax(library.items_per_page, 500),
  });
  const thumbEdge = inputField("number", "Thumbnail max edge (px)", {
    value: number(suggested.thumbnail_max_edge, 480),
    min: rangeMin(library.thumbnail_max_edge, 64),
    max: rangeMax(library.thumbnail_max_edge, 2048),
  });
  const host = inputField("text", "Listen on", { value: suggested.host, spellcheck: "false" });
  const port = inputField("number", "Port", { value: number(suggested.port, 8765), min: "1", max: limits.port_max });

  const errorEl = el("p", { class: "field-error", hidden: true });
  const submit = el("button", { class: "button primary", type: "submit", text: "Start using the library" });

  const advancedGrid = el("div", { class: "form-grid setup-extra", id: "setup-advanced" }, [
    perPage.wrap,
    thumbEdge.wrap,
    host.wrap,
    port.wrap,
  ]);
  advancedGrid.hidden = true;
  const advancedToggle = el(
    "button",
    {
      class: "button small ghost advanced-toggle",
      type: "button",
      "aria-expanded": "false",
      "aria-controls": "setup-advanced",
    },
    [icon("chevron", "small"), "Feed and address"]
  );
  advancedToggle.addEventListener("click", () => {
    const open = advancedGrid.hidden;
    advancedGrid.hidden = !open;
    advancedToggle.classList.toggle("is-open", open);
    advancedToggle.setAttribute("aria-expanded", open ? "true" : "false");
    advancedGrid.scrollIntoView({ block: "nearest" });
  });

  const body = el("div", { class: "setup-form" }, [
    section("Who may open it", [
      el("div", { class: "form-grid" }, [username.wrap, el("div"), password.wrap, repeated.wrap]),
      askPassword.wrap,
      el("span", {
        class: "hint",
        text: "Any password you like — there is no length or complexity rule. Leave the box unticked to open the library without asking.",
      }),
    ]),
    section("Where it lives", [
      foldersFixed
        ? el("div", { class: "fixed-folders" }, [folderRow("Data folder", suggested.data_dir), folderRow("Copies folder", suggested.backup_dir)])
        : el("div", { class: "form-grid" }, [
            wide(fieldWithDataDir(dataDir, "Everything the library owns: the database, the originals, the thumbnails.")),
            wide(fieldWithDataDir(backupDir, "The copies the app writes. Never put it inside the data folder.")),
          ]),
      el("span", {
        class: "hint",
        // The two paths are seen by the process, not by the browser: in a container a host
        // path is unreachable unless it is mounted, and the operator has to hear that here
        // rather than from a Permission denied.
        text: foldersFixed
          ? "These folders are set by the deployment, not here: in Docker they are the mounted folders of docker-compose.yml (PROMPTDB_DATA_HOST / PROMPTDB_BACKUP_HOST), on the host PROMPTDB_DATA_DIR / PROMPTDB_BACKUP_DIR. Change them there and restart — the library keeps its settings."
          : "Changing the data folder moves the library there — only while it is empty, which is why this is offered now." +
            (roots
              ? ` This process writes to: ${roots}. In a container the disk is chosen on the host, by the mounted folders, so a path outside them cannot be created here — and a folder that is not mounted is gone when the container is recreated.`
              : " In a container, name a folder the container mounts (/data, /backups by default): any other path is gone when the container is recreated."),
      }),
    ]),
    section("Copies", [
      autoBackup.wrap,
      el("div", { class: "backup-schedule" }, [backupTime.wrap, keep.wrap]),
      el("span", { class: "hint", text: "One copy a day is the usual choice; the oldest ones beyond the number you keep are deleted." }),
    ]),
    el("div", { class: "advanced-head" }, [advancedToggle]),
    advancedGrid,
    errorEl,
  ]);

  const form = el("form", { class: "modal setup" }, [
    el("div", { class: "modal-head" }, [el("h2", { id: "setup-title", text: "Set up PromptDB" })]),
    el("div", { class: "modal-scroll setup-body" }, [intro(), body]),
    el("div", { class: "modal-actions" }, [submit]),
  ]);
  form.addEventListener("submit", (event) => submitAnswers(event, { form, submit, errorEl, fields: { username, password, repeated, askPassword, dataDir, backupDir, autoBackup, backupTime, keep, perPage, thumbEdge, host, port } }));

  closeWindow = openModal(form, {
    dismissible: false,
    labelledBy: "setup-title",
    onClose: () => {
      closeWindow = null;
    },
  });
}

function intro() {
  return el("p", {
    class: "setup-intro",
    text: "This instance has no settings yet. The answers below are stored in the library itself, so the next start — or a recreated container — begins exactly where you left off.",
  });
}

function section(title, children) {
  return el("div", { class: "setup-section" }, [el("h3", { text: title })].concat(children));
}

function folderRow(label, value) {
  return el("div", { class: "fixed-folder" }, [
    el("span", { class: "fixed-folder-label", text: label }),
    el("code", { class: "fixed-folder-path", text: value || "" }),
  ]);
}

async function submitAnswers(event, { form, submit, errorEl, fields }) {
  event.preventDefault();
  errorEl.hidden = true;
  const values = {
    username: fields.username.input.value.trim(),
    password: fields.password.input.value,
    password_confirm: fields.repeated.input.value,
    auth_enabled: fields.askPassword.input.checked,
    backup_auto_enabled: fields.autoBackup.input.checked,
    backup_time: fields.backupTime.input.value,
    backup_keep: Number(fields.keep.input.value),
    items_per_page: Number(fields.perPage.input.value),
    thumbnail_max_edge: Number(fields.thumbEdge.input.value),
    host: fields.host.input.value.trim(),
    port: Number(fields.port.input.value),
  };
  // A deployment that fixes the folders hides both inputs; sending the value back would be
  // read as a request to move the library somewhere the process cannot write.
  if (fields.dataDir) values.data_dir = fields.dataDir.input.value.trim();
  if (fields.backupDir) values.backup_dir = fields.backupDir.input.value.trim();

  if (values.password !== values.password_confirm) {
    showError(errorEl, "The two passwords do not match.");
    fields.repeated.input.focus();
    return;
  }

  submit.disabled = true;
  let result;
  try {
    result = await api.saveSetup(values);
  } catch (error) {
    submit.disabled = false;
    showError(errorEl, error.message);
    return;
  }

  // The window has done its job; reloading is the shortest way back to an
  // application that is booting with the settings it just wrote.
  closeWindow = null;
  if (result.moved && result.moved.moved) notify.success(`Library moved to ${result.data_dir}`);
  if (result.listen && result.listen.restart_required) {
    notify.info(`Restart the app to listen on ${result.listen.host}:${result.listen.port}`);
  }
  window.location.reload();
}

function showError(errorEl, message) {
  errorEl.hidden = false;
  errorEl.textContent = message;
}

// ------------------------------------------------------------------- builders
function inputField(type, label, attrs = {}) {
  const input = el("input", { type, ...attrs });
  return { wrap: el("div", { class: "field" }, [el("label", { text: label }), input]), input };
}

function checkboxField(label) {
  const input = el("input", { type: "checkbox" });
  return { wrap: el("label", { class: "check" }, [input, el("span", { text: label })]), input };
}

function fieldWithDataDir(field, hint) {
  field.wrap.append(el("span", { class: "hint", text: hint }));
  return field.wrap;
}

function wide(node) {
  node.classList.add("wide");
  return node;
}

function number(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? String(parsed) : String(fallback);
}

function rangeMin(range, fallback) {
  return String(Array.isArray(range) ? range[0] : fallback);
}

function rangeMax(range, fallback) {
  return String(Array.isArray(range) ? range[1] : fallback);
}
