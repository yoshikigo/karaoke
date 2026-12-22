// Springs in Apple's terms (damping ratio + response), momentum projection and rubber-banding.
// Always started from the current on-screen value so any animation can be grabbed and reversed mid-flight.

export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Animate a number with a spring. `velocity` is units/s (e.g. px/s from a pointer release). */
export function spring({ from, to, velocity = 0, damping = 1, response = 0.35, onUpdate, onComplete, rest = 0.5 }) {
  let x = from, v = velocity, raf = 0, last = 0, stopped = false;
  const k = (2 * Math.PI / response) ** 2, c = (4 * Math.PI * damping) / response;
  const ctl = { stop() { stopped = true; cancelAnimationFrame(raf); }, get value() { return x; }, get velocity() { return v; }, done: false };
  const finish = () => { x = to; v = 0; ctl.done = true; onUpdate(to); onComplete && onComplete(); };
  if (reducedMotion()) { queueMicrotask(finish); return ctl; }
  const step = (now) => {
    if (stopped) return;
    const dt = last ? Math.min(0.05, (now - last) / 1000) : 1 / 60;
    last = now;
    const n = Math.max(1, Math.ceil(dt / 0.004)), h = dt / n;
    for (let i = 0; i < n; i++) { const a = -k * (x - to) - c * v; v += a * h; x += v * h; }
    if (Math.abs(v) < rest * 4 && Math.abs(x - to) < rest) { finish(); return; }
    onUpdate(x);
    raf = requestAnimationFrame(step);
  };
  raf = requestAnimationFrame(step);
  return ctl;
}

/** Where a flick comes to rest (Apple's exponential-decay projection, px/s → px). */
export function project(velocity, decelerationRate = 0.998) {
  return ((velocity / 1000) * decelerationRate) / (1 - decelerationRate);
}

/** Progressive resistance past a boundary. */
export function rubberband(overshoot, dimension, constant = 0.55) {
  const o = Math.abs(overshoot);
  return Math.sign(overshoot) * (o * dimension * constant) / (dimension + constant * o);
}

/** Pointer velocity from the last ~100 ms of samples. */
export class Velocity {
  constructor() { this.s = []; }
  add(x, y, t = performance.now()) { this.s.push({ x, y, t }); while (this.s.length > 2 && t - this.s[0].t > 100) this.s.shift(); }
  get() {
    if (this.s.length < 2) return { x: 0, y: 0 };
    const a = this.s[0], b = this.s[this.s.length - 1], dt = (b.t - a.t) / 1000 || 1 / 60;
    if (performance.now() - b.t > 80) return { x: 0, y: 0 };      // finger stopped before lifting
    return { x: (b.x - a.x) / dt, y: (b.y - a.y) / dt };
  }
}
