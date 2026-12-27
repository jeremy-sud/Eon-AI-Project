/**
 * Eón Web Interface - Alchemical Transmutation Visualization & Edge Pipeline
 *
 * ⚗️ OPUS MAGNUM - Pipeline de Acondicionamiento de Señales (Kalman + ESN)
 *
 * Fases:
 * - NIGREDO (⚫): Ingesta de señal cruda con ruido
 * - ALBEDO  (⚪): Purificación (Filtro de Kalman 1D + remoción de outliers Z-score + suavizado)
 * - RUBEDO  (🔴): Inferencia final con reservorio ESN (backend remoto o núcleo AeonCore Edge)
 * - OPUS    (✨): Resultado consolidado y visualización comparativa en Canvas
 */

(function (global) {
  "use strict";

  /**
   * Implementación fiel en JavaScript del pipeline de `phase1-foundations/python/core/alchemy.py`
   * para ejecución real Edge en navegador cuando el backend remoto no está disponible (502/offline).
   */
  class LocalAlchemicalEngine {
    constructor() {
      this.Q = 0.01;
      this.R = 0.1;
      this.outlierThreshold = 2.5;
      this.windowSize = 5;
      this.reset();
    }

    reset() {
      this.phase = "MATERIA_PRIMA";
      this.rawData = [];
      this.purifiedData = [];
      this.gold = null;
      this.confidence = 0;
      this.noiseRemovedPercent = 0;
      this.transmutationCount = this.transmutationCount || 0;
    }

    _variance(arr) {
      if (!arr || arr.length < 2) return 0;
      const mean = arr.reduce((a, b) => a + b, 0) / arr.length;
      return arr.reduce((acc, v) => acc + (v - mean) * (v - mean), 0) / arr.length;
    }

    _std(arr) {
      return Math.sqrt(this._variance(arr));
    }

    nigredo(rawData) {
      this.phase = "NIGREDO";
      this.rawData = Array.from(rawData, Number);
      this.purifiedData = [];
      return this.getVisualizationState();
    }

    albedo() {
      if (!this.rawData.length) {
        throw new Error("No hay materia prima. Ejecuta nigredo primero.");
      }
      this.phase = "ALBEDO";
      const data = this.rawData.slice();
      const origVar = this._variance(data);

      // 1. Filtro de Kalman 1D
      let x = data[0];
      let P = 1.0;
      let filtered = new Array(data.length);
      for (let i = 0; i < data.length; i++) {
        const Ppred = P + this.Q;
        const K = Ppred / (Ppred + this.R);
        x = x + K * (data[i] - x);
        P = (1 - K) * Ppred;
        filtered[i] = x;
      }

      // 2. Remoción de outliers por Z-score e interpolación lineal
      const mean = filtered.reduce((a, b) => a + b, 0) / filtered.length;
      const std = this._std(filtered);
      if (std > 1e-8) {
        const validIdx = [];
        for (let i = 0; i < filtered.length; i++) {
          if (Math.abs((filtered[i] - mean) / std) < this.outlierThreshold) {
            validIdx.push(i);
          }
        }
        if (validIdx.length >= 2 && validIdx.length < filtered.length) {
          const clean = filtered.slice();
          for (let i = 0; i < filtered.length; i++) {
            if (Math.abs((filtered[i] - mean) / std) >= this.outlierThreshold) {
              let left = validIdx[0];
              let right = validIdx[validIdx.length - 1];
              for (let k = 0; k < validIdx.length; k++) {
                if (validIdx[k] <= i) left = validIdx[k];
                if (validIdx[k] >= i) {
                  right = validIdx[k];
                  break;
                }
              }
              if (left === right) {
                clean[i] = filtered[left];
              } else {
                const t = (i - left) / (right - left);
                clean[i] = filtered[left] * (1 - t) + filtered[right] * t;
              }
            }
          }
          filtered = clean;
        }
      }

      // 3. Media móvil centrada (ventana 5)
      if (filtered.length > this.windowSize) {
        const half = Math.floor(this.windowSize / 2);
        const smoothed = new Array(filtered.length);
        for (let i = 0; i < filtered.length; i++) {
          let sum = 0;
          for (let j = -half; j <= half; j++) {
            const idx = Math.max(0, Math.min(filtered.length - 1, i + j));
            sum += filtered[idx];
          }
          smoothed[i] = sum / this.windowSize;
        }
        filtered = smoothed;
      }

      // Varianza reducida antes de re-escalado [-1, 1]
      const filteredVar = this._variance(filtered);
      if (origVar > 1e-10) {
        const reduction = (1 - filteredVar / origVar) * 100;
        this.noiseRemovedPercent = Math.max(0, Math.min(99.5, reduction));
      } else {
        this.noiseRemovedPercent = 0;
      }

      // 4. Normalización a [-1, 1]
      const minVal = Math.min(...filtered);
      const maxVal = Math.max(...filtered);
      if (maxVal - minVal > 1e-6) {
        filtered = filtered.map((v) => ((v - minVal) / (maxVal - minVal)) * 2 - 1);
      }

      this.purifiedData = filtered;
      return this.getVisualizationState();
    }

    rubedo() {
      if (!this.purifiedData.length) {
        throw new Error("No hay datos purificados. Ejecuta albedo primero.");
      }
      this.phase = "RUBEDO";

      let gold = this.purifiedData[this.purifiedData.length - 1];
      let confidence = 0.72;

      // Inferencia real one-step-ahead con AeonCore (ESN)
      if (typeof AeonCore !== "undefined" && this.purifiedData.length >= 25) {
        const esn = new AeonCore({
          reservoirSize: 24,
          inputSize: 1,
          outputSize: 1,
          spectralRadius: 0.9,
          leakRate: 0.35,
          sparsityFactor: 4,
        });

        const inputs = this.purifiedData.slice(0, -1);
        const targets = this.purifiedData.slice(1);
        const mse = esn.train(inputs, targets, 15);

        // Predecir el siguiente valor tras el último dato purificado
        esn.update([this.purifiedData[this.purifiedData.length - 1]]);
        const pred = esn.predict();
        gold = Number(pred[0]);
        confidence = Math.max(0.25, Math.min(0.99, 1 - Math.sqrt(Math.max(0, mse))));
      }

      this.gold = gold;
      this.confidence = confidence;
      this.transmutationCount += 1;
      this.phase = "OPUS_COMPLETE";

      return {
        success: true,
        phase: "OPUS_COMPLETE",
        gold: this.gold,
        confidence: this.confidence,
        transmutation_complete: true,
        engine: "edge-local",
        purified: this.purifiedData,
        state: this.getVisualizationState(),
      };
    }

    getVisualizationState() {
      const progressMap = {
        MATERIA_PRIMA: 0,
        NIGREDO: 25,
        ALBEDO: 60,
        CITRINITAS: 75,
        RUBEDO: 85,
        OPUS_COMPLETE: 100,
      };
      return {
        phase: this.phase,
        progress: progressMap[this.phase] || 0,
        state: {
          nigredo_samples: this.rawData.length,
          albedo_samples: this.purifiedData.length,
          noise_removed_percent: Number(this.noiseRemovedPercent.toFixed(1)),
          prediction_confidence: Number(this.confidence.toFixed(3)),
          transmutation_count: this.transmutationCount,
        },
      };
    }
  }

  const Alchemy = {
    API_BASE: "",
    localEngine: new LocalAlchemicalEngine(),

    state: {
      currentPhase: "MATERIA_PRIMA",
      progress: 0,
      isTransmuting: false,
      engineMode: "edge", // 'cloud' | 'edge'
      lastRaw: [],
      lastPurified: [],
      lastGold: null,
    },

    phases: {
      MATERIA_PRIMA: {
        symbol: "🪨",
        name: "Materia Prima",
        description: "Esperando señal cruda",
      },
      NIGREDO: {
        symbol: "⚫",
        name: "Nigredo",
        description: "Ingesta de datos crudos",
      },
      ALBEDO: {
        symbol: "⚪",
        name: "Albedo",
        description: "Purificación Kalman + Z-score",
      },
      CITRINITAS: {
        symbol: "🟡",
        name: "Citrinitas",
        description: "Proyección pre-inferencia",
      },
      RUBEDO: {
        symbol: "🔴",
        name: "Rubedo",
        description: "Inferencia neuronal ESN",
      },
      OPUS_COMPLETE: {
        symbol: "✨",
        name: "Opus Complete",
        description: "Transmutación completada",
      },
    },

    init() {
      this.createVisualization();
      this.bindEvents();
      this.drawSignalChart([], [], null);

      if (global.EonApi && typeof global.EonApi.subscribe === "function") {
        let fetchedOnlineOnce = false;
        global.EonApi.subscribe((apiState) => {
          this.updateEngineBadge(apiState.mode === "online" ? "cloud" : "edge");
          if (apiState.mode === "online" && !fetchedOnlineOnce) {
            fetchedOnlineOnce = true;
            this.fetchCloudStatus();
          }
        });
      }
    },

    createVisualization() {
      const container = document.getElementById("alchemyContainer");
      if (!container) return;

      container.innerHTML = `
        <div class="alchemy-panel">
          <div class="alchemy-header">
            <div class="alchemy-title-group">
              <span>⚗️ TRANSMUTACIÓN ALQUÍMICA</span>
              <span class="alchemy-engine-badge edge" id="alchemyEngineBadge">Edge Local (Kalman + AeonJS)</span>
            </div>
            <span class="alchemy-cycle-count" id="alchemyCycleCount">0 ciclos</span>
          </div>

          <div class="alchemy-phases" id="alchemyPhases">
            <div class="phase-step" data-phase="NIGREDO">
              <div class="phase-icon">⚫</div>
              <div class="phase-name">Nigredo</div>
            </div>
            <div class="phase-connector"></div>
            <div class="phase-step" data-phase="ALBEDO">
              <div class="phase-icon">⚪</div>
              <div class="phase-name">Albedo</div>
            </div>
            <div class="phase-connector"></div>
            <div class="phase-step" data-phase="RUBEDO">
              <div class="phase-icon">🔴</div>
              <div class="phase-name">Rubedo</div>
            </div>
            <div class="phase-connector"></div>
            <div class="phase-step" data-phase="OPUS_COMPLETE">
              <div class="phase-icon">✨</div>
              <div class="phase-name">Opus</div>
            </div>
          </div>

          <div class="alchemy-progress">
            <div class="alchemy-progress-bar" id="alchemyProgressBar"></div>
          </div>

          <div class="alchemy-chart-wrap">
            <canvas id="alchemyChart" height="120" aria-label="Gráfica de señal cruda y filtrada por Kalman"></canvas>
            <div class="alchemy-chart-legend">
              <span><i class="legend-dot raw"></i> Señal cruda (Nigredo)</span>
              <span><i class="legend-dot clean"></i> Filtrada Kalman (Albedo)</span>
              <span><i class="legend-dot gold"></i> Predicción ESN (Rubedo)</span>
            </div>
          </div>

          <div class="alchemy-status" id="alchemyStatus">
            <div class="status-phase">
              <span id="alchemyPhaseSymbol">🪨</span>
              <div>
                <div id="alchemyPhaseName">Materia Prima</div>
                <div id="alchemyPhaseDesc" class="status-phase-desc">Esperando señal cruda</div>
              </div>
            </div>
            <div class="status-metrics">
              <div class="metric">
                <span class="metric-label">Muestras</span>
                <span class="metric-value" id="alchemySamples">0</span>
              </div>
              <div class="metric">
                <span class="metric-label">Ruido Eliminado</span>
                <span class="metric-value" id="alchemyNoise">0%</span>
              </div>
              <div class="metric">
                <span class="metric-label">Confianza</span>
                <span class="metric-value" id="alchemyConfidence">-</span>
              </div>
            </div>
          </div>

          <div class="alchemy-controls">
            <button type="button" class="alchemy-btn" id="alchemyDemoBtn">
              <i class="fa-solid fa-flask"></i> Ejecutar Transmutación
            </button>
          </div>
        </div>
      `;

      this.injectStyles();
    },

    updateEngineBadge(mode) {
      this.state.engineMode = mode;
      const badge = document.getElementById("alchemyEngineBadge");
      if (!badge) return;
      if (mode === "cloud") {
        badge.textContent = "API Cloud Activa";
        badge.className = "alchemy-engine-badge cloud";
      } else {
        badge.textContent = "Edge Local (Kalman + AeonJS)";
        badge.className = "alchemy-engine-badge edge";
      }
    },

    injectStyles() {
      if (document.getElementById("alchemy-styles")) return;

      const style = document.createElement("style");
      style.id = "alchemy-styles";
      style.textContent = `
        .alchemy-panel {
          background: linear-gradient(135deg, rgba(15, 22, 41, 0.85) 0%, rgba(19, 30, 58, 0.85) 100%);
          border: 1px solid rgba(89, 159, 255, 0.2);
          border-radius: 12px;
          padding: 1.5rem;
        }

        .alchemy-header {
          display: flex;
          justify-content: space-between;
          align-items: center;
          flex-wrap: wrap;
          gap: 0.75rem;
          font-family: var(--font-display);
          color: #fbbf24;
          margin-bottom: 1.5rem;
          font-size: 0.9rem;
        }

        .alchemy-title-group {
          display: flex;
          align-items: center;
          gap: 0.65rem;
          flex-wrap: wrap;
        }

        .alchemy-engine-badge {
          font-family: var(--font-mono);
          font-size: 0.64rem;
          padding: 0.2rem 0.55rem;
          border-radius: 999px;
          letter-spacing: 0.03em;
          font-weight: 500;
        }

        .alchemy-engine-badge.cloud {
          background: rgba(16, 185, 129, 0.14);
          color: #34d399;
          border: 1px solid rgba(16, 185, 129, 0.35);
        }

        .alchemy-engine-badge.edge {
          background: rgba(89, 159, 255, 0.14);
          color: #8ec1ff;
          border: 1px solid rgba(89, 159, 255, 0.35);
        }

        .alchemy-cycle-count {
          font-family: var(--font-mono);
          font-size: 0.75rem;
          color: var(--text-secondary);
        }

        .alchemy-phases {
          display: flex;
          align-items: center;
          justify-content: center;
          margin-bottom: 1.25rem;
        }

        .phase-step {
          display: flex;
          flex-direction: column;
          align-items: center;
          opacity: 0.4;
          transition: all 0.3s ease;
        }

        .phase-step.active {
          opacity: 1;
          transform: scale(1.12);
        }

        .phase-step.completed {
          opacity: 0.85;
        }

        .phase-icon {
          font-size: 1.65rem;
          margin-bottom: 0.25rem;
        }

        .phase-name {
          font-size: 0.65rem;
          color: var(--text-secondary);
          text-transform: uppercase;
          letter-spacing: 0.05em;
          font-family: var(--font-mono);
        }

        .phase-connector {
          width: 34px;
          height: 2px;
          background: rgba(255, 255, 255, 0.12);
          margin: 0 8px;
          transition: background 0.3s ease;
        }

        .phase-connector.active {
          background: linear-gradient(90deg, #599fff 0%, #fbbf24 100%);
        }

        .alchemy-progress {
          height: 6px;
          background: rgba(255, 255, 255, 0.07);
          border-radius: 999px;
          overflow: hidden;
          margin-bottom: 1rem;
        }

        .alchemy-progress-bar {
          height: 100%;
          width: 0%;
          background: linear-gradient(90deg, #337cfc 0%, #22d3ee 50%, #fbbf24 100%);
          transition: width 0.45s ease;
          border-radius: 999px;
        }

        .alchemy-chart-wrap {
          background: rgba(6, 10, 20, 0.65);
          border: 1px solid rgba(255, 255, 255, 0.06);
          border-radius: 10px;
          padding: 0.75rem;
          margin-bottom: 1rem;
        }

        #alchemyChart {
          width: 100%;
          height: 120px;
          display: block;
        }

        .alchemy-chart-legend {
          display: flex;
          flex-wrap: wrap;
          gap: 1rem;
          justify-content: center;
          margin-top: 0.5rem;
          font-size: 0.68rem;
          color: var(--text-muted);
          font-family: var(--font-mono);
        }

        .legend-dot {
          display: inline-block;
          width: 8px;
          height: 8px;
          border-radius: 50%;
          margin-right: 4px;
          vertical-align: middle;
        }

        .legend-dot.raw { background: rgba(245, 158, 11, 0.75); }
        .legend-dot.clean { background: #22d3ee; }
        .legend-dot.gold { background: #fbbf24; box-shadow: 0 0 6px #fbbf24; }

        .alchemy-status {
          display: flex;
          justify-content: space-between;
          align-items: center;
          padding: 1rem;
          background: rgba(0, 0, 0, 0.28);
          border: 1px solid rgba(255, 255, 255, 0.05);
          border-radius: 10px;
          margin-bottom: 1rem;
        }

        .status-phase {
          display: flex;
          align-items: center;
          gap: 0.65rem;
        }

        #alchemyPhaseSymbol {
          font-size: 1.5rem;
        }

        #alchemyPhaseName {
          font-family: var(--font-display);
          font-size: 0.85rem;
          color: #fbbf24;
        }

        .status-phase-desc {
          font-size: 0.7rem;
          color: var(--text-muted);
          margin-top: 2px;
        }

        .status-metrics {
          display: flex;
          gap: 1.5rem;
        }

        .metric {
          display: flex;
          flex-direction: column;
          align-items: center;
        }

        .metric-label {
          font-size: 0.6rem;
          color: var(--text-muted);
          text-transform: uppercase;
          letter-spacing: 0.05em;
        }

        .metric-value {
          font-family: var(--font-mono);
          font-size: 0.92rem;
          color: #22d3ee;
          margin-top: 2px;
        }

        .alchemy-controls {
          display: flex;
          justify-content: center;
        }

        .alchemy-btn {
          background: linear-gradient(135deg, rgba(51, 124, 252, 0.18) 0%, rgba(251, 191, 36, 0.14) 100%);
          border: 1px solid rgba(251, 191, 36, 0.6);
          color: #fbbf24;
          padding: 0.65rem 1.5rem;
          border-radius: 8px;
          cursor: pointer;
          font-family: var(--font-display);
          font-size: 0.75rem;
          display: inline-flex;
          align-items: center;
          gap: 0.5rem;
          transition: all 0.2s ease;
        }

        .alchemy-btn:hover:not(:disabled) {
          background: #fbbf24;
          color: #0a0e1a;
          transform: translateY(-1px);
          box-shadow: 0 4px 16px rgba(251, 191, 36, 0.25);
        }

        .alchemy-btn:disabled {
          opacity: 0.55;
          cursor: not-allowed;
        }

        .alchemy-btn.transmuting {
          box-shadow: 0 0 18px rgba(251, 191, 36, 0.35);
        }

        @media (max-width: 560px) {
          .alchemy-panel { padding: 1rem; }
          .phase-connector { width: 16px; margin: 0 4px; }
          .phase-icon { font-size: 1.35rem; }
          .alchemy-status {
            flex-direction: column;
            gap: 1rem;
            align-items: flex-start;
          }
          .status-metrics {
            width: 100%;
            justify-content: space-between;
            gap: 0.5rem;
          }
        }
      `;

      document.head.appendChild(style);
    },

    bindEvents() {
      const demoBtn = document.getElementById("alchemyDemoBtn");
      if (demoBtn) {
        demoBtn.addEventListener("click", () => this.runDemo());
      }
    },

    drawSignalChart(rawData, purifiedData, goldPoint) {
      const canvas = document.getElementById("alchemyChart");
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const cssW = canvas.clientWidth || 640;
      const cssH = 120;
      canvas.width = Math.floor(cssW * dpr);
      canvas.height = Math.floor(cssH * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      ctx.clearRect(0, 0, cssW, cssH);

      // Rejilla sutil
      ctx.strokeStyle = "rgba(255, 255, 255, 0.05)";
      ctx.lineWidth = 1;
      for (let row = 1; row <= 3; row++) {
        const y = (cssH / 4) * row;
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(cssW, y);
        ctx.stroke();
      }

      if (!rawData || rawData.length === 0) {
        ctx.fillStyle = "rgba(148, 163, 184, 0.55)";
        ctx.font = "12px 'JetBrains Mono', monospace";
        ctx.textAlign = "center";
        ctx.fillText(
          "Pulsa 'Ejecutar Transmutación' para visualizar filtrado Kalman + ESN",
          cssW / 2,
          cssH / 2 + 4
        );
        return;
      }

      const padX = 14;
      const padY = 14;
      const plotW = cssW - padX * 2 - 18;
      const plotH = cssH - padY * 2;

      const normalizeSeries = (series) => {
        const min = Math.min(...series);
        const max = Math.max(...series);
        const span = max - min || 1;
        return series.map((v) => (v - min) / span);
      };

      const rawNorm = normalizeSeries(rawData);
      const stepX = plotW / Math.max(1, rawData.length - 1);

      // Señal cruda (Nigredo)
      ctx.beginPath();
      ctx.strokeStyle = "rgba(245, 158, 11, 0.5)";
      ctx.lineWidth = 1.2;
      rawNorm.forEach((v, i) => {
        const x = padX + i * stepX;
        const y = padY + (1 - v) * plotH;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();

      // Señal purificada (Albedo)
      if (purifiedData && purifiedData.length > 1) {
        const cleanNorm = normalizeSeries(purifiedData);
        const cStep = plotW / Math.max(1, purifiedData.length - 1);
        ctx.beginPath();
        ctx.strokeStyle = "#22d3ee";
        ctx.lineWidth = 2.2;
        cleanNorm.forEach((v, i) => {
          const x = padX + i * cStep;
          const y = padY + (1 - v) * plotH;
          if (i === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        });
        ctx.stroke();

        // Punto de inferencia (Rubedo)
        if (typeof goldPoint === "number" && !Number.isNaN(goldPoint)) {
          const clamped = Math.max(-1, Math.min(1, goldPoint));
          const normGold = (clamped + 1) / 2;
          const gx = padX + plotW + 10;
          const gy = padY + (1 - normGold) * plotH;
          const lastX = padX + plotW;
          const lastY = padY + (1 - cleanNorm[cleanNorm.length - 1]) * plotH;

          ctx.beginPath();
          ctx.setLineDash([3, 3]);
          ctx.strokeStyle = "#fbbf24";
          ctx.lineWidth = 1.5;
          ctx.moveTo(lastX, lastY);
          ctx.lineTo(gx, gy);
          ctx.stroke();
          ctx.setLineDash([]);

          ctx.beginPath();
          ctx.arc(gx, gy, 5, 0, Math.PI * 2);
          ctx.fillStyle = "#fbbf24";
          ctx.shadowBlur = 10;
          ctx.shadowColor = "#fbbf24";
          ctx.fill();
          ctx.shadowBlur = 0;
        }
      }
    },

    updateVisualization(state) {
      if (!state) return;

      this.state.currentPhase = state.phase;
      this.state.progress = state.progress;

      const progressBar = document.getElementById("alchemyProgressBar");
      if (progressBar) {
        progressBar.style.width = `${state.progress}%`;
      }

      const phaseSymbol = document.getElementById("alchemyPhaseSymbol");
      const phaseName = document.getElementById("alchemyPhaseName");
      const phaseDesc = document.getElementById("alchemyPhaseDesc");
      const phaseInfo = this.phases[state.phase] || this.phases.MATERIA_PRIMA;

      if (phaseSymbol) phaseSymbol.textContent = phaseInfo.symbol;
      if (phaseName) phaseName.textContent = phaseInfo.name;
      if (phaseDesc) phaseDesc.textContent = phaseInfo.description;

      const currentOrder = this.getPhaseOrder(state.phase);
      document.querySelectorAll(".phase-step").forEach((step) => {
        const stepPhase = step.dataset.phase;
        const stepOrder = this.getPhaseOrder(stepPhase);
        step.classList.toggle("active", stepPhase === state.phase);
        step.classList.toggle("completed", stepOrder < currentOrder);
      });

      document.querySelectorAll(".phase-connector").forEach((conn, idx) => {
        conn.classList.toggle("active", idx < currentOrder - 1);
      });

      if (state.state) {
        const samples = document.getElementById("alchemySamples");
        const noise = document.getElementById("alchemyNoise");
        const confidence = document.getElementById("alchemyConfidence");
        const cycleCount = document.getElementById("alchemyCycleCount");

        if (samples) samples.textContent = state.state.nigredo_samples || 0;
        if (noise) {
          noise.textContent = `${Number(
            state.state.noise_removed_percent || 0
          ).toFixed(1)}%`;
        }
        if (confidence) {
          const conf = Number(state.state.prediction_confidence || 0);
          confidence.textContent = conf > 0 ? `${(conf * 100).toFixed(0)}%` : "-";
        }
        if (cycleCount) {
          cycleCount.textContent = `${state.state.transmutation_count || 0} ciclos`;
        }
      }
    },

    getPhaseOrder(phase) {
      const order = {
        MATERIA_PRIMA: 0,
        NIGREDO: 1,
        ALBEDO: 2,
        CITRINITAS: 3,
        RUBEDO: 4,
        OPUS_COMPLETE: 5,
      };
      return order[phase] || 0;
    },

    async runDemo() {
      if (this.state.isTransmuting) return;

      const btn = document.getElementById("alchemyDemoBtn");
      if (btn) {
        btn.disabled = true;
        btn.classList.add("transmuting");
        btn.innerHTML =
          '<i class="fa-solid fa-spinner fa-spin"></i> Transmutando...';
      }

      this.state.isTransmuting = true;

      try {
        // Generar señal sintética ruidosa realista (armónicos + ruido gaussiano + 2 picos)
        const rawData = [];
        for (let i = 0; i < 100; i++) {
          const t = i / 10;
          const clean = Math.sin(t) + 0.35 * Math.sin(3 * t);
          const noise = (Math.random() - 0.5) * 0.9;
          const spike = i === 37 || i === 72 ? (Math.random() > 0.5 ? 2.2 : -2.2) : 0;
          rawData.push(clean + noise + spike);
        }

        const useCloud = global.EonApi && global.EonApi.isOnline();
        let completedOnCloud = false;

        if (useCloud) {
          completedOnCloud = await this._runCloudPipeline(rawData);
        }

        if (!completedOnCloud) {
          await this._runLocalEdgePipeline(rawData);
        }
      } catch (err) {
        console.warn("[Alchemy] Error en transmutación:", err);
        if (global.App && typeof global.App.showToast === "function") {
          global.App.showToast(
            "No se pudo completar la transmutación.",
            "error"
          );
        }
      } finally {
        this.state.isTransmuting = false;
        if (btn) {
          btn.disabled = false;
          btn.classList.remove("transmuting");
          btn.innerHTML =
            '<i class="fa-solid fa-flask"></i> Ejecutar Transmutación';
        }
      }
    },

    async _runCloudPipeline(rawData) {
      // Fase 1: NIGREDO
      await this.animatePhase("NIGREDO", 350);
      const nigredoRes = await global.EonApi.request("/api/alchemy/nigredo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data: rawData }),
        skipWhenOffline: true,
      });

      if (!nigredoRes.ok || !nigredoRes.data?.success) {
        return false;
      }
      this.updateEngineBadge("cloud");
      this.updateVisualization(nigredoRes.data.state);
      this.drawSignalChart(rawData, [], null);

      await this.sleep(450);

      // Fase 2: ALBEDO
      await this.animatePhase("ALBEDO", 350);
      const albedoRes = await global.EonApi.request("/api/alchemy/albedo", {
        method: "POST",
        skipWhenOffline: true,
      });

      if (!albedoRes.ok || !albedoRes.data?.success) {
        return false;
      }
      this.updateVisualization(albedoRes.data.state);

      // Previsualizar versión filtrada localmente en la gráfica si el server solo envió preview de 10
      const localPreview = new LocalAlchemicalEngine();
      localPreview.nigredo(rawData);
      localPreview.albedo();
      this.drawSignalChart(rawData, localPreview.purifiedData, null);

      await this.sleep(450);

      // Fase 3: RUBEDO
      await this.animatePhase("RUBEDO", 350);
      const rubedoRes = await global.EonApi.request("/api/alchemy/rubedo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ use_esn: false }),
        skipWhenOffline: true,
      });

      if (!rubedoRes.ok || !rubedoRes.data?.success) {
        return false;
      }

      const rubedoData = rubedoRes.data;
      this.updateVisualization(rubedoData.state);
      this.drawSignalChart(
        rawData,
        localPreview.purifiedData,
        typeof rubedoData.gold === "number" ? rubedoData.gold : null
      );

      this._notifyResult(
        rubedoData.gold,
        rubedoData.confidence,
        rubedoData.state?.state?.noise_removed_percent || 0,
        "Cloud API"
      );
      return true;
    },

    async _runLocalEdgePipeline(rawData) {
      this.updateEngineBadge("edge");

      // Fase 1: NIGREDO
      await this.animatePhase("NIGREDO", 350);
      const nigredoState = this.localEngine.nigredo(rawData);
      this.updateVisualization(nigredoState);
      this.drawSignalChart(rawData, [], null);

      await this.sleep(450);

      // Fase 2: ALBEDO (Kalman + Outliers + Suavizado + Normalización)
      await this.animatePhase("ALBEDO", 350);
      const albedoState = this.localEngine.albedo();
      this.updateVisualization(albedoState);
      this.drawSignalChart(rawData, this.localEngine.purifiedData, null);

      await this.sleep(450);

      // Fase 3: RUBEDO (Inferencia ESN real con AeonCore)
      await this.animatePhase("RUBEDO", 350);
      const result = this.localEngine.rubedo();
      this.updateVisualization(result.state);
      this.drawSignalChart(rawData, result.purified, result.gold);

      this._notifyResult(
        result.gold,
        result.confidence,
        result.state?.state?.noise_removed_percent || 0,
        "Edge Local (Kalman + AeonJS)"
      );
    },

    _notifyResult(gold, confidence, noiseRemoved, engineLabel) {
      const goldStr =
        typeof gold === "number" ? gold.toFixed(4) : String(gold ?? "-");
      const confPct = (Number(confidence || 0) * 100).toFixed(0);
      const noisePct = Number(noiseRemoved || 0).toFixed(1);

      if (global.App && typeof global.App.showToast === "function") {
        global.App.showToast(
          `Transmutación (${engineLabel}): valor=${goldStr}, ruido -${noisePct}%, confianza ${confPct}%`,
          "success"
        );
      }

      if (global.App && typeof global.App.addSystemMessage === "function") {
        global.App.addSystemMessage(
          `⚗️ **Transmutación Completada (${engineLabel})**\n\n` +
            `• Predicción ESN (Rubedo): ${goldStr}\n` +
            `• Confianza: ${confPct}%\n` +
            `• Ruido eliminado (Kalman): ${noisePct}%`
        );
      }
    },

    async animatePhase(phase, duration) {
      const phaseInfo = this.phases[phase];
      if (!phaseInfo) return;

      const symbol = document.getElementById("alchemyPhaseSymbol");
      const name = document.getElementById("alchemyPhaseName");
      const desc = document.getElementById("alchemyPhaseDesc");

      if (symbol) symbol.textContent = phaseInfo.symbol;
      if (name) name.textContent = phaseInfo.name;
      if (desc) desc.textContent = phaseInfo.description;

      await this.sleep(duration);
    },

    sleep(ms) {
      return new Promise((resolve) => setTimeout(resolve, ms));
    },

    async fetchCloudStatus() {
      if (!global.EonApi || !global.EonApi.isOnline()) return;
      const res = await global.EonApi.request("/api/alchemy/status", {
        method: "GET",
        skipWhenOffline: true,
      });
      if (res.ok && res.data?.success && res.data.alchemy) {
        this.updateVisualization(res.data.alchemy);
      }
    },

    async transmute(rawData, useESN = false) {
      if (global.EonApi && global.EonApi.isOnline()) {
        const res = await global.EonApi.request("/api/alchemy/transmute", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ data: rawData, use_esn: useESN }),
          skipWhenOffline: true,
        });
        if (res.ok && res.data?.success) {
          this.updateVisualization(res.data.state);
          return res.data.transmutation;
        }
      }

      // Fallback local real con Kalman + ESN
      this.localEngine.nigredo(rawData);
      this.localEngine.albedo();
      const result = this.localEngine.rubedo();
      this.updateVisualization(result.state);
      this.drawSignalChart(rawData, result.purified, result.gold);
      return result;
    },
  };

  if (typeof document !== "undefined") {
    document.addEventListener("DOMContentLoaded", () => {
      if (document.getElementById("alchemyContainer")) {
        Alchemy.init();
      }
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { Alchemy, LocalAlchemicalEngine };
  }
  if (global) {
    global.Alchemy = Alchemy;
    global.LocalAlchemicalEngine = LocalAlchemicalEngine;
  }
})(typeof window !== "undefined" ? window : globalThis);
