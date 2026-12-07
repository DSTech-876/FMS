/* Light/dark theme toggle. Loaded in <head> so the saved theme is applied
   before the page paints. Without a saved choice it follows the OS setting. */
(function () {
  var KEY = "fms-theme";
  var root = document.documentElement;
  var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function saved() {
    try { return localStorage.getItem(KEY); } catch (e) { return null; }
  }

  function resolve() {
    var theme = saved();
    if (theme === "light" || theme === "dark") return theme;
    return media && media.matches ? "dark" : "light";
  }

  function apply(theme) {
    root.setAttribute("data-theme", theme);
    var buttons = document.querySelectorAll("[data-theme-toggle]");
    for (var i = 0; i < buttons.length; i++) {
      var label = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
      buttons[i].setAttribute("aria-label", label);
      buttons[i].setAttribute("title", label);
      buttons[i].setAttribute("aria-pressed", theme === "dark" ? "true" : "false");
    }
  }

  apply(resolve());

  if (media && media.addEventListener) {
    media.addEventListener("change", function () { if (!saved()) apply(resolve()); });
  }

  document.addEventListener("DOMContentLoaded", function () {
    apply(resolve());
    document.addEventListener("click", function (event) {
      var button = event.target.closest && event.target.closest("[data-theme-toggle]");
      if (!button) return;
      var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      try { localStorage.setItem(KEY, next); } catch (e) { /* private mode */ }
      apply(next);
    });
  });
})();
