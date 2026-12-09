/* Motion and layout scaffolding for PolyScribe.
 *
 * Four jobs, none of which needs a library:
 *   1. an adaptive rem grid, so the design holds its proportions at any width
 *   2. a spring integrator for anything under continuous control
 *   3. clip-mask reveals for words and lines, and in-view entrances
 *   4. scroll parallax, and the opening curtain
 *
 * Deliberately no smooth-scroll library. Hijacking the wheel to animate the
 * page fights trackpad inertia, keyboard paging and screen readers, and a
 * dependency is a poor trade for it. Anchor jumps use CSS scroll-behavior.
 */

(() => {
  "use strict";

  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const root = document.documentElement;

  // ───────────────────────────── adaptive rem ─────────────────────────────
  // Media queries handle every width up to the 1920px design base. Above it
  // there is no query to write, so the root size is scaled here instead.

  const FONT_BASE = 16;
  const BASE_WIDTH = 1920;
  const SCALE_COEF = 0.6666;

  function scaleRoot() {
    const reduction = ((BASE_WIDTH - window.innerWidth) / BASE_WIDTH) * 100 * SCALE_COEF;
    const size = FONT_BASE - (FONT_BASE * reduction) / 100;
    if (size > FONT_BASE) root.style.fontSize = `${size}px`;
    else root.style.removeProperty("font-size");
  }

  // ───────────────────────────────── springs ──────────────────────────────

  class Spring {
    constructor(value = 0, { tension = 200, friction = 26 } = {}) {
      this.x = value;
      this.v = 0;
      this.target = value;
      this.tension = tension;
      this.friction = friction;
      this.settled = true;
    }

    to(target) {
      if (target === this.target) return;
      this.target = target;
      this.settled = false;
    }

    jump(value) {
      this.x = this.target = value;
      this.v = 0;
      this.settled = true;
    }

    step(dt) {
      if (this.settled) return false;
      // A long frame (a backgrounded tab) would otherwise integrate into a
      // wild overshoot, so the step is capped rather than trusted.
      const h = Math.min(dt, 1 / 30);
      this.v += (-this.tension * (this.x - this.target) - this.friction * this.v) * h;
      this.x += this.v * h;
      if (Math.abs(this.x - this.target) < 0.0004 && Math.abs(this.v) < 0.0004) {
        this.x = this.target;
        this.v = 0;
        this.settled = true;
      }
      return true;
    }
  }

  // One rAF loop drives every subscriber; a loop per animation would not.
  const ticks = new Set();
  let last = performance.now();

  function frame(now) {
    const dt = (now - last) / 1000;
    last = now;
    for (const fn of ticks) fn(dt);
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  const onTick = (fn) => ticks.add(fn);

  // ───────────────────────────── text splitting ───────────────────────────

  /** Wrap each word in a clipping box so it can slide up from behind an edge. */
  function splitWords(el) {
    const words = el.textContent.trim().split(/\s+/);
    el.textContent = "";
    return words.map((word, i) => {
      const clip = document.createElement("span");
      clip.className = "clip";
      const inner = document.createElement("span");
      inner.className = "clip-in";
      inner.textContent = word;
      clip.appendChild(inner);
      el.appendChild(clip);
      if (i < words.length - 1) el.appendChild(document.createTextNode(" "));
      return inner;
    });
  }

  /** Same, but the author has already marked the lines up as .line elements. */
  function splitLines(el) {
    return [...el.querySelectorAll(".line")].map((line) => {
      const inner = document.createElement("span");
      inner.className = "clip-in";
      while (line.firstChild) inner.appendChild(line.firstChild);
      line.appendChild(inner);
      line.classList.add("clip", "clip-block");
      return inner;
    });
  }

  const EASES = {
    expo: "cubic-bezier(0.16, 1, 0.3, 1)",
    quart: "cubic-bezier(0.25, 1, 0.5, 1)",
    cubic: "cubic-bezier(0.65, 0, 0.35, 1)",
  };

  /** Stage a reveal and return a function that plays it. */
  function prepareReveal(el) {
    const kind = el.dataset.reveal;
    const stagger = Number(el.dataset.stagger || 110);
    const duration = Number(el.dataset.duration || 950);
    const delay = Number(el.dataset.delay || 0);
    const ease = EASES[el.dataset.ease] || EASES.expo;

    // Splitting into words reads textContent, which would flatten any markup
    // inside. An element authored as lines is always split as lines, whatever
    // it asked for, so colour spans inside it survive.
    const authoredLines = el.querySelector(".line") !== null;
    const parts = kind === "lines" || authoredLines ? splitLines(el) : splitWords(el);
    for (const part of parts) {
      part.style.transition = reduced
        ? "none"
        : `transform ${duration}ms ${ease}, opacity ${Math.round(duration * 0.7)}ms linear`;
    }
    el.classList.add("reveal-staged");

    return () => {
      parts.forEach((part, i) => {
        part.style.transitionDelay = reduced ? "0ms" : `${delay + i * stagger}ms`;
      });
      el.classList.add("revealed");
    };
  }

  // Everything marked for reveal is staged immediately, so no unstyled text
  // flashes before the observer or the loader gets to it.
  const pending = new Map();
  for (const el of document.querySelectorAll("[data-reveal]")) {
    pending.set(el, prepareReveal(el));
  }

  /** Play a reveal now, by element or by selector. */
  function play(target) {
    const el = typeof target === "string" ? document.querySelector(target) : target;
    const fn = pending.get(el);
    if (fn) {
      fn();
      pending.delete(el);
    }
  }

  // Reveals below the fold wait for the viewport. The hero's are played by the
  // loader instead, so they are skipped here.
  const heroReveals = new Set(document.querySelectorAll(".hero [data-reveal]"));
  const revealObserver = new IntersectionObserver(
    (entries, obs) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        play(entry.target);
        obs.unobserve(entry.target);
      }
    },
    { rootMargin: "0px 0px -12% 0px" }
  );
  for (const el of pending.keys()) {
    if (!heroReveals.has(el)) revealObserver.observe(el);
  }

  // ─────────────────────────── in-view entrances ──────────────────────────

  const inviewObserver = new IntersectionObserver(
    (entries, obs) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const delay = Number(entry.target.dataset.delay || 0);
        entry.target.style.transitionDelay = reduced ? "0ms" : `${delay}ms`;
        entry.target.classList.add("in");
        obs.unobserve(entry.target);
      }
    },
    { rootMargin: "0px 0px -10% 0px" }
  );
  for (const el of document.querySelectorAll("[data-inview]")) inviewObserver.observe(el);

  /** Entrances created after load (history rows) need registering too. */
  function observeInview(el) {
    inviewObserver.observe(el);
  }

  // ───────────────────────────────── parallax ─────────────────────────────

  const parallaxY = [...document.querySelectorAll("[data-parallax]")].map((el) => ({
    el,
    rate: Number(el.dataset.parallax),
  }));
  const parallaxX = [...document.querySelectorAll("[data-parallax-x]")].map((el) => ({
    el,
    rate: Number(el.dataset.parallaxX),
  }));

  function applyParallax() {
    if (reduced) return;
    const h = window.innerHeight;

    for (const { el, rate } of parallaxY) {
      const box = el.getBoundingClientRect();
      // 0 when the element's top sits at the bottom of the viewport, 1 when
      // its bottom reaches the top.
      const progress = (h - box.top) / (h + box.height);
      el.style.transform = `translate3d(0, ${(progress - 0.5) * rate * 100}%, 0)`;
    }

    for (const { el, rate } of parallaxX) {
      const box = el.getBoundingClientRect();
      const progress = (h - box.top) / (h + box.height);
      el.style.transform = `translate3d(${(progress - 0.5) * rate * 2}%, 0, 0)`;
    }
  }

  let scrollQueued = false;
  function onScroll() {
    if (scrollQueued) return;
    scrollQueued = true;
    requestAnimationFrame(() => {
      applyParallax();
      scrollQueued = false;
    });
  }

  // ──────────────────────────── hover springs ─────────────────────────────

  const canHover = window.matchMedia("(hover: hover) and (min-width: 769px)").matches;

  /**
   * Spring a property between two values on pointer enter and leave.
   * Skipped on touch and narrow screens, where there is no hover to answer.
   */
  function hoverSpring(el, { from = 0, to = 1, tension = 300, friction = 22, apply }) {
    if (!canHover || reduced) return;
    const spring = new Spring(from, { tension, friction });
    let live = false;

    onTick((dt) => {
      if (!spring.step(dt) && !live) return;
      live = !spring.settled;
      apply(spring.x);
    });

    el.addEventListener("pointerenter", () => {
      spring.to(to);
      live = true;
    });
    el.addEventListener("pointerleave", () => {
      spring.to(from);
      live = true;
    });
  }

  // ─────────────────────────────── the loader ─────────────────────────────

  const MIN_VISIBLE = reduced ? 200 : 1200;
  const MAX_VISIBLE = 2600;
  const EXIT = reduced ? 0 : 780;

  const loader = document.getElementById("loader");
  const fill = document.getElementById("loader-fill");
  const skip = document.getElementById("loader-skip");

  let lifted = false;

  function lift() {
    if (lifted) return;
    lifted = true;

    document.body.classList.remove("locked");
    document.body.classList.add("ready");

    // The hero's reveals were held back for this moment.
    for (const el of heroReveals) play(el);
    document.dispatchEvent(new CustomEvent("polyscribe:ready"));

    if (!loader) return;
    loader.classList.add("lifting");
    setTimeout(() => loader.remove(), EXIT);
  }

  function startLoader() {
    if (!loader) {
      lift();
      return;
    }
    document.body.classList.add("locked");

    if (fill && !reduced) {
      fill.style.transition = `transform ${MIN_VISIBLE - 120}ms ${EASES.cubic}`;
      // Two frames, so the transition has a start value to move away from.
      requestAnimationFrame(() =>
        requestAnimationFrame(() => {
          fill.style.transform = "scaleX(1)";
        })
      );
    }

    skip?.addEventListener("click", lift);

    const begin = () => setTimeout(lift, MIN_VISIBLE);
    if (document.readyState === "complete") begin();
    else window.addEventListener("load", begin, { once: true });

    // If `load` never fires — a slow font, a stalled image — the page still
    // has to become usable.
    setTimeout(lift, MAX_VISIBLE);
  }

  // ──────────────────────────────── start ─────────────────────────────────

  scaleRoot();
  window.addEventListener("resize", scaleRoot);
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll);
  applyParallax();

  if (!sessionStorage.getItem("polyscribe:seen")) {
    try {
      sessionStorage.setItem("polyscribe:seen", "1");
    } catch (error) {
      /* private browsing; the curtain simply shows again */
    }
    startLoader();
  } else {
    // Second visit in the same session: the curtain has made its point.
    loader?.remove();
    lift();
  }

  window.Motion = { Spring, onTick, hoverSpring, observeInview, canHover, reduced };
})();
