export const EVENTS = {
  openItem: "promptdb:open-item",
  itemUpdated: "promptdb:item-updated",
  itemRemoved: "promptdb:item-removed",
  requestAdd: "promptdb:request-add",
  requestReload: "promptdb:request-reload",
  dataChanged: "promptdb:data-changed",
};

export function emit(name, detail = {}) {
  document.dispatchEvent(new CustomEvent(name, { detail }));
}

export function on(name, handler) {
  document.addEventListener(name, (event) => handler(event.detail || {}));
}
