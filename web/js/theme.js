const STORAGE_KEY = "promptdb.theme";
const MODES = ["system", "light", "dark"];
const media = window.matchMedia("(prefers-color-scheme: dark)");

let mode = MODES.includes(localStorage.getItem(STORAGE_KEY)) ? localStorage.getItem(STORAGE_KEY) : "system";

export function currentMode() {
  return mode;
}

export function resolvedTheme() {
  return mode === "system" ? (media.matches ? "dark" : "light") : mode;
}

export function applyTheme() {
  document.documentElement.dataset.theme = resolvedTheme();
  document.documentElement.dataset.themeMode = mode;
}

export function setMode(next) {
  if (!MODES.includes(next)) return mode;
  mode = next;
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch (error) {
    /* storage unavailable: theme stays for this page only */
  }
  applyTheme();
  return mode;
}

export function themeModes() {
  return MODES;
}

export function nextMode() {
  mode = MODES[(MODES.indexOf(mode) + 1) % MODES.length];
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch (error) {
    /* storage unavailable: theme stays for this page only */
  }
  applyTheme();
  return mode;
}

media.addEventListener("change", () => {
  if (mode === "system") applyTheme();
});

applyTheme();
