/* The strata field.
   Contour lines of an imaginary excavation, drawn once into a canvas and then drifted.
   It is decoration with a job: it makes the page feel like a physical site, and it reacts
   to the two things this UI is about — typing a query and running a search (a "dig" pulse
   compresses the layers for a moment, then they settle).

   No library, no images, no network. Honours prefers-reduced-motion and stops drawing
   while the tab is hidden. */

(() => {
  "use strict";

  const canvas = document.getElementById("strata");
  if (!canvas) return;
  const context = canvas.getContext("2d", { alpha: true });
  if (!context) return;

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const LAYERS = 26;
  let width = 0;
  let height = 0;
  let dpr = 1;
  let time = 0;
  let dig = 0;
  let frame = null;
  let palette = null;

  function readPalette() {
    const styles = getComputedStyle(document.documentElement);
    return {
      accent: styles.getPropertyValue("--accent").trim() || "#b23a1b",
      verdigris: styles.getPropertyValue("--verdigris").trim() || "#25675c",
      ink: styles.getPropertyValue("--ink-faint").trim() || "#8a8070",
      dark: document.documentElement.dataset.theme === "dark",
    };
  }

  function toRgba(hex, alpha) {
    const clean = hex.replace("#", "");
    const full = clean.length === 3 ? clean.split("").map((ch) => ch + ch).join("") : clean;
    const value = Number.parseInt(full, 16);
    const r = (value >> 16) & 255;
    const g = (value >> 8) & 255;
    const b = value & 255;
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  // One deterministic profile per layer: no randomness at draw time, so resizing or
  // returning to the tab never reshuffles the artwork.
  const layers = Array.from({ length: LAYERS }, (_, index) => {
    const seed = (index + 1) * 12.9898;
    const jitter = (offset) => (Math.sin(seed * offset) + 1) / 2;
    return {
      base: (index + 1) / (LAYERS + 1.6),
      amplitude: 0.02 + jitter(1.7) * 0.05,
      frequency: 0.7 + jitter(3.1) * 1.9,
      phase: jitter(5.3) * Math.PI * 2,
      speed: 0.16 + jitter(7.7) * 0.34,
      alpha: 0.1 + jitter(9.4) * 0.2,
      weight: jitter(11.2) > 0.72 ? 1.4 : 0.7,
      tone: jitter(13.6) > 0.8 ? "accent" : jitter(4.2) > 0.62 ? "verdigris" : "ink",
    };
  });

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = Math.min(window.innerHeight, 1180);
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    canvas.style.height = `${height}px`;
    context.setTransform(dpr, 0, 0, dpr, 0, 0);
    palette = readPalette();
    if (reduceMotion.matches) draw();
  }

  function draw() {
    if (!palette) palette = readPalette();
    context.clearRect(0, 0, width, height);

    const step = Math.max(10, Math.round(width / 110));
    const compress = dig * 0.16;
    const centre = height * 0.52;

    for (const layer of layers) {
      const baseY = layer.base * height;
      const drift = time * layer.speed;
      context.beginPath();
      for (let x = -40; x <= width + 40; x += step) {
        const wobble =
          Math.sin(x * 0.006 * layer.frequency + layer.phase + drift) * layer.amplitude +
          Math.sin(x * 0.017 * layer.frequency - drift * 1.4 + layer.phase * 0.7) *
            layer.amplitude *
            0.45;
        const pull = (baseY - centre) * compress * (0.4 + layer.base * 0.6);
        const y = baseY + wobble * height + pull;
        if (x === -40) context.moveTo(x, y);
        else context.lineTo(x, y);
      }
      context.strokeStyle = toRgba(
        palette[layer.tone],
        layer.alpha * (palette.dark ? 0.7 : 1),
      );
      context.lineWidth = layer.weight;
      context.stroke();
    }
  }

  function loop(timestamp) {
    frame = null;
    time += reduceMotion.matches ? 0 : 0.0016 * (1 + dig * 2.4);
    dig *= 0.94;
    if (dig < 0.004) dig = 0;
    draw();
    if (!reduceMotion.matches && !document.hidden) {
      frame = requestAnimationFrame(loop);
    }
  }

  function start() {
    if (frame !== null) return;
    frame = requestAnimationFrame(loop);
  }

  function stop() {
    if (frame !== null) {
      cancelAnimationFrame(frame);
      frame = null;
    }
  }

  window.addEventListener("resize", resize, { passive: true });

  window.addEventListener("quarry:dig", () => {
    dig = 1;
    start();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stop();
    else start();
  });

  reduceMotion.addEventListener?.("change", () => {
    if (reduceMotion.matches) {
      stop();
      dig = 0;
      draw();
    } else {
      start();
    }
  });

  // Theme flips change the palette the lines are drawn from.
  new MutationObserver(() => {
    palette = readPalette();
    draw();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  resize();
  start();
})();
