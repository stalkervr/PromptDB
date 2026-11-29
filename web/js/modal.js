import { el } from "./dom.js";

const stack = [];

export function openModal(node, { dismissible = true, onClose = null, labelledBy = null } = {}) {
  const overlay = el("div", { class: "modal-root is-open" });
  if (stack.length) overlay.classList.add("is-nested");
  if (labelledBy) {
    node.setAttribute("role", "dialog");
    node.setAttribute("aria-modal", "true");
    node.setAttribute("aria-labelledby", labelledBy);
  }
  overlay.append(node);
  document.body.append(overlay);

  const entry = { overlay, node, onClose, dismissible, restoreFocus: document.activeElement };
  stack.push(entry);
  document.body.classList.add("modal-open");

  overlay.addEventListener("mousedown", (event) => {
    if (entry.dismissible && event.target === overlay) closeModal(entry);
  });
  overlay.addEventListener("keydown", (event) => {
    if (event.key === "Tab") trapFocus(event, node);
  });

  const first = node.querySelector("[data-autofocus], input, textarea, select, button");
  if (first) first.focus();
  return () => closeModal(entry);
}

export function closeModal(entry) {
  const index = stack.indexOf(entry);
  if (index === -1) return;
  stack.splice(index, 1);
  entry.overlay.remove();
  if (!stack.length) document.body.classList.remove("modal-open");
  if (entry.onClose) entry.onClose();
  if (entry.restoreFocus && entry.restoreFocus.isConnected) entry.restoreFocus.focus();
}

export function closeTopModal() {
  if (stack.length) closeModal(stack[stack.length - 1]);
  return stack.length;
}

export function closeAllModals() {
  while (stack.length) closeModal(stack[stack.length - 1]);
}

export function isModalOpen() {
  return stack.length > 0;
}

export function topModal() {
  return stack.length ? stack[stack.length - 1] : null;
}

function trapFocus(event, node) {
  const focusable = node.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  );
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
