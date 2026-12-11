// Loaded in the <head> of every page: applies the theme the hub chose (?theme=light|dark),
// or the one saved in this browser, before the page paints. No value means Auto (OS setting).
(function () {
  var KEY = "atrium-docs-theme";
  var allowed = { light: true, dark: true };
  var theme = new URLSearchParams(location.search).get("theme");
  if (!allowed[theme]) {
    try { theme = localStorage.getItem(KEY); } catch (e) { theme = null; }
  }
  if (allowed[theme]) document.documentElement.setAttribute("data-theme", theme);
})();
