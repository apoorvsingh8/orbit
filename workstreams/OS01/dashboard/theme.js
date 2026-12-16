(() => {
  const storageKey = "orbit-theme";
  const root = document.documentElement;
  let theme = "dark";
  try {
    if (window.localStorage.getItem(storageKey) === "light") theme = "light";
  } catch {
    // Theme selection still works when the browser blocks local storage.
  }
  const meta = document.querySelector('meta[name="theme-color"]');
  function applyTheme() {
    root.dataset.theme = theme;
    meta?.setAttribute("content", theme === "light" ? "#F4F4F6" : "#080A0D");
  }
  applyTheme();

  function connectThemeToggle() {
    const toggle = document.getElementById("theme-toggle");
    if (!toggle) return;
    const label = toggle.querySelector(".theme-label");
    const apply = () => {
      const next = theme === "dark" ? "light" : "dark";
      applyTheme();
      toggle.setAttribute("aria-label", `Switch to ${next} mode`);
      if (label) label.textContent = next === "light" ? "Light" : "Dark";
    };
    apply();
    toggle.addEventListener("click", () => {
      theme = theme === "dark" ? "light" : "dark";
      try { window.localStorage.setItem(storageKey, theme); } catch {}
      apply();
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", connectThemeToggle, {once: true});
  else connectThemeToggle();
})();
