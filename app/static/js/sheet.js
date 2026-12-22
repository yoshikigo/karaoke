// Bottom sheet that follows the finger: 1:1 drag with the grab offset kept, rubber-band past the top,
// flick-to-dismiss via momentum projection, velocity handed to the spring, interruptible at any moment.
import { spring, project, rubberband, Velocity } from "./spring.js";

export class Sheet {
  /** panel: the sheet element; scrim: optional dimming layer (opacity follows the sheet). */
  constructor(panel, { scrim = null, onClosed = null, dragFrom = null } = {}) {
    this.panel = panel; this.scrim = scrim; this.onClosed = onClosed;
    this.y = 0; this.h = 0; this.anim = null; this.isOpen = false;
    this.dragFrom = dragFrom || ((t) => !!t.closest(".grabber, .shead, .menu-title") || panel.scrollTop <= 0);
    panel.addEventListener("pointerdown", (e) => this.down(e));
    scrim && scrim.addEventListener("click", () => this.close());
  }

  set(y) {
    this.y = y;
    this.panel.style.transform = `translate3d(0, ${y}px, 0)`;
    if (this.scrim) this.scrim.style.opacity = String(Math.max(0, Math.min(1, 1 - y / (this.h || 1))));
  }

  open() {
    this.panel.classList.remove("hidden"); this.scrim && this.scrim.classList.remove("hidden");
    this.h = this.panel.offsetHeight;
    if (!this.anim && !this.isOpen) this.set(this.h);            // fresh open starts below the screen…
    this.isOpen = true;
    this.to(0, 0);                                               // …a reopen mid-close starts where it is
  }

  close(velocity = 0) {
    this.isOpen = false;
    this.to(this.h || this.panel.offsetHeight, velocity, () => {
      this.panel.classList.add("hidden"); this.scrim && this.scrim.classList.add("hidden");
      this.onClosed && this.onClosed();
    });
  }

  to(target, velocity, done) {
    this.anim && this.anim.stop();
    const momentum = Math.abs(velocity) > 400 && target === 0;
    this.anim = spring({ from: this.y, to: target, velocity, damping: momentum ? 0.8 : 1, response: 0.3,
      onUpdate: (v) => this.set(v), onComplete: () => { this.anim = null; done && done(); } });
  }

  down(e) {
    if (e.button > 0 || e.target.closest("input, select, textarea") || !this.dragFrom(e.target)) return;
    const startY = e.clientY, base = this.anim ? this.anim.value : this.y;    // grab the live position
    const vel = new Velocity();
    let dragging = false;
    vel.add(0, e.clientY);
    const move = (ev) => {
      const dy = ev.clientY - startY;
      if (!dragging) {
        if (Math.abs(dy) < 8) return;
        if (dy < 0 && this.panel.scrollTop > 0) return cleanup();          // let the content scroll
        dragging = true;
        this.anim && this.anim.stop(); this.anim = null;
        this.panel.setPointerCapture(ev.pointerId);
        this.panel.classList.add("dragging");
      }
      ev.preventDefault();
      vel.add(0, ev.clientY);
      const y = base + dy;
      this.set(y < 0 ? rubberband(y, this.h) : y);
    };
    const up = () => {
      cleanup();
      if (!dragging) return;
      this.panel.classList.remove("dragging");
      const v = vel.get().y;
      const landing = this.y + project(v);
      if (landing > this.h * 0.45) this.close(v); else { this.isOpen = true; this.to(0, v); }
      const swallow = (c) => { c.stopPropagation(); c.preventDefault(); };
      this.panel.addEventListener("click", swallow, { capture: true, once: true });
      setTimeout(() => this.panel.removeEventListener("click", swallow, { capture: true }), 0);
    };
    const cleanup = () => {
      removeEventListener("pointermove", move); removeEventListener("pointerup", up); removeEventListener("pointercancel", up);
    };
    addEventListener("pointermove", move, { passive: false });
    addEventListener("pointerup", up); addEventListener("pointercancel", up);
  }
}
