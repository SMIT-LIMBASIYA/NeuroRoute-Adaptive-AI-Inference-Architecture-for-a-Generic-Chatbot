// Theme switch: Obsidian (dark) and Aurora (light). The choice is kept in localStorage; the
// inline script in index.html applies it before the first paint. Every color, including the
// charts', comes from CSS variables, so open pages recolor without being redrawn.
const NAMES = { obsidian: "Obsidian (dark)", aurora: "Aurora (light)" };

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function currentTheme() {
  return document.documentElement.dataset.theme === "aurora" ? "aurora" : "obsidian";
}

function describe(button, theme) {
  const next = theme === "obsidian" ? "aurora" : "obsidian";
  const text = `Switch to the ${NAMES[next]} theme`;
  button.setAttribute("aria-label", text);
  button.title = text;
}

export function initTheme(onChange) {
  const button = document.getElementById("theme-toggle");
  const root = document.documentElement;
  describe(button, currentTheme());

  button.addEventListener("click", () => {
    const next = currentTheme() === "obsidian" ? "aurora" : "obsidian";
    try { localStorage.setItem("nr-theme", next); } catch (_) { /* private mode */ }
    const apply = () => { root.dataset.theme = next; describe(button, next); };

    if (document.startViewTransition && !reducedMotion()) {
      // The new theme grows out of the button as a circle.
      const r = button.getBoundingClientRect();
      const x = r.left + r.width / 2;
      const y = r.top + r.height / 2;
      const radius = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
      const transition = document.startViewTransition(apply);
      transition.ready.then(() => {
        root.animate(
          { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
          { duration: 560, easing: "cubic-bezier(0.2, 0.7, 0.2, 1)", pseudoElement: "::view-transition-new(root)" });
      }).catch(() => {});
      transition.finished.finally(() => onChange?.(next));
      return;
    }
    if (!reducedMotion()) {
      root.classList.add("theme-fade");
      setTimeout(() => root.classList.remove("theme-fade"), 450);
    }
    apply();
    onChange?.(next);
  });
}
