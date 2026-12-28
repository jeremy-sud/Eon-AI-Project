/**
 * Proyecto Eón - AeonJS
 * Implementación JavaScript pura del núcleo ESN (Echo State Network)
 *
 * "La inteligencia no se crea, se descubre."
 *
 * Mejoras matemáticas (v2.5):
 * - PRNG Xorshift32 portable (alineado con libAeon C y core/xorshift.py)
 * - Calibración exacta del radio espectral mediante estimador geométrico de Gelfand
 * - Activación racional Padé [5/4] / Math.tanh monótona y acotada en [-1, 1]
 * - Integración leaky-integrator configurable (leakRate)
 * - Factorización de Cholesky in-place (A = L L^T, O(N^3 / 3)) en lugar de Gauss-Jordan
 * - Aprendizaje online streaming NLMS O(N) (`onlineTrainStep`)
 * - Guardián de estabilidad y amortiguamiento (`checkStability`, `stabilizeState`)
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
    spectralRadius: 0.9,
    leakRate: 1.0,
    ridgeLambda: 1e-4,
    weightMax: 16.0,
  };

  /**
   * Crea una nueva instancia de Eón (Momento Cero)
   */
  constructor(config = {}) {
    const normalized = { ...AeonCore.DEFAULT_CONFIG, ...config };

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
      Math.min(1.5, Number(normalized.spectralRadius) || 0.9)
    );
    normalized.leakRate = Math.max(
      0.01,
      Math.min(1.0, Number(normalized.leakRate) || 1.0)
    );

    this.config = normalized;

    // === MOMENTO CERO ===
    this.birthTimestamp = new Date();
    this.reservoirSeed =
      typeof config.seed === "number" && config.seed > 0
        ? config.seed >>> 0
        : (Date.now() >>> 0) || 1337;
    this.birthHash = this._generateHash();

    // Inicializar RNG Xorshift32 (no puede ser 0)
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

    // Conexiones escasas del reservoir (pesos base + escalados al radio espectral exacto)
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
   * Genera hash determinista compatible con LCG/Xorshift (16 bytes en hex)
   */
  _generateHash() {
    let state = (this.reservoirSeed ^ (this.birthTimestamp.getTime() >>> 0)) >>> 0;
    if (state === 0) state = 0x9e3779b9;
    let hex = "";
    for (let i = 0; i < 16; i++) {
      state ^= (state << 13) >>> 0;
      state ^= state >>> 17;
      state ^= (state << 5) >>> 0;
      state = state >>> 0;
      hex += (state & 0xff).toString(16).padStart(2, "0");
    }
    return hex;
  }

  /**
   * Generador Xorshift32 portable (período 2^32 - 1, alineado con libAeon.c)
   */
  _randomUint32() {
    let x = this._rngState >>> 0;
    if (x === 0) x = 0x9e3779b9;
    x ^= (x << 13) >>> 0;
    x ^= x >>> 17;
    x ^= (x << 5) >>> 0;
    this._rngState = x >>> 0;
    return this._rngState;
  }

  _random() {
    return this._randomUint32() / 4294967296.0;
  }

  /**
   * Estima el radio espectral de los pesos dispersos actuales usando
   * promedio geométrico de Gelfand exp(mean(log(||W v_k||))), robusto
   * ante eigenvalores dominantes complejos conjugados.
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
      v[i] = (rState / 2147483648.0) - 1.0;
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
   * Inicializa el reservoir aleatorio escaso con calibración espectral exacta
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
   * Activación racional Padé [5/4] (idéntica a libAeon.c, error máx < 0.0018,
   * estrictamente monótona y acotada en [-1, 1] para todo x en R)
   */
  _tanh(x) {
    if (x >= 3.5) return 1.0;
    if (x <= -3.5) return -1.0;
    const x2 = x * x;
    const x4 = x2 * x2;
    const res = (x * (945 + 105 * x2 + x4)) / (945 + 420 * x2 + 15 * x4);
    return Math.max(-1.0, Math.min(1.0, res));
  }

  /**
   * Actualiza el estado del reservoir con dinámica leaky-tanh
   */
  update(input) {
    const { reservoirSize, inputSize, leakRate } = this.config;
    const inVec = Array.isArray(input) || ArrayBuffer.isView(input) ? input : [input];
    const preActivation = new Float32Array(reservoirSize);

    for (let i = 0; i < reservoirSize; i++) {
      let sum = 0;
      for (let j = 0; j < inputSize; j++) {
        sum += this.W_in[i * inputSize + j] * (inVec[j] || 0);
      }
      preActivation[i] = sum;
    }

    for (let k = 0; k < this.sparseIndices.length; k++) {
      const idx = this.sparseIndices[k];
      const i = Math.floor(idx / reservoirSize);
      const j = idx % reservoirSize;
      preActivation[i] += this.sparseWeights[k] * this.state[j];
    }

    const retain = 1.0 - leakRate;
    for (let i = 0; i < reservoirSize; i++) {
      const h = this._tanh(preActivation[i]);
      this.state[i] = leakRate < 1.0 ? retain * this.state[i] + leakRate * h : h;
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
   * Entrena W_out mediante Regresión Ridge con factorización de Cholesky
   * in-place (A = L L^T, O(N^3 / 3) sin pivoteo) en doble precisión Float64.
   */
  train(inputs, targets, washout = 50) {
    if (inputs.length <= washout) {
      throw new Error("Insufficient training data");
    }

    const { reservoirSize, outputSize, ridgeLambda, weightMax } = this.config;
    const trainSamples = inputs.length - washout;

    this.reset();

    // Acumuladores en Float64 para precisión numérica máxima
    const StS = Array.from({ length: reservoirSize }, () => new Float64Array(reservoirSize));
    const StY = Array.from({ length: reservoirSize }, () => new Float64Array(outputSize));

    for (let i = 0; i < reservoirSize; i++) {
      StS[i][i] = ridgeLambda;
    }

    // Recolectar estados
    for (let t = 0; t < inputs.length; t++) {
      const inp = Array.isArray(inputs[t]) ? inputs[t] : [inputs[t]];
      this.update(inp);

      if (t >= washout) {
        const tgt = Array.isArray(targets[t]) ? targets[t] : [targets[t]];
        for (let i = 0; i < reservoirSize; i++) {
          const si = this.state[i];
          for (let j = i; j < reservoirSize; j++) {
            const prod = si * this.state[j];
            StS[i][j] += prod;
            if (i !== j) StS[j][i] += prod;
          }
          for (let o = 0; o < outputSize; o++) {
            StY[i][o] += si * (tgt[o] || 0);
          }
        }
      }
    }

    // Factorización de Cholesky in-place: StS = L * L^T (triángulo inferior)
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

    // Sustitución progresiva (L z = StY) y regresiva (L^T w = z)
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
        val = Math.max(-weightMax, Math.min(weightMax, val));
        w[i] = val;
        this.W_out[o * reservoirSize + i] = val;
      }
    }

    this.isTrained = true;
    this.learningSessions++;

    // Calcular MSE ejecutando correctamente el washout t = 0 .. inputs.length - 1
    this.reset();
    let mse = 0;

    for (let t = 0; t < inputs.length; t++) {
      const inp = Array.isArray(inputs[t]) ? inputs[t] : [inputs[t]];
      this.update(inp);
      if (t >= washout) {
        const pred = this.predict();
        const tgt = Array.isArray(targets[t]) ? targets[t] : [targets[t]];
        for (let o = 0; o < outputSize; o++) {
          const diff = pred[o] - (tgt[o] || 0);
          mse += diff * diff;
        }
      }
    }

    return mse / Math.max(1, trainSamples * outputSize);
  }

  /**
   * Actualización online continua Normalized LMS (O(N), sin matriz de covarianza)
   */
  onlineTrainStep(target, learningRate = 0.05) {
    const { reservoirSize, outputSize, weightMax } = this.config;
    const tgt = Array.isArray(target) || ArrayBuffer.isView(target) ? target : [target];
    const pred = this.predict();

    let normSq = 0;
    for (let j = 0; j < reservoirSize; j++) {
      normSq += this.state[j] * this.state[j];
    }
    const denom = normSq + 1e-4;
    let totalSqErr = 0;

    for (let o = 0; o < outputSize; o++) {
      const err = (tgt[o] || 0) - pred[o];
      totalSqErr += err * err;
      const factor = (learningRate * err) / denom;
      for (let j = 0; j < reservoirSize; j++) {
        const idx = o * reservoirSize + j;
        const updated = this.W_out[idx] + factor * this.state[j];
        this.W_out[idx] = Math.max(-weightMax, Math.min(weightMax, updated));
      }
    }

    this.isTrained = true;
    this.learningSessions++;
    return totalSqErr / Math.max(1, outputSize);
  }

  /**
   * Guardián de estabilidad: verifica finitud y porcentaje de saturación tanh
   */
  checkStability(maxSaturationRatio = 0.8) {
    const n = this.state.length;
    let saturated = 0;
    for (let i = 0; i < n; i++) {
      if (!Number.isFinite(this.state[i])) return false;
      if (Math.abs(this.state[i]) >= 0.995) saturated++;
    }
    return saturated / Math.max(1, n) <= maxSaturationRatio;
  }

  /**
   * Aplica amortiguamiento suave al estado si hay saturación
   */
  stabilizeState(dampingFactor = 0.9) {
    for (let i = 0; i < this.state.length; i++) {
      this.state[i] = this._tanh(this.state[i] * dampingFactor);
    }
  }

  /**
   * Resetea estado
   */
  reset() {
    this.state.fill(0);
  }

  get states() {
    return this.state;
  }

  get energy() {
    let sumSq = 0;
    for (let i = 0; i < this.state.length; i++) {
      sumSq += this.state[i] * this.state[i];
    }
    return Math.sqrt(sumSq / Math.max(1, this.state.length));
  }

  get ageSeconds() {
    return Math.floor((Date.now() - this.birthTimestamp.getTime()) / 1000);
  }

  get memoryBytes() {
    return (
      this.W_in.byteLength +
      this.W_out.byteLength +
      this.state.byteLength +
      this.sparseWeights.length * 4 +
      this.sparseIndices.length * 4
    );
  }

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
    if (s < 60) return `${s} segundos`;
    if (s < 3600) return `${(s / 60).toFixed(1)} minutos`;
    if (s < 86400) return `${(s / 3600).toFixed(1)} horas`;
    return `${(s / 86400).toFixed(1)} días`;
  }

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
