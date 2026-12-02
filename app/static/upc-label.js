// Supply item page: a barcode row's label input saves itself when you click off it (change event).
// Posts to the same /label route the Save button uses; the Save button stays as the no-JS fallback.
// Served from /static/upc-label.js (CSP allows 'self' only).
(function () {
  function mark(input, text, bad) {
    var s = input.parentNode.querySelector(".autosave-status");
    if (!s) {
      s = document.createElement("span");
      s.className = "autosave-status muted small";
      s.setAttribute("role", "status");
      input.parentNode.appendChild(s);
    }
    s.textContent = text;
    s.style.color = bad ? "#b00020" : "";
    if (!bad) setTimeout(function () { if (s.textContent === text) s.textContent = ""; }, 2500);
  }
  document.addEventListener("change", function (e) {
    var input = e.target;
    if (!(input instanceof HTMLInputElement) || !input.hasAttribute("data-autosave")) return;
    var form = input.form;
    var btn = form && form.querySelector('button[type="submit"]');
    if (btn) btn.hidden = true;
    mark(input, "Saving...", false);
    fetch(form.action, {
      method: "POST",
      headers: { "X-Requested-With": "autosave", "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ label: input.value }),
      credentials: "same-origin"
    }).then(function (r) {
      if (r.status === 204) mark(input, "Saved", false); else throw new Error(r.status);
    }).catch(function () {
      mark(input, "Not saved", true);
      if (btn) btn.hidden = false;
    });
  });
})();
