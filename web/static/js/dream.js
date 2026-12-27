/**
 * Eón Dream Logic
 * Visualización neuronal del reservorio ESN en tiempo real (Canvas High-DPI)
 */

(function (global) {
  "use strict";

  let dreamCtx = null;
  let dreamCanvas = null;
  let dreamWidth = 0;
  let dreamHeight = 0;
  let dreamMode = "grid"; // 'grid' | 'path'
  let dreamPulse = true;
  let dreamPhase = 0;
  let dreamPath = [];
  const MAX_DREAM_PATH = 500;
  let dreamLoopId = null;
  let dreamAeon = null;
  let resizeBound = false;
  let lastHudUpdate = 0;

  function initDream() {
    dreamCanvas = document.getElementById("dreamCanvas");
    if (!dreamCanvas) return;

    if (!dreamAeon && typeof AeonCore !== "undefined") {
      dreamAeon = new AeonCore({
        reservoirSize: 100,
        inputSize: 1,
        outputSize: 1,
        spectralRadius: 0.95,
        leakRate: 0.25,
        sparsityFactor: 5,
      });
    }

    dreamCtx = dreamCanvas.getContext("2d");

    if (!resizeBound) {
      resizeBound = true;
      window.addEventListener("resize", resizeDream);
    }

    resizeDream();

    if (!dreamLoopId) {
      animateDream();
    }
  }

  function resizeDream() {
    if (!dreamCanvas || !dreamCtx) return;
    const parent = dreamCanvas.parentElement;
    const rect = parent ? parent.getBoundingClientRect() : null;
    const cssWidth = Math.max(
      1,
      Math.floor(rect && rect.width > 0 ? rect.width : window.innerWidth)
    );
    const cssHeight = Math.max(
      1,
      Math.floor(rect && rect.height > 0 ? rect.height : window.innerHeight)
    );
    const dpr = Math.min(window.devicePixelRatio || 1, 2);

    dreamWidth = cssWidth;
    dreamHeight = cssHeight;

    dreamCanvas.width = Math.floor(cssWidth * dpr);
    dreamCanvas.height = Math.floor(cssHeight * dpr);
    dreamCanvas.style.width = `${cssWidth}px`;
    dreamCanvas.style.height = `${cssHeight}px`;

    dreamCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    dreamCtx.fillStyle = "#060810";
    dreamCtx.fillRect(0, 0, dreamWidth, dreamHeight);
  }

  function updateDreamConfig(params = {}) {
    if (!dreamAeon) return;
    dreamAeon.reconfigure(params);
  }

  function setDreamMode(mode) {
    dreamMode = mode;
    dreamPath = [];

    document.querySelectorAll(".dream-btn[data-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mode === mode);
    });

    if (dreamCtx && dreamWidth > 0 && dreamHeight > 0) {
      dreamCtx.shadowBlur = 0;
      dreamCtx.fillStyle = "#060810";
      dreamCtx.fillRect(0, 0, dreamWidth, dreamHeight);
    }
  }

  function togglePulse() {
    dreamPulse = !dreamPulse;
    const btn = document.getElementById("btnPulse");
    if (btn) {
      btn.textContent = dreamPulse ? "Pulse: ON" : "Pulse: OFF";
      btn.classList.toggle("active", dreamPulse);
    }
  }

  function updateHud() {
    const now = performance.now();
    if (now - lastHudUpdate < 250 || !dreamAeon) return;
    lastHudUpdate = now;

    const hudEl = document.getElementById("dreamTelemetry");
    if (hudEl) {
      const energyPct = Math.min(100, Math.round(dreamAeon.energy * 100));
      hudEl.textContent =
        `ρ=${dreamAeon.config.spectralRadius.toFixed(2)} · ` +
        `α=${dreamAeon.config.leakRate.toFixed(2)} · ` +
        `Energía ${energyPct}% · ` +
        `Ciclos ${dreamAeon.samplesProcessed}`;
    }
  }

  function animateDream() {
    dreamLoopId = requestAnimationFrame(animateDream);

    const viewEl = document.getElementById("dreamView");
    if (!viewEl || viewEl.style.display === "none") return;
    if (document.visibilityState === "hidden") return;
    if (!dreamAeon || !dreamCtx) return;

    if (dreamWidth < 10 || dreamHeight < 10) {
      resizeDream();
    }

    // 1. Update ESN Physics
    if (dreamPulse) {
      const input =
        Math.sin(dreamPhase) * 0.55 + Math.cos(dreamPhase * 0.37) * 0.25;
      dreamAeon.update([input]);
      dreamPhase += 0.05;
    } else {
      dreamAeon.update([(Math.random() - 0.5) * 0.12]);
    }

    // 2. Render
    if (dreamMode === "grid") {
      renderDreamGrid();
    } else {
      renderDreamPath();
    }

    updateHud();
  }

  function renderDreamGrid() {
    const cols = 10;
    const rows = 10;
    const cellW = dreamWidth / cols;
    const cellH = dreamHeight / rows;

    dreamCtx.shadowBlur = 0;
    dreamCtx.fillStyle = "rgba(6, 8, 16, 0.28)";
    dreamCtx.fillRect(0, 0, dreamWidth, dreamHeight);

    for (let i = 0; i < 100; i++) {
      const x = (i % cols) * cellW;
      const y = Math.floor(i / cols) * cellH;
      const val = dreamAeon.states[i] || 0;
      const absVal = Math.abs(val);

      // Paleta azul-cian-violeta alineada a Senselab
      const hue = (195 + i * 1.15 + dreamPhase * 6) % 360;
      const sat = 75 + absVal * 20;
      const lit = 14 + ((val + 1) / 2) * 52;

      dreamCtx.fillStyle = `hsl(${hue}, ${sat}%, ${lit}%)`;

      if (absVal > 0.55) {
        dreamCtx.shadowBlur = 14;
        dreamCtx.shadowColor = dreamCtx.fillStyle;
      } else {
        dreamCtx.shadowBlur = 0;
      }

      dreamCtx.fillRect(x + 2, y + 2, Math.max(1, cellW - 4), Math.max(1, cellH - 4));
    }
    dreamCtx.shadowBlur = 0;
  }

  function renderDreamPath() {
    dreamCtx.shadowBlur = 0;
    dreamCtx.fillStyle = "rgba(6, 8, 16, 0.06)";
    dreamCtx.fillRect(0, 0, dreamWidth, dreamHeight);

    const x = ((dreamAeon.states[0] + 1) / 2) * dreamWidth;
    const y = ((dreamAeon.states[1] + 1) / 2) * dreamHeight;

    dreamPath.push({ x, y });
    if (dreamPath.length > MAX_DREAM_PATH) dreamPath.shift();

    if (dreamPath.length > 1) {
      dreamCtx.beginPath();
      dreamCtx.moveTo(dreamPath[0].x, dreamPath[0].y);
      for (let i = 1; i < dreamPath.length; i++) {
        dreamCtx.lineTo(dreamPath[i].x, dreamPath[i].y);
      }
      const hue = (200 + dreamPhase * 15) % 360;
      dreamCtx.strokeStyle = `hsl(${hue}, 90%, 62%)`;
      dreamCtx.lineWidth = 2;
      dreamCtx.lineJoin = "round";
      dreamCtx.stroke();

      // Cabeza luminosa del atractor
      const head = dreamPath[dreamPath.length - 1];
      dreamCtx.beginPath();
      dreamCtx.arc(head.x, head.y, 4, 0, Math.PI * 2);
      dreamCtx.fillStyle = "#ffffff";
      dreamCtx.shadowBlur = 12;
      dreamCtx.shadowColor = `hsl(${hue}, 100%, 65%)`;
      dreamCtx.fill();
      dreamCtx.shadowBlur = 0;
    }
  }

  global.initDream = initDream;
  global.resizeDream = resizeDream;
  global.setDreamMode = setDreamMode;
  global.togglePulse = togglePulse;
  global.updateDreamConfig = updateDreamConfig;
})(typeof window !== "undefined" ? window : globalThis);
