// Purchasing list: "Copy for email" writes the ticked rows (all rows when none are ticked) as an HTML table
// plus tab-separated text. Served from /static/purchasing.js (CSP: 'self' only). No libraries.
(function () {
  var HEADER = ["Item", "Quantity", "Purpose", "Link"];
  var CELL = ' style="border:1px solid #888;padding:4px 8px;text-align:left"';
  function esc(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
  }
  function flat(s) { return String(s == null ? "" : s).replace(/\s+/g, " ").trim(); }
  // rows: [{name, quantity, purpose, link}]
  function payload(rows) {
    var text = [HEADER.join("\t")].concat(rows.map(function (r) {
      return [r.name, r.quantity, r.purpose, r.link].map(flat).join("\t");
    })).join("\n");
    var head = HEADER.map(function (h) { return "<th" + CELL + ">" + h + "</th>"; }).join("");
    var body = rows.map(function (r) {
      var link = r.link || "";
      var cells = [esc(r.name), esc(r.quantity), esc(r.purpose || ""),
        link ? '<a href="' + esc(link) + '">' + esc(link) + "</a>" : ""];
      return "<tr>" + cells.map(function (c) { return "<td" + CELL + ">" + c + "</td>"; }).join("") + "</tr>";
    }).join("");
    var html = '<table style="border-collapse:collapse;border:1px solid #888"><thead><tr>' + head +
      "</tr></thead><tbody>" + body + "</tbody></table>";
    return { text: text, html: html };
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { payload: payload }; }
  if (typeof document === "undefined") return;

  function rowData(tr) {
    return { name: tr.getAttribute("data-name"), quantity: tr.getAttribute("data-qty"),
             purpose: tr.getAttribute("data-purpose"), link: tr.getAttribute("data-link") };
  }
  function chosenRows() {
    var all = Array.prototype.slice.call(document.querySelectorAll("tr[data-name]"));
    var ticked = all.filter(function (tr) { var b = tr.querySelector('input[name="ids"]'); return b && b.checked; });
    return ticked.length ? ticked : all;
  }
  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest("button[data-purchasing-copy]");
    if (!btn) return;
    var rows = chosenRows().map(rowData);
    if (!rows.length) return;
    var p = payload(rows), live = btn.querySelector(".cb-live") || btn, old = live.textContent;
    function done(ok) { live.textContent = ok ? "Copied" : "Copy failed"; setTimeout(function () { live.textContent = old; }, 1500); }
    function plain() {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(p.text).then(function () { done(true); }, function () { done(false); });
      } else { done(false); }
    }
    if (navigator.clipboard && navigator.clipboard.write && typeof ClipboardItem !== "undefined") {
      var item = new ClipboardItem({ "text/html": new Blob([p.html], { type: "text/html" }),
                                     "text/plain": new Blob([p.text], { type: "text/plain" }) });
      navigator.clipboard.write([item]).then(function () { done(true); }, plain);
    } else { plain(); }
  });
})();
