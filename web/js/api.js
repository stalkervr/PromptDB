const CREDENTIALS_KEY = "promptdb.credentials";
export const CSRF_HEADER = "X-Requested-With";

export class ApiError extends Error {
  constructor(message, { status = 0, code = "network_error" } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

function loadCredentials() {
  try {
    const raw = sessionStorage.getItem(CREDENTIALS_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (error) {
    return null;
  }
}

let credentials = loadCredentials();
const unauthorized = new Set();
const unconfigured = new Set();

export function onUnauthorized(listener) {
  unauthorized.add(listener);
}

// A 409 setup_required means the instance lost its settings — a restore of an older
// copy, or a volume that was never answered. The window is the only way back.
export function onSetupRequired(listener) {
  unconfigured.add(listener);
}

export function setCredentials(username, password) {
  credentials = { username, password };
  try {
    sessionStorage.setItem(CREDENTIALS_KEY, JSON.stringify(credentials));
  } catch (error) {
    /* private mode: keep them in memory for this tab */
  }
}

export function clearCredentials() {
  credentials = null;
  try {
    sessionStorage.removeItem(CREDENTIALS_KEY);
  } catch (error) {
    /* ignore */
  }
}

export function hasStoredCredentials() {
  return Boolean(credentials && credentials.username);
}

function authHeaders() {
  if (!credentials || !credentials.username) return {};
  const raw = `${credentials.username}:${credentials.password ?? ""}`;
  return { Authorization: `Basic ${btoa(unescape(encodeURIComponent(raw)))}` };
}

async function request(method, path, { body, form, raw = false, signal } = {}) {
  const headers = { ...authHeaders() };
  if (method !== "GET" && method !== "HEAD") headers[CSRF_HEADER] = "fetch";
  let payload;
  if (form) {
    payload = form;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body ?? {});
  }

  let response;
  try {
    response = await fetch(path, { method, headers, body: payload, credentials: "same-origin", signal });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError("Cannot reach the server. Check that PromptDB is running.", { code: "network_error" });
  }

  if (response.status === 204) return null;
  if (response.status === 304) return null;

  const contentType = response.headers.get("content-type") || "";
  if (raw) {
    if (!response.ok) throw new ApiError(`Request failed with status ${response.status}`, { status: response.status });
    return response;
  }

  let data = null;
  if (contentType.includes("application/json")) data = await response.json().catch(() => null);

  if (!response.ok) {
    const detail = data && data.error ? data.error : {};
    const message = detail.message || `Request failed with status ${response.status}`;
    if (response.status === 401) {
      for (const listener of unauthorized) listener();
    }
    if (response.status === 409 && detail.code === "setup_required") {
      for (const listener of unconfigured) listener();
    }
    throw new ApiError(message, { status: response.status, code: detail.code || "error" });
  }
  return data;
}

export const api = {
  health: () => request("GET", "/api/health"),
  session: () => request("GET", "/api/session"),
  login: (username, password) => request("POST", "/api/login", { body: { username, password } }),
  logout: () => request("POST", "/api/logout", { body: {} }),
  stats: () => request("GET", "/api/stats"),
  settings: () => request("GET", "/api/settings"),
  saveSettings: (values) => request("PUT", "/api/settings", { body: values }),

  // The first-run window: what the instance suggests, and the answers themselves.
  setupStatus: () => request("GET", "/api/setup"),
  saveSetup: (values) => request("POST", "/api/setup", { body: values }),

  // A copy is one .tar.gz of the whole library, so the browser only ever names it.
  backups: () => request("GET", "/api/backups"),
  saveBackupSettings: (values) => request("PUT", "/api/backups/settings", { body: values }),
  createBackup: (values = {}) => request("POST", "/api/backups", { body: values }),
  restoreBackup: (name) => request("POST", "/api/backups/restore", { body: { name } }),
  deleteBackup: (name) => request("DELETE", `/api/backups/${encodeURIComponent(name)}`),
  backupDownloadUrl: (name) => `/api/backups/${encodeURIComponent(name)}/download`,

  // A purge names only the listings it covers; the server picks the materials.
  clearLibrary: (values) => request("POST", "/api/library/clear", { body: values }),

  items: (params) => request("GET", `/api/items?${params}`),
  item: (id) => request("GET", `/api/items/${id}`),
  createItem: (body) => request("POST", "/api/items", { body }),
  updateItem: (id, body) => request("PATCH", `/api/items/${id}`, { body }),
  deleteItem: (id) => request("DELETE", `/api/items/${id}`),
  setFavorite: (id, isFavorite) => request("POST", `/api/items/${id}/favorite`, { body: { is_favorite: isFavorite } }),
  addToGroup: (id, groupId) => request("POST", `/api/items/${id}/groups`, { body: { group_ids: [groupId] } }),
  removeFromGroup: (id, groupId) => request("DELETE", `/api/items/${id}/groups/${groupId}`),
  addTag: (id, name) => request("POST", `/api/items/${id}/tags`, { body: { tag_ids: [name] } }),
  removeTag: (id, tagId) => request("DELETE", `/api/items/${id}/tags/${tagId}`),
  // The stored ComfyUI workflow arrives as the document itself, so it is read as
  // text: reparsing and re-serializing it would not be the user's graph anymore.
  workflowText: (id) => request("GET", `/api/items/${id}/workflow`, { raw: true }).then((response) => response.text()),
  groupItems: (groupId, params) => request("GET", `/api/groups/${groupId}/items?${params}`),
  tagItems: (tagId, params) => request("GET", `/api/tags/${tagId}/items?${params}`),

  upload: (file) => {
    const form = new FormData();
    form.append("file", file, file.name);
    return request("POST", "/api/uploads", { form });
  },
  cancelUpload: (uploadId) => request("DELETE", `/api/uploads/${uploadId}`),

  groups: (params = "") => request("GET", `/api/groups?${params}`),
  group: (id) => request("GET", `/api/groups/${id}`),
  createGroup: (body) => request("POST", "/api/groups", { body }),
  updateGroup: (id, body) => request("PATCH", `/api/groups/${id}`, { body }),
  deleteGroup: (id) => request("DELETE", `/api/groups/${id}`),

  tags: (params = "") => request("GET", `/api/tags?${params}`),
  tag: (id) => request("GET", `/api/tags/${id}`),
  popularTags: (limit = 60) => request("GET", `/api/tags/popular?limit=${limit}`),
  createTag: (name) => request("POST", "/api/tags", { body: { name } }),
  updateTag: (id, body) => request("PATCH", `/api/tags/${id}`, { body }),
  deleteTag: (id) => request("DELETE", `/api/tags/${id}`),
};
