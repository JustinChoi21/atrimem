// Console behaviour (ADR-007 ②): sidebar collapse, mobile drawer, two-step confirm.
// No inline scripts (CSP). Everything works without JS: collapse posts a form, confirm submits once.
(function () {
  "use strict";
  var NAV_COOKIE = "atrium_nav";
  var ARM_MS = 5000;
  var root = document.body;

  // Collapse: flip the class and the cookie in place instead of the form's round trip.
  var collapse = document.querySelector("[data-nav-collapse]");
  if (collapse) {
    collapse.addEventListener("submit", function (event) {
      event.preventDefault();
      var rail = !root.classList.contains("nav-rail");
      root.classList.toggle("nav-rail", rail);
      var secure = location.protocol === "https:" ? "; Secure" : "";
      document.cookie = NAV_COOKIE + "=" + (rail ? "rail; Max-Age=31536000" : "; Max-Age=0") +
        "; Path=/; SameSite=Lax" + secure;
    });
  }

  // Theme (issue 165): post the same form without following its 303, then switch <html data-theme>
  // in place. The theme asked for is read when the form is sent, and a second click while a post
  // is on its way is ignored, so the page never shows a theme the server did not store. If the post
  // fails the form is submitted the plain way, so the server stays the judge. After a switch,
  // `atrium:theme` (detail.theme) goes out on `document` for screens that draw with token colours.
  var themeForm = document.querySelector("[data-theme-toggle]");
  if (themeForm && window.fetch && window.FormData) {
    var themeBusy = false;
    themeForm.addEventListener("submit", function (event) {
      event.preventDefault();
      if (themeBusy) { return; }
      themeBusy = true;
      var chosen = themeForm.elements.namedItem("theme");
      var button = themeForm.querySelector("button");
      var asked = chosen.value;
      fetch(themeForm.action, {
        method: "POST", body: new FormData(themeForm), credentials: "same-origin", redirect: "manual"
      }).then(function (response) {
        if (!(response.type === "opaqueredirect" || response.ok)) { throw new Error("theme"); }
        document.documentElement.setAttribute("data-theme", asked);
        chosen.value = asked === "dark" ? "light" : "dark";
        if (button) { button.setAttribute("aria-pressed", asked === "dark" ? "true" : "false"); }
        themeBusy = false;
        document.dispatchEvent(new CustomEvent("atrium:theme", { detail: { theme: asked } }));
      }).catch(function () { themeForm.submit(); });
    });
  }

  // Drawer (<768px).
  function setDrawer(open) {
    root.classList.toggle("nav-open", open);
    var toggle = document.querySelector("[data-drawer-toggle]");
    if (toggle) { toggle.setAttribute("aria-expanded", open ? "true" : "false"); }
  }
  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!(target instanceof Element)) { return; }
    if (target.closest("[data-drawer-toggle]")) { setDrawer(!root.classList.contains("nav-open")); }
    else if (target.closest("[data-drawer-close]")) { setDrawer(false); }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { setDrawer(false); }
  });

  // Fields that apply only for some values of another field (`when` — SCR-102): hide them while
  // they do not apply. The server ignores their values then too, so this is only tidiness.
  function syncConditional(form) {
    var fields = form.querySelectorAll("[data-when-field]");
    for (var i = 0; i < fields.length; i++) {
      var box = fields[i];
      var control = form.elements.namedItem(box.getAttribute("data-when-field"));
      if (!control || !("value" in control)) { continue; }
      var values = box.getAttribute("data-when-values").split(" ");
      box.hidden = values.indexOf(control.value) < 0;
    }
  }
  var forms = document.querySelectorAll("form.entity-form");
  for (var f = 0; f < forms.length; f++) {
    (function (form) {
      syncConditional(form);
      form.addEventListener("change", function () { syncConditional(form); });
    })(forms[f]);
  }

  // Two-step confirm: the first click arms the button ("Confirm?"), the second submits; 5s reverts.
  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!(target instanceof Element)) { return; }
    var button = target.closest("button[data-confirm]");
    if (!button) { return; }
    if (button.hasAttribute("data-armed")) { return; }
    event.preventDefault();
    var label = button.textContent;
    button.setAttribute("data-armed", "");
    button.textContent = button.getAttribute("data-confirm");
    setTimeout(function () {
      button.removeAttribute("data-armed");
      button.textContent = label;
    }, ARM_MS);
  });
})();
