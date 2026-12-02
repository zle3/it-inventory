// Device page: buttons with data-copy copy that text to the clipboard. Label swaps in .cb-live; ghost spans (see devices/detail.html) keep the button width fixed. Served from /static/copy.js (CSP: 'self' only).
(function () {
  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest("button[data-copy]");
    if (!btn) return;
    var text = btn.getAttribute("data-copy"), live = btn.querySelector(".cb-live") || btn, old = live.textContent;
    function done(ok) { live.textContent = ok ? "Copied" : "Copy failed"; setTimeout(function () { live.textContent = old; }, 1500); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
    } else { done(false); }
  });
})();
