/**
 * Proyecto Eón - AeonJS
 * Implementación JavaScript pura del núcleo ESN (Echo State Network)
 *
 * "La inteligencia no se crea, se descubre."
 *
 * Compatible con navegadores sin WASM. Soporta leaky-integrator dynamics,
 * reconfiguración en vivo de hiperparámetros y entrenamiento Ridge.
 */

class AeonCore {
  /**
   * Configuración por defecto
   */
  static DEFAULT_CONFIG = {
    reservoirSize: 32,
    inputSize: 1,
    outputSize: 1,
    sparsityFactor: 4,
    spectralRadius: 0.95,
    leakRate: 0.3,
  };

  /**
   * Crea una nueva instancia de Eón (Momento Cero)
   */
  constructor(config = {}) {
    const normalized = { ...AeonCore.DEFAULT_CONFIG, ...config };

    // Compatibilidad con callers que pasan `sparsity` (0..0.99) en vez de `sparsityFactor`
    if (
      typeof config.sparsity === "number" &&
      config.sparsity >= 0 &&
      config.sparsity < 1 &&
      config.sparsityFactor === undefined
    ) {
      normalized.sparsityFactor = Math.max(
        1,
        Math.round(1 / Math.max(0.05, 1 - config.sparsity))
      );
    }

    normalized.spectralRadius = Math.max(
      0.05,
      Math.min(1.5, Number(normalized.spectralRadius) || 0.95)
    );
    normalized.leakRate = Math.max(
      0.01,
      Math.min(1.0, Number(normalized.leakRate) || 0.3)
    );

    this.config = normalized;

    // === MOMENTO CERO ===
    this.birthTimestamp = new Date();
    this.birthHash = this._generateHash();
    this.reservoirSeed = Date.now() % 0xffffffff;

    // Inicializar RNG
    this._rngState = this.reservoirSeed || 1337;

    // Estado del reservoir
    this.state = new Float32Array(this.config.reservoirSize);

    // Matrices de pesos
    this.W_in = new Float32Array(
      this.config.reservoirSize * this.config.inputSize
    );
    this.W_out = new Float32Array(
      this.config.outputSize * this.config.reservoirSize
    );

    // Conexiones escasas del reservoir (base unitaria + escaladas por spectralRadius)
    this.sparseIndices = [];
    this.sparseBaseWeights = [];
    this.sparseWeights = [];

    // Estado de aprendizaje
    this.isTrained = false;
    this.samplesProcessed = 0;
    this.learningSessions = 0;

    // Inicializar reservoir
    this._initializeReservoir();
  }

