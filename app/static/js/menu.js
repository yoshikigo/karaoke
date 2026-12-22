// Pull-down menu: a popover next to its button on wide layouts, an action sheet from the bottom on narrow ones.
// items: [{ label, onClick?, href?, download?, destructive?, disabled? } | "-"]

let open = null;

function close() {
  if (!open) return;
  const { box, button } = open;
  open = null;
  box.remove();
  button.setAttribute("aria-expanded", "false");
  button.focus({ preventScroll: true });
}

export function openMenu(button, items, { title } = {}) {
  if (open) { const same = open.button === button; close(); if (same) return; }
  const narrow = matchMedia("(max-width: 699px)").matches;
  const box = document.createElement("div");
  box.className = `menu${narrow ? " sheet" : ""}`;
  const list = document.createElement("div");
  list.className = "menu-list";
  list.setAttribute("role", "menu");
  if (title) { const h = document.createElement("div"); h.className = "menu-title"; h.textContent = title; list.append(h); }
  for (const it of items) {
    if (it === "-") { const s = document.createElement("div"); s.className = "menu-sep"; s.setAttribute("role", "separator"); list.append(s); continue; }
    const a = document.createElement(it.href ? "a" : "button");
    a.className = `menu-item${it.destructive ? " destructive" : ""}`;
    a.setAttribute("role", "menuitem");
    a.textContent = it.label;
    if (it.href) { a.href = it.href; if (it.download) a.setAttribute("download", ""); }
    else a.type = "button";
    if (it.disabled) a.setAttribute("aria-disabled", "true");
    a.addEventListener("click", (e) => {
      if (it.disabled) { e.preventDefault(); return; }
      close();
      it.onClick && it.onClick(e);
    });
    list.append(a);
  }
  box.append(list);
  if (narrow) {
    const cancel = document.createElement("button");
    cancel.type = "button"; cancel.className = "menu-cancel"; cancel.textContent = "取消";
    cancel.addEventListener("click", close);
    box.append(cancel);
    box.addEventListener("click", (e) => { if (e.target === box) close(); });
  }
  document.body.append(box);
  if (!narrow) {
    const r = button.getBoundingClientRect(), w = list.offsetWidth, h = list.offsetHeight;
    const left = Math.max(8, Math.min(innerWidth - w - 8, r.right - w));
    const top = r.bottom + 6 + h > innerHeight - 8 ? Math.max(8, r.top - h - 6) : r.bottom + 6;
    Object.assign(list.style, { left: `${left}px`, top: `${top}px` });
  }
  button.setAttribute("aria-expanded", "true");
  open = { box, button };
  const first = list.querySelector(".menu-item:not([aria-disabled])");
  first && first.focus({ preventScroll: true });
}

document.addEventListener("keydown", (e) => {
  if (!open) return;
  const items = [...open.box.querySelectorAll(".menu-item:not([aria-disabled])")];
  const i = items.indexOf(document.activeElement);
  if (e.key === "Escape") { e.preventDefault(); close(); }
  else if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length]?.focus(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus(); }
  else if (e.key === "Tab") close();
});
document.addEventListener("pointerdown", (e) => {
  if (open && !open.box.contains(e.target) && !open.button.contains(e.target)) close();
}, true);
addEventListener("resize", close);

/**
 * Overflow: on narrow layouts, elements marked `.overflow` inside `container` hide and a "⋯" button
 * offers them as a menu (each item clicks the original element, so existing handlers keep working).
 */
export function initOverflow(button, container, title) {
  button.setAttribute("aria-haspopup", "menu");
  button.setAttribute("aria-expanded", "false");
  button.addEventListener("click", () => {
    const items = [...container.querySelectorAll(".overflow")]
      .filter((x) => !x.classList.contains("hidden"))
      .map((x) => ({
        label: x.dataset.label || x.textContent.trim(),
        disabled: x.disabled,
        destructive: x.classList.contains("danger"),
        onClick: () => (x.tagName === "LABEL" ? x.querySelector("input")?.click() : x.click()),
      }));
    openMenu(button, items, { title });
  });
}

for (const b of document.querySelectorAll("[data-overflow]")) {
  const c = document.querySelector(b.dataset.overflow);
  if (c) initOverflow(b, c, b.dataset.title);
}
