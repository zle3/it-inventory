// Autosave for the ticket grid: each row's cells belong to that row's form (form="t-N"). On change the whole
// row is posted with X-Autosave: 1 (204 = saved). Without this script the per-row Save buttons do the same.
//
// Per-cell request machine (pure, no DOM): idle | pending(token) | done(token) | failed(token, message).
// Stale responses and timers carry an old token and are dropped.
function step(s, e) {
  if (e.type === "START") return { kind: "pending", token: e.token };
  if (e.token !== s.token) return s;
  if (e.type === "OK" && s.kind === "pending") return { kind: "done", token: e.token };
  if (e.type === "FAIL" && s.kind === "pending") return { kind: "failed", token: e.token, message: e.message };
  if (e.type === "RESET" && s.kind === "done") return { kind: "idle" };
  return s;
}

document.documentElement.classList.add("js");
const status = document.getElementById("save-status");

for (const cell of document.querySelectorAll("textarea.cell")) {
  let state = { kind: "idle" }, token = 0;
  const label = cell.getAttribute("aria-label");
  const dispatch = e => {
    state = step(state, e);
    cell.dataset.save = state.kind === "done" ? "saved" : state.kind === "failed" ? "failed" : "";
    if (state.kind === "failed") cell.setAttribute("aria-invalid", "true"); else cell.removeAttribute("aria-invalid");
    if (state.kind === "done") status.textContent = `Saved: ${label}.`;
    if (state.kind === "failed") status.textContent = `Not saved: ${label}. ${state.message}`;
  };
  cell.addEventListener("change", async () => {
    const t = ++token;
    dispatch({ type: "START", token: t });
    try {
      const res = await fetch(cell.form.action, { method: "POST", body: new FormData(cell.form), headers: { "X-Autosave": "1" },
                                                  redirect: "manual" });
      if (res.type === "opaqueredirect") dispatch({ type: "FAIL", token: t, message: "Log in again." });
      else if (res.ok) dispatch({ type: "OK", token: t });
      else dispatch({ type: "FAIL", token: t, message: res.status === 404 ? "The ticket was removed by an import; reload the page." :
                                                         res.status === 423 ? "Locked: log in again." : `HTTP ${res.status}` });
    } catch (err) {
      dispatch({ type: "FAIL", token: t, message: String(err) });
    }
    setTimeout(() => dispatch({ type: "RESET", token: t }), 1500);
  });
}
