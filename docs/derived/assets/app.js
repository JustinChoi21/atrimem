// Hub behavior: draws the sidebar from nav.js, picks the page from URL #slug, shows it in the
// iframe, switches the theme (Auto / Light / Dark) and opens the sidebar as a menu on narrow screens.
(function () {
  "use strict";

  var THEME_KEY = "atrium-docs-theme";
  var THEMES = ["auto", "light", "dark"];
  var docs = window.ATRIUM_DOCS || { GROUPS: [], PAGES: [] };
  var hub = document.querySelector(".hub");
  var nav = document.getElementById("hub-nav");
  var frame = document.getElementById("viewer");
  var titleEl = document.getElementById("page-title");
  var descEl = document.getElementById("page-desc");
  var metaEl = document.getElementById("page-meta");
  var openEl = document.getElementById("page-open");

  function readTheme() {
    try {
      var saved = localStorage.getItem(THEME_KEY);
      return THEMES.indexOf(saved) >= 0 ? saved : "auto";
    } catch (e) {
      return "auto";
    }
  }

  function saveTheme(theme) {
    try {
      if (theme === "auto") localStorage.removeItem(THEME_KEY);
      else localStorage.setItem(THEME_KEY, theme);
    } catch (e) {
      /* storage blocked: the choice lasts until reload */
    }
  }

  var theme = readTheme();

  function applyTheme() {
    if (theme === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", theme);
    document.querySelectorAll("[data-theme-choice]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", String(btn.dataset.themeChoice === theme));
    });
  }

  function pageUrl(page) {
    return theme === "auto" ? page.file : page.file + "?theme=" + theme;
  }

  function findPage(slug) {
    for (var i = 0; i < docs.PAGES.length; i++) {
      if (docs.PAGES[i].slug === slug) return docs.PAGES[i];
    }
    return null;
  }

  function currentPage() {
    var slug = decodeURIComponent(location.hash.replace(/^#/, ""));
    return findPage(slug) || docs.PAGES[0] || null;
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function renderNav(active) {
    nav.textContent = "";
    docs.GROUPS.forEach(function (group) {
      var pages = docs.PAGES.filter(function (p) { return p.group === group.id; });
      if (!pages.length) return; // empty groups stay hidden
      var box = el("div", "hub-group");
      box.appendChild(el("div", "hub-group-title", group.title));
      pages.forEach(function (page) {
        var link = el("a", "hub-link", page.title);
        link.href = "#" + encodeURIComponent(page.slug);
        link.title = page.desc || "";
        if (active && page.slug === active.slug) link.setAttribute("aria-current", "page");
        box.appendChild(link);
      });
      nav.appendChild(box);
    });
  }

  // A source that is a canonical document becomes a link, relative to this hub: from file:// it
  // opens the file, from the console (/docs/derived/) it opens the console's rendered page.
  var DOC_SOURCE = /^docs\/((?:official|decisions)\/[^\s\/]+\.md)(.*)$/;

  function sourceNode(source) {
    var match = DOC_SOURCE.exec(source);
    if (!match) return document.createTextNode(source);
    var box = document.createElement("span");
    var link = el("a", "hub-source", "docs/" + match[1]);
    link.href = "../" + match[1];
    box.appendChild(link);
    if (match[2]) box.appendChild(document.createTextNode(match[2]));
    return box;
  }

  function renderMeta(page) {
    var sources = page.sources || [];
    metaEl.textContent = page.updatedAt ? "Updated " + page.updatedAt : "";
    if (sources.length) {
      metaEl.appendChild(document.createTextNode((page.updatedAt ? "  ·  " : "") + "Sources: "));
      sources.forEach(function (source, i) {
        if (i) metaEl.appendChild(document.createTextNode(" · "));
        metaEl.appendChild(sourceNode(source));
      });
    }
    metaEl.title = sources.join("\n");
  }

  function renderPage(page) {
    if (!page) {
      titleEl.textContent = "No pages yet";
      descEl.textContent = "Add an entry to PAGES in assets/nav.js.";
      metaEl.textContent = "";
      frame.removeAttribute("src");
      openEl.hidden = true;
      return;
    }
    titleEl.textContent = page.title;
    descEl.textContent = page.desc || "";
    renderMeta(page);
    document.title = page.title + " — Atrium docs";
    var url = pageUrl(page);
    if (frame.getAttribute("src") !== url) frame.setAttribute("src", url);
    openEl.href = url;
    openEl.hidden = false;
  }

  function render() {
    var page = currentPage();
    renderNav(page);
    renderPage(page);
  }

  function setMenu(open) {
    hub.dataset.menu = open ? "open" : "closed";
    document.getElementById("menu-btn").setAttribute("aria-expanded", String(open));
  }

  document.querySelectorAll("[data-theme-choice]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      theme = btn.dataset.themeChoice;
      saveTheme(theme);
      applyTheme();
      renderPage(currentPage());
    });
  });
  document.getElementById("menu-btn").addEventListener("click", function () {
    setMenu(hub.dataset.menu !== "open");
  });
  document.getElementById("hub-scrim").addEventListener("click", function () { setMenu(false); });
  nav.addEventListener("click", function (ev) {
    if (ev.target.closest("a")) setMenu(false);
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") setMenu(false);
  });
  window.addEventListener("hashchange", render);

  applyTheme();
  render();
})();
