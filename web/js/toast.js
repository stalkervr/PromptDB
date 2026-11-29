import { el, icon } from "./dom.js";

const root = document.getElementById("toast-root");
const TIMINGS = { info: 2600, success: 2200, error: 5200 };

export function toast(message, kind = "info") {
  const iconName = kind === "error" ? "close" : kind === "success" ? "copy" : "settings";
  const node = el("div", { class: `toast is-${kind}` }, [icon(iconName, "small"), el("span", { text: message })]);
  root.append(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transition = "opacity 200ms ease";
    setTimeout(() => node.remove(), 220);
  }, TIMINGS[kind] || TIMINGS.info);
  return node;
}

export const notify = {
  info: (message) => toast(message, "info"),
  success: (message) => toast(message, "success"),
  error: (message) => toast(message, "error"),
};
