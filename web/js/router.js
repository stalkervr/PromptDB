const ROUTES = [
  { name: "home", pattern: /^\/?$/ },
  { name: "favorites", pattern: /^\/favorites\/?$/ },
  { name: "groups", pattern: /^\/groups\/?$/ },
  { name: "group", pattern: /^\/groups\/(\d+)\/?$/ },
  { name: "ungrouped", pattern: /^\/groups\/none\/?$/ },
  { name: "tags", pattern: /^\/tags\/?$/ },
  { name: "tag", pattern: /^\/tags\/(\d+)\/?$/ },
  { name: "settings", pattern: /^\/settings\/?$/ },
  { name: "item", pattern: /^\/items\/(\d+)\/?$/ },
];

const listeners = new Set();
let current = parse(window.location.hash);

export function parse(hash) {
  const path = String(hash || "").replace(/^#/, "");
  for (const route of ROUTES) {
    const match = route.pattern.exec(path);
    if (match) return { name: route.name, id: match[1] ? Number(match[1]) : null, path };
  }
  return { name: "home", id: null, path: "" };
}

export function currentRoute() {
  return current;
}

export function onRoute(listener) {
  listeners.add(listener);
}

export function navigate(path, { replace = false } = {}) {
  const target = `#${path.startsWith("/") ? path : `/${path}`}`;
  if (target === window.location.hash) return;
  if (replace) window.location.replace(target);
  else window.location.hash = target;
}

window.addEventListener("hashchange", () => {
  current = parse(window.location.hash);
  for (const listener of listeners) listener(current);
});
