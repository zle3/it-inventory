// Device list: shift-click a checkbox to tick or untick every box between it and the last one clicked.
// Ctrl-click needs nothing: each click toggles one box. Served from /static/select.js (CSP allows 'self' only).
// Also shows how many devices are ticked next to the bulk "Apply" button (#selcount).
(function () {
  var last = null;
  var out = document.getElementById("selcount");
  function boxes() { return Array.prototype.slice.call(document.querySelectorAll('input[name="ids"]')); }
  function count() {
    if (!out) return;
    var n = boxes().filter(function (x) { return x.checked; }).length;
    out.textContent = n ? n + " selected" : "";
  }
  document.addEventListener("click", function (e) {
    var box = e.target;
    if (!(box instanceof HTMLInputElement) || box.name !== "ids") return;
    var all = boxes();
    if (e.shiftKey && last && last !== box && all.indexOf(last) >= 0) {
      var a = all.indexOf(last), b = all.indexOf(box);
      all.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(function (x) { x.checked = box.checked; });
      document.getSelection().removeAllRanges();  // shift-click also selects page text
    }
    last = box;
    count();
  });
  document.addEventListener("change", function (e) {  // keyboard (Space) toggles
    if (e.target instanceof HTMLInputElement && e.target.name === "ids") count();
  });
  window.addEventListener("pageshow", count);  // back/forward restores ticked boxes
  count();
})();
