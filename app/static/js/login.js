const f = document.getElementById("f");
const msg = document.getElementById("msg");
f.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  msg.textContent = "";
  const r = await fetch("/api/login", {
    method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin",
    body: JSON.stringify({ password: document.getElementById("pw").value }),
  });
  if (r.status === 204) {
    const next = new URLSearchParams(location.search).get("next") || "/";
    location.href = next.startsWith("/") && !next.startsWith("//") ? next : "/";
    return;
  }
  let m = "登入失敗";
  try { m = (await r.json()).error.message; } catch (_) { /* ignore */ }
  msg.textContent = m;
  msg.style.color = "var(--bad)";
});
