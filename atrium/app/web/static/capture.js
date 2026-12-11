// Quick note (SCR-096 · issue 134 · ADR-022): keep the draft on this device, post the note, say what
// happened. No inline script (CSP). Nothing here asks the server anything before the field is
// usable — the only request is Save. Storage may be missing (private mode, blocked site data), so
// every access is wrapped: the screen still saves without it, it just cannot keep a draft.
(function () {
  "use strict";
  var DRAFT = "atrium.capture.draft";
  // The idempotency key of the text last sent (ADR-022 ⑤): the same text sent again — after a
  // lost answer, even after a reload — reuses it, so a retry never makes a second page.
  var PENDING = "atrium.capture.pending";
  var KEY_BYTES = 16;

  var form = document.querySelector("form[data-capture]");
  if (!form) { return; }
  var field = form.elements.namedItem("text");
  var csrf = form.elements.namedItem("csrf_token");
  var button = form.querySelector("button[type=submit]");
  var status = document.getElementById("capture-status");
  var saveLabel = button.textContent;
  var busy = false;

  function load(name) {
    try { return window.localStorage.getItem(name); } catch (e) { return null; }
  }
  function store(name, value) {
    try {
      if (value) { window.localStorage.setItem(name, value); }
      else { window.localStorage.removeItem(name); }
    } catch (e) { /* no storage: nothing is kept, saving still works */ }
  }

  // Restore the draft and put the cursor at its end — not on Today (`data-capture-quiet`), where
  // the note box is one block of several and must not take the focus or scroll the screen.
  var draft = load(DRAFT);
  if (draft && !field.value) { field.value = draft; }
  if (!form.hasAttribute("data-capture-quiet")) {
    field.focus();
    try { field.setSelectionRange(field.value.length, field.value.length); } catch (e) { /* old */ }
  }

  function keepDraft() { store(DRAFT, field.value); }
  field.addEventListener("input", keepDraft);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") { keepDraft(); }
  });

  function newKey() {
    var c = window.crypto;
    if (c && typeof c.randomUUID === "function") { return c.randomUUID(); }
    var bytes = new Uint8Array(KEY_BYTES);
    c.getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) {
      return ("0" + b.toString(16)).slice(-2);
    }).join("");
  }
  function keyFor(text) {
    var pending = null;
    try { pending = JSON.parse(load(PENDING) || "null"); } catch (e) { pending = null; }
    if (pending && pending.text === text && pending.key) { return pending.key; }
    var key = newKey();
    store(PENDING, JSON.stringify({ text: text, key: key }));
    return key;
  }

  // -- what the screen says -------------------------------------------------------------------
  function say(tone, parts) {
    status.textContent = "";
    status.className = "capture-status notice " + (tone === "ok" ? "notice-ok" : "notice-err");
    for (var i = 0; i < parts.length; i++) {
      var part = parts[i];
      if (typeof part === "string") { status.appendChild(document.createTextNode(part)); continue; }
      var link = document.createElement("a");
      link.href = part.href;
      link.textContent = part.text;
      status.appendChild(link);
    }
  }
  function words(name) { return status.getAttribute("data-" + name) || ""; }
  function kindWords(kinds) {
    var found = [];
    for (var i = 0; i < (kinds || []).length; i++) {
      var node = document.querySelector('#capture-kinds [data-kind="' + String(kinds[i]) + '"]');
      found.push(node ? node.textContent : String(kinds[i]));
    }
    return found.join(", ");
  }
  function pagePath(body) {
    try { return new URL(body.url, window.location.href).pathname; }
    catch (e) { return "/pages/" + body.id; }
  }

  function saved(body, text) {
    store(PENDING, null);
    if (field.value === text) { field.value = ""; }
    keepDraft();  // empty → removed; text typed while saving stays as the next draft
    say("ok", [words("saved") + " ", { href: pagePath(body), text: String(body.id) }]);
    field.focus();
  }

  function refused(code, body) {
    if (code === 422 && body.error === "secret_found") {
      say("err", [words("secret").replace("{kinds}", kindWords(body.kinds))]);
    } else if (code === 400 || code === 422) {
      say("err", [words("invalid")]);
    } else if (code === 429) {
      say("err", [words("limit")]);
    } else if (code === 401 || code === 403) {
      say("err", [words("signed-out") + " ", { href: words("sign-in-href"), text: words("sign-in") }]);
    } else {
      say("err", [words("failed").replace("{status}", String(code))]);
    }
  }

  function settle() {
    busy = false;
    button.disabled = false;
    button.textContent = saveLabel;
  }

  function send() {
    var text = field.value;
    if (busy) { return; }
    if (!text.trim()) { field.focus(); return; }
    busy = true;
    button.disabled = true;
    button.textContent = button.getAttribute("data-saving") || saveLabel;
    keepDraft();
    window.fetch(form.getAttribute("action"), {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf ? csrf.value : "",
        "Idempotency-Key": keyFor(text)
      },
      body: JSON.stringify({ text: text, source: "web" })
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        if ((response.status === 200 || response.status === 201) && body.id) { saved(body, text); }
        else { refused(response.status, body || {}); }
      });
    }, function () {
      say("err", [words("offline")]);
    }).then(settle, settle);
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    send();
  });
  // ⌘/Ctrl + Enter saves; Enter alone is a new line.
  field.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      send();
    }
  });
})();