  /**
   * Genera hash único de nacimiento
   */
  _generateHash() {
    const ua = typeof navigator !== "undefined" ? navigator.userAgent : "node";
    const data = `${Date.now()}-${Math.random()}-${ua}`;
    let hash = 2166136261;
    for (let i = 0; i < data.length; i++) {
      hash ^= data.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(16).padStart(8, "0") +
      ((hash ^ 0x5f3759df) >>> 0).toString(16).padStart(8, "0");
  }

  /**
   * Generador LCG determinista
   */
  _random() {
    this._rngState = (this._rngState * 1103515245 + 12345) & 0x7fffffff;
    return this._rngState / 0x7fffffff;
  }

  /**
   * Inicializa el reservoir aleatorio escaso
   */
  _initializeReservoir() {
    const { reservoirSize, inputSize, sparsityFactor } = this.config;

    // W_in: Pesos de entrada aleatorios [-1, 1]
    for (let i = 0; i < reservoirSize * inputSize; i++) {
      this.W_in[i] = this._random() * 2 - 1;
    }

    // W_reservoir: Conexiones escasas
    const totalConnections = reservoirSize * reservoirSize;
    const targetConnections = Math.max(
      reservoirSize,
      Math.floor(totalConnections / Math.max(1, sparsityFactor))
    );

    const usedIndices = new Set();
    for (let i = 0; i < targetConnections; i++) {
      let idx;
      let attempts = 0;
      do {
        idx = Math.floor(this._random() * totalConnections);
        attempts++;
      } while (usedIndices.has(idx) && attempts < 20);

      if (!usedIndices.has(idx)) {
        usedIndices.add(idx);
        this.sparseIndices.push(idx);
        this.sparseBaseWeights.push(this._random() * 2 - 1);
      }
    }

    this._rescaleReservoirWeights();
  }

  /**
   * Estima el radio espectral exacto del reservorio disperso usando promedio
   * geométrico de Gelfand exp(mean(log(||W v_k||))) en 24 pasos.
   */
  computeSpectralRadius(weights = this.sparseWeights) {
    const n = this.config.reservoirSize;
    if (weights.length === 0 || n === 0) return 0;

    const v = new Float64Array(n);
    const w = new Float64Array(n);
    let rState = (0x9e3779b9 ^ weights.length) >>> 0;
    let norm = 0;
    for (let i = 0; i < n; i++) {
      rState ^= (rState << 13) >>> 0;
      rState ^= rState >>> 17;
      rState ^= (rState << 5) >>> 0;
      rState = rState >>> 0;
      v[i] = rState / 2147483648.0 - 1.0;
      norm += v[i] * v[i];
    }
    norm = Math.sqrt(norm);
    if (norm < 1e-12) return 0;
    for (let i = 0; i < n; i++) v[i] /= norm;

    const warmup = 8;
    const measure = 16;
    let logSum = 0;
    let counted = 0;

    for (let iter = 0; iter < warmup + measure; iter++) {
      w.fill(0);
      for (let k = 0; k < this.sparseIndices.length; k++) {
        const idx = this.sparseIndices[k];
        const i = Math.floor(idx / n);
        const j = idx % n;
        w[i] += weights[k] * v[j];
      }
      let wNorm = 0;
      for (let i = 0; i < n; i++) wNorm += w[i] * w[i];
      wNorm = Math.sqrt(wNorm);
      if (wNorm < 1e-12) return 0;
      if (iter >= warmup) {
        logSum += Math.log(wNorm);
        counted++;
      }
      const invNorm = 1.0 / wNorm;
      for (let i = 0; i < n; i++) v[i] = w[i] * invNorm;
    }

    return counted > 0 ? Math.exp(logSum / counted) : 0;
  }

  /**
   * Escala los pesos del reservorio al radio espectral exacto (ESP)
   */
  _rescaleReservoirWeights() {
    const baseRho = this.computeSpectralRadius(this.sparseBaseWeights);
    const scale =
      baseRho > 1e-6
        ? this.config.spectralRadius / baseRho
        : this.config.spectralRadius;

    this.sparseWeights = new Array(this.sparseBaseWeights.length);
    for (let i = 0; i < this.sparseBaseWeights.length; i++) {
      this.sparseWeights[i] = this.sparseBaseWeights[i] * scale;
    }
  }

  /**
   * Actualiza dinámicamente parámetros del reservorio sin perder estado
   */
  reconfigure(params = {}) {
    let needsRescale = false;
    if (params.spectralRadius !== undefined) {
      const nextRadius = Math.max(0.05, Math.min(1.5, Number(params.spectralRadius)));
      if (!Number.isNaN(nextRadius) && nextRadius !== this.config.spectralRadius) {
        this.config.spectralRadius = nextRadius;
        needsRescale = true;
      }
    }
    if (params.leakRate !== undefined) {
      const nextLeak = Math.max(0.01, Math.min(1.0, Number(params.leakRate)));
      if (!Number.isNaN(nextLeak)) {
        this.config.leakRate = nextLeak;
      }
    }
    if (needsRescale) {
      this._rescaleReservoirWeights();
    }
  }

  /**
   * Actualiza el estado del reservoir con integración leaky-tanh
   */
  update(input) {
    const { reservoirSize, inputSize, leakRate } = this.config;
    const preActivation = new Float32Array(reservoirSize);

    // Contribución de entrada
    for (let i = 0; i < reservoirSize; i++) {
      let sum = 0;
      for (let j = 0; j < inputSize; j++) {
        sum += this.W_in[i * inputSize + j] * (input[j] || 0);
      }
      preActivation[i] = sum;
    }

    // Contribución recurrente del reservorio (escaso)
    for (let k = 0; k < this.sparseIndices.length; k++) {
      const idx = this.sparseIndices[k];
      const i = Math.floor(idx / reservoirSize);
      const j = idx % reservoirSize;
      preActivation[i] += this.sparseWeights[k] * this.state[j];
    }

    // Aplicar no-linealidad con tasa de fuga (leakRate)
    const retain = 1 - leakRate;
    for (let i = 0; i < reservoirSize; i++) {
      const nextVal = Math.tanh(preActivation[i]);
      this.state[i] = retain * this.state[i] + leakRate * nextVal;
    }

    this.samplesProcessed++;
  }

  /**
   * Genera predicción lineal de lectura
   */
  predict() {
    const { reservoirSize, outputSize } = this.config;
    const output = new Float32Array(outputSize);

    for (let o = 0; o < outputSize; o++) {
      let sum = 0;
      for (let j = 0; j < reservoirSize; j++) {
        sum += this.W_out[o * reservoirSize + j] * this.state[j];
      }
      output[o] = sum;
    }

    return output;
  }

  /**
   * Entrena la capa de lectura mediante regresión Ridge
   */
  train(inputs, targets, washout = 20) {
    if (inputs.length <= washout) {
      throw new Error("Insufficient training data");
    }

    const { reservoirSize, outputSize } = this.config;
    const trainSamples = inputs.length - washout;

    this.reset();

    const StS = Array.from({ length: reservoirSize }, () => new Float64Array(reservoirSize));
    const StY = Array.from({ length: reservoirSize }, () => new Float64Array(outputSize));

    for (let i = 0; i < reservoirSize; i++) {
      StS[i][i] = 1e-3; // Regularización Ridge SPD
    }

    for (let t = 0; t < inputs.length; t++) {
      this.update([inputs[t]]);

      if (t >= washout) {
        const target = targets[t];
        for (let i = 0; i < reservoirSize; i++) {
          const si = this.state[i];
          for (let j = i; j < reservoirSize; j++) {
            const prod = si * this.state[j];
            StS[i][j] += prod;
            if (i !== j) StS[j][i] += prod;
          }
          for (let o = 0; o < outputSize; o++) {
            StY[i][o] += si * target;
          }
        }
      }
    }

    // Factorización de Cholesky in-place (StS = L * L^T, O(N^3 / 3) sin pivoteo)
    for (let j = 0; j < reservoirSize; j++) {
      let sum = 0;
      for (let k = 0; k < j; k++) {
        sum += StS[j][k] * StS[j][k];
      }
      const diag = Math.max(StS[j][j] - sum, 1e-12);
      StS[j][j] = Math.sqrt(diag);

      for (let i = j + 1; i < reservoirSize; i++) {
        let off = 0;
        for (let k = 0; k < j; k++) {
          off += StS[i][k] * StS[j][k];
        }
        StS[i][j] = (StS[i][j] - off) / StS[j][j];
      }
    }

    // Resolver L * z = StY y L^T * w = z
    const z = new Float64Array(reservoirSize);
    const w = new Float64Array(reservoirSize);

    for (let o = 0; o < outputSize; o++) {
      for (let i = 0; i < reservoirSize; i++) {
        let sum = 0;
        for (let k = 0; k < i; k++) {
          sum += StS[i][k] * z[k];
        }
        z[i] = (StY[i][o] - sum) / StS[i][i];
      }

      for (let i = reservoirSize - 1; i >= 0; i--) {
        let sum = 0;
        for (let k = i + 1; k < reservoirSize; k++) {
          sum += StS[k][i] * w[k];
        }
        let val = (z[i] - sum) / StS[i][i];
        val = Math.max(-16, Math.min(16, val));
        w[i] = val;
        this.W_out[o * reservoirSize + i] = val;
      }
    }

    this.isTrained = true;
    this.learningSessions++;

    // Calcular MSE de verificación
    this.reset();
    let mse = 0;
    for (let t = 0; t < inputs.length; t++) {
      this.update([inputs[t]]);
      if (t >= washout) {
        const pred = this.predict();
        const diff = pred[0] - targets[t];
        mse += diff * diff;
      }
    }

    return mse / Math.max(1, trainSamples);
  }

  /**
   * Resetea estado del reservorio
   */
  reset() {
    this.state.fill(0);
  }

  get states() {
    return this.state;
  }

  /**
   * Energía media cuadrática (RMS) actual del reservorio
   */
  get energy() {
    let sumSq = 0;
    for (let i = 0; i < this.state.length; i++) {
      sumSq += this.state[i] * this.state[i];
    }
    return Math.sqrt(sumSq / Math.max(1, this.state.length));
  }

  /**
   * Edad en segundos
   */
  get ageSeconds() {
    return Math.floor((Date.now() - this.birthTimestamp.getTime()) / 1000);
  }

  /**
   * Memoria aproximada en bytes
   */
  get memoryBytes() {
    return (
      this.W_in.byteLength +
      this.W_out.byteLength +
      this.state.byteLength +
      this.sparseWeights.length * 4 +
      this.sparseIndices.length * 4
    );
  }

  /**
   * Estado serializable compatible con la UI de Eón
   */
  getStatus() {
    const memoryKb = Number((this.memoryBytes / 1024).toFixed(2));
    return {
      name: `Aeon-${this.birthHash.slice(0, 8)}`,
      birthTimestamp: this.birthTimestamp.toISOString(),
      birthHash: this.birthHash,
      age: this._formatAge(),
      ageSeconds: this.ageSeconds,
      isTrained: this.isTrained,
      samplesProcessed: this.samplesProcessed,
      total_samples_learned: this.samplesProcessed,
      learningSessions: this.learningSessions,
      reservoirSize: this.config.reservoirSize,
      memoryKB: memoryKb.toFixed(2),
      memory_kb: memoryKb,
      sparseConnections: this.sparseIndices.length,
      spectralRadius: this.config.spectralRadius,
      leakRate: this.config.leakRate,
      energy: Number(this.energy.toFixed(4)),
    };
  }

  _formatAge() {
    const s = this.ageSeconds;
    if (s < 60) return `${s}s`;
    if (s < 3600) {
      const m = Math.floor(s / 60);
      const rem = s % 60;
      return `${m}m ${rem}s`;
    }
    if (s < 86400) {
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      return `${h}h ${m}m`;
    }
    return `${(s / 86400).toFixed(1)} días`;
  }

  /**
   * Exportar a JSON
   */
  toJSON() {
    return {
      config: this.config,
      birthTimestamp: this.birthTimestamp.toISOString(),
      birthHash: this.birthHash,
      reservoirSeed: this.reservoirSeed,
      W_in: Array.from(this.W_in),
      W_out: Array.from(this.W_out),
      sparseIndices: this.sparseIndices,
      sparseBaseWeights: this.sparseBaseWeights,
      sparseWeights: this.sparseWeights,
      isTrained: this.isTrained,
      samplesProcessed: this.samplesProcessed,
      learningSessions: this.learningSessions,
    };
  }

  /**
   * Cargar desde JSON
   */
  static fromJSON(data) {
    const core = new AeonCore(data.config);
    core.birthTimestamp = new Date(data.birthTimestamp);
    core.birthHash = data.birthHash;
    core.reservoirSeed = data.reservoirSeed;
    core.W_in = new Float32Array(data.W_in);
    core.W_out = new Float32Array(data.W_out);
    core.sparseIndices = data.sparseIndices || [];
    core.sparseBaseWeights = data.sparseBaseWeights || data.sparseWeights || [];
    core.sparseWeights = data.sparseWeights || [];
    core.isTrained = Boolean(data.isTrained);
    core.samplesProcessed = data.samplesProcessed || 0;
    core.learningSessions = data.learningSessions || 0;
    return core;
  }
}

// Exportar para Node.js y navegador
if (typeof module !== "undefined" && module.exports) {
  module.exports = { AeonCore };
}
if (typeof window !== "undefined") {
  window.AeonCore = AeonCore;
  window.Aeon = AeonCore;
}
