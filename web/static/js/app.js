/**
 * Eón Web Interface - Main Application Logic (v2.4.1)
 *
 * - Resilient cloud communication via EonApi (no SyntaxError on 502/HTML responses)
 * - Automatic Edge Local compute mode powered by AeonCore (ESN in browser)
 * - Real Senselab ID SSO (Core API v6.1.0 /api/login, /api/login/mfa, /api/me,
 *   OAuth exchange, wildcard .scisenselab.com cookies, BroadcastChannel sync)
 * - Safe DOM Markdown rendering & non-intrusive toast notifications
 */

const STORAGE_KEYS = {
  CONFIG: "eon_ai_config_v2",
  STATS: "eon_edge_stats_v2",
  MEMORY: "eon_edge_memory_v2",
  FEEDBACK: "eon_edge_feedback_v2",
};

const DEFAULT_AI_CONFIG = {
  temperature: 0.7,
  spectral_radius: 0.95,
  leak_rate: 0.1,
  top_p: 0.9,
  max_tokens: 256,
  learning_rate: 0.01,
  personality: "balanced",
  verbosity: "normal",
};

const App = {
  API_BASE: "",
  localCore: null,
  sessionStartTs: Date.now(),

  state: {
    currentView: "chat",
    connectionMode: "connecting", // 'connecting' | 'online' | 'edge-fallback'
    status: null,
    config: { ...DEFAULT_AI_CONFIG },
    stats: {},
    user: null,
    pendingMfaToken: "",
    bannerDismissed: false,
  },

  init() {
    this._isProcessing = false;
    this._lastUserMessage = "";
    this._hasLoadedCloudOnce = false;

    this.initLocalEdgeRuntime();
    this.bindEvents();
    this.initSSO();
    this.initConnectionMonitor();

    // Render saved config into controls immediately
    this.updateConfigUI(this.state.config);
    this.renderEdgeMetrics();

    this.addSystemMessage(
      "Eón AI v2.4.1 inicializado. Verificando enlace con el núcleo en la nube..."
    );

    // Tick local age / session uptime cleanly while in Status view (no network calls)
    setInterval(() => {
      if (
        document.visibilityState === "visible" &&
        this.state.currentView === "status" &&
        !this.isCloudOnline()
      ) {
        this.renderEdgeMetrics();
      }
    }, 1000);

    // Periodic stats sync ONLY when remote backend is online and tab is visible
    setInterval(() => {
      if (document.visibilityState === "visible" && this.isCloudOnline()) {
        this.loadStats();
        this.loadLearningStats();
      }
    }, 30000);
  },

  isCloudOnline() {
    return Boolean(window.EonApi && window.EonApi.isOnline());
  },

  // =========================================================================
  // LOCAL EDGE ENGINE (AeonCore + localStorage persistence)
  // =========================================================================

  initLocalEdgeRuntime() {
    // Load persisted config
    try {
      const savedCfg = localStorage.getItem(STORAGE_KEYS.CONFIG);
      if (savedCfg) {
        this.state.config = { ...DEFAULT_AI_CONFIG, ...JSON.parse(savedCfg) };
      }
    } catch (_e) {
      this.state.config = { ...DEFAULT_AI_CONFIG };
    }

    // Load persisted Edge stats
    const defaultStats = {
      total_messages: 0,
      total_images_generated: 0,
      total_files_processed: 0,
      learning_events: 0,
      consolidations: 0,
    };
    try {
      const savedStats = localStorage.getItem(STORAGE_KEYS.STATS);
      this.edgeStats = savedStats
        ? { ...defaultStats, ...JSON.parse(savedStats) }
        : defaultStats;
    } catch (_e) {
      this.edgeStats = defaultStats;
    }

    // Load persisted Edge memory
    const defaultMemory = {
      facts: [],
      users: [],
      createdAt: Date.now(),
    };
    try {
      const savedMem = localStorage.getItem(STORAGE_KEYS.MEMORY);
      this.edgeMemory = savedMem
        ? { ...defaultMemory, ...JSON.parse(savedMem) }
        : defaultMemory;
    } catch (_e) {
      this.edgeMemory = defaultMemory;
    }

    // Load persisted Edge feedback
    try {
      const savedFb = localStorage.getItem(STORAGE_KEYS.FEEDBACK);
      this.edgeFeedback = savedFb
        ? JSON.parse(savedFb)
        : { positive: 0, negative: 0 };
    } catch (_e) {
      this.edgeFeedback = { positive: 0, negative: 0 };
    }

    // Instantiate live AeonCore ESN in browser
    if (typeof AeonCore !== "undefined") {
      this.localCore = new AeonCore({
        reservoirSize: 100,
        inputSize: 1,
        outputSize: 1,
        spectralRadius: Number(this.state.config.spectral_radius) || 0.95,
        leakRate: Number(this.state.config.leak_rate) || 0.1,
        sparsityFactor: 5,
      });
    }
  },

  persistEdgeState() {
    try {
      localStorage.setItem(STORAGE_KEYS.CONFIG, JSON.stringify(this.state.config));
      localStorage.setItem(STORAGE_KEYS.STATS, JSON.stringify(this.edgeStats));
      localStorage.setItem(STORAGE_KEYS.MEMORY, JSON.stringify(this.edgeMemory));
      localStorage.setItem(STORAGE_KEYS.FEEDBACK, JSON.stringify(this.edgeFeedback));
    } catch (_e) {
      // Ignore quota errors in private mode
    }
  },

  formatDuration(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (h > 0) return `${h}h ${m}m`;
    const rem = s % 60;
    return m > 0 ? `${m}m ${rem}s` : `${rem}s`;
  },

  renderEdgeMetrics() {
    if (this.localCore) {
      const coreStatus = this.localCore.getStatus();
      this.updateStatusUI(coreStatus, "edge");
    }

    const uptimeSeconds = (Date.now() - this.sessionStartTs) / 1000;
    this.updateStatsUI(
      {
        total_messages: this.edgeStats.total_messages,
        total_images_generated: this.edgeStats.total_images_generated,
        total_files_processed: this.edgeStats.total_files_processed,
        session_uptime_formatted: this.formatDuration(uptimeSeconds),
        lm_available: false,
      },
      "edge"
    );

    const totalFb =
      (this.edgeFeedback.positive || 0) + (this.edgeFeedback.negative || 0);
    const approvalRate =
      totalFb > 0 ? this.edgeFeedback.positive / totalFb : undefined;

    this.updateLearningUI({
      learning_events: this.edgeStats.learning_events,
      memory: {
        users_known: this.edgeMemory.users.length,
        facts_learned: this.edgeMemory.facts.length,
      },
      feedback: {
        total_feedbacks: totalFb,
        positive_rate: approvalRate,
      },
      consolidation: {
        consolidation_count: this.edgeStats.consolidations,
      },
    });
  },

  // =========================================================================
  // CONNECTION MONITOR (CIRCUIT BREAKER + EXPONENTIAL BACKOFF)
  // =========================================================================

  initConnectionMonitor() {
    if (!window.EonApi) return;

    window.EonApi.subscribe((apiState) => {
      const prevMode = this.state.connectionMode;
      this.state.connectionMode = apiState.mode;
      this.updateConnectionUI(apiState);

      if (apiState.mode === "online" && prevMode !== "online") {
        this._hasLoadedCloudOnce = true;
        this.state.bannerDismissed = false;
        this.loadConfig();
        this.loadStats();
        this.loadLearningStats();
        this.showToast("Conectado al servidor Cloud de Eón AI.", "success");
      } else if (apiState.mode === "edge-fallback" && prevMode !== "edge-fallback") {
        this.renderEdgeMetrics();
      }
    });

    window.EonApi.startHealthMonitor((probeRes) => {
      if (probeRes.ok && probeRes.data?.success && probeRes.data.status) {
        this.updateStatusUI(probeRes.data.status, "cloud");
      } else if (!this.isCloudOnline()) {
        this.renderEdgeMetrics();
      }
    });
  },

  updateConnectionUI(apiState) {
    const dot = document.getElementById("connDot");
    const label = document.getElementById("connLabel");
    const banner = document.getElementById("cloudOfflineBanner");
    const bannerDetail = document.getElementById("cloudOfflineDetail");
    const statusBadge = document.getElementById("systemModeBadge");
    const statusIcon = document.getElementById("systemStatusIcon");

    if (apiState.mode === "online") {
      if (dot) dot.className = "conn-dot online";
      if (label) label.textContent = "Backend Cloud activo";
      if (banner) banner.style.display = "none";
      if (statusBadge) {
        statusBadge.textContent = "Cloud API";
        statusBadge.className = "mode-pill cloud";
      }
      if (statusIcon) {
        statusIcon.className = "fa-solid fa-circle-check text-success";
      }
    } else if (apiState.mode === "edge-fallback") {
      if (dot) dot.className = "conn-dot edge";
      if (label) label.textContent = "Edge Local (AeonJS)";
      if (banner && !this.state.bannerDismissed) {
        banner.style.display = "flex";
      }
      if (bannerDetail) {
        const codeTxt = apiState.lastStatusCode
          ? `HTTP ${apiState.lastStatusCode}`
          : "sin respuesta";
        bannerDetail.textContent =
          `Servidor remoto no disponible (${codeTxt}). Operando con el núcleo local AeonJS en tu navegador.`;
      }
      if (statusBadge) {
        statusBadge.textContent = "Edge Local (AeonJS)";
        statusBadge.className = "mode-pill edge";
      }
      if (statusIcon) {
        statusIcon.className = "fa-solid fa-microchip text-accent";
      }
    } else {
      if (dot) dot.className = "conn-dot connecting";
      if (label) label.textContent = "Conectando...";
    }
  },

  async retryCloudConnection() {
    if (!window.EonApi) return;
    const btns = [
      document.getElementById("reconnectBtn"),
      document.getElementById("bannerRetryBtn"),
    ].filter(Boolean);

    btns.forEach((b) => {
      b.disabled = true;
      b.classList.add("spinning");
    });

    const res = await window.EonApi.reconnectNow();

    btns.forEach((b) => {
      b.disabled = false;
      b.classList.remove("spinning");
    });

    if (res.ok) {
      this.showToast("Conexión restablecida con el backend remoto.", "success");
    } else {
      this.showToast(
        "El servidor remoto sigue sin responder. Continuando en modo Edge Local.",
        "info"
      );
    }
  },

  // =========================================================================
  // EVENT BINDINGS
  // =========================================================================

  bindEvents() {
    // Navigation
    document.querySelectorAll(".nav-item").forEach((item) => {
      item.addEventListener("click", (e) => {
        const view = e.currentTarget.dataset.view;
        if (view) this.switchView(view);
        this.closeMobileSidebar();
      });
    });

    // Logo clicks to chat
    const logo = document.querySelector(".logo-text");
    if (logo) {
      logo.addEventListener("click", () => {
        this.switchView("chat");
        this.closeMobileSidebar();
      });
    }

    // Mobile Menu Toggle bindings
    const mobileMenuBtn = document.getElementById("mobileMenuBtn");
    const sidebarCloseBtn = document.getElementById("sidebarCloseBtn");
    const sidebar = document.querySelector(".sidebar");
    const backdrop = document.getElementById("sidebarBackdrop");

    if (sidebar && backdrop) {
      if (mobileMenuBtn) {
        mobileMenuBtn.addEventListener("click", () => {
          sidebar.classList.toggle("open");
          backdrop.classList.toggle("active");
        });
      }

      if (sidebarCloseBtn) {
        sidebarCloseBtn.addEventListener("click", () => this.closeMobileSidebar());
      }

      backdrop.addEventListener("click", () => this.closeMobileSidebar());

      let touchStartX = 0;
      sidebar.addEventListener(
        "touchstart",
        (e) => {
          touchStartX = e.changedTouches[0].screenX;
        },
        { passive: true }
      );
      sidebar.addEventListener(
        "touchend",
        (e) => {
          if (touchStartX - e.changedTouches[0].screenX > 50) {
            this.closeMobileSidebar();
          }
        },
        { passive: true }
      );
    }

    const mobileProfileBtn = document.getElementById("mobileProfileBtn");
    if (mobileProfileBtn) {
      mobileProfileBtn.addEventListener("click", () => this.switchView("profile"));
    }

    const sidebarGuestCard = document.getElementById("sidebarGuestCard");
    if (sidebarGuestCard) {
      sidebarGuestCard.addEventListener("click", () => {
        this.switchView("profile");
        this.closeMobileSidebar();
      });
    }

    const ecoGoProfileBtn = document.getElementById("ecoGoProfileBtn");
    if (ecoGoProfileBtn) {
      ecoGoProfileBtn.addEventListener("click", () => this.switchView("profile"));
    }

    // Reconnect & banner controls
    const reconnectBtn = document.getElementById("reconnectBtn");
    if (reconnectBtn) {
      reconnectBtn.addEventListener("click", () => this.retryCloudConnection());
    }
    const bannerRetryBtn = document.getElementById("bannerRetryBtn");
    if (bannerRetryBtn) {
      bannerRetryBtn.addEventListener("click", () => this.retryCloudConnection());
    }
    const bannerDismissBtn = document.getElementById("bannerDismissBtn");
    if (bannerDismissBtn) {
      bannerDismissBtn.addEventListener("click", () => {
        this.state.bannerDismissed = true;
        const banner = document.getElementById("cloudOfflineBanner");
        if (banner) banner.style.display = "none";
      });
    }

    // Chat input
    const chatInput = document.getElementById("chatInput");
    const charCounter = document.getElementById("charCounter");

    if (chatInput) {
      chatInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          this.sendMessage();
        }
      });

      chatInput.addEventListener("input", () => {
        chatInput.style.height = "auto";
        chatInput.style.height = Math.min(chatInput.scrollHeight, 150) + "px";

        const len = chatInput.value.length;
        if (charCounter) {
          charCounter.textContent = `${len} / 2000`;
          charCounter.className =
            "char-counter" +
            (len > 0 ? " visible" : "") +
            (len > 1800 ? " danger" : len > 1500 ? " warn" : "");
        }
      });
    }

    // Scroll-to-bottom button
    const chatContainer = document.getElementById("chatContainer");
    const scrollBtn = document.getElementById("scrollToBottomBtn");
    if (chatContainer && scrollBtn) {
      chatContainer.addEventListener("scroll", () => {
        const isNearBottom =
          chatContainer.scrollHeight -
            chatContainer.scrollTop -
            chatContainer.clientHeight <
          80;
        scrollBtn.style.display = isNearBottom ? "none" : "flex";
      });
      scrollBtn.addEventListener("click", () => {
        chatContainer.scrollTo({
          top: chatContainer.scrollHeight,
          behavior: "smooth",
        });
      });
    }

    const sendBtn = document.getElementById("sendBtn");
    if (sendBtn) sendBtn.addEventListener("click", () => this.sendMessage());

    const imageBtn = document.getElementById("imageBtn");
    if (imageBtn) imageBtn.addEventListener("click", () => this.promptForImage());

    const uploadBtn = document.getElementById("uploadBtn");
    if (uploadBtn) uploadBtn.addEventListener("click", () => this.handleUpload());

    const clearHistoryBtn = document.getElementById("clearHistoryBtn");
    if (clearHistoryBtn) {
      clearHistoryBtn.addEventListener("click", () => this.clearHistory());
    }

    const forceConsolidateBtn = document.getElementById("forceConsolidateBtn");
    if (forceConsolidateBtn) {
      forceConsolidateBtn.addEventListener("click", () =>
        this.forceConsolidation()
      );
    }

    const viewMemoryBtn = document.getElementById("viewMemoryBtn");
    if (viewMemoryBtn) {
      viewMemoryBtn.addEventListener("click", () => this.viewMemory());
    }

    // Dream controls
    const btnGrid = document.getElementById("btnGrid");
    if (btnGrid) {
      btnGrid.addEventListener("click", () => window.setDreamMode("grid"));
    }
    const btnPath = document.getElementById("btnPath");
    if (btnPath) {
      btnPath.addEventListener("click", () => window.setDreamMode("path"));
    }
    const btnPulse = document.getElementById("btnPulse");
    if (btnPulse) {
      btnPulse.addEventListener("click", () => window.togglePulse());
    }

    // Config range sliders
    ["temp", "radius", "leak", "topp", "tokens", "lr"].forEach((key) => {
      const input = document.getElementById(`cfg-${key}`);
      const valEl = document.getElementById(`val-${key}`);
      if (input && valEl) {
        input.addEventListener("input", (e) => {
          valEl.textContent = e.target.value;
          if (key === "radius" || key === "leak") {
            this.applyReservoirParamsLive();
          }
        });
      }
    });

    const saveBtn = document.getElementById("saveConfigBtn");
    if (saveBtn) saveBtn.addEventListener("click", () => this.saveConfig());

    const personalitySelect = document.getElementById("cfg-personality");
    if (personalitySelect) {
      personalitySelect.addEventListener("change", () => this.savePersonality());
    }
    const verbositySelect = document.getElementById("cfg-verbosity");
    if (verbositySelect) {
      verbositySelect.addEventListener("change", () => this.savePersonality());
    }

    // Password toggle on Senselab ID form
    const togglePwdBtn = document.getElementById("ssoTogglePassword");
    const pwdInput = document.getElementById("sso-password");
    if (togglePwdBtn && pwdInput) {
      togglePwdBtn.addEventListener("click", () => {
        const isPassword = pwdInput.type === "password";
        pwdInput.type = isPassword ? "text" : "password";
        const icon = togglePwdBtn.querySelector("i");
        if (icon) {
          icon.className = isPassword
            ? "fa-regular fa-eye-slash"
            : "fa-regular fa-eye";
        }
        togglePwdBtn.setAttribute(
          "aria-label",
          isPassword ? "Ocultar contraseña" : "Mostrar contraseña"
        );
      });
    }
  },

  closeMobileSidebar() {
    const sidebar = document.querySelector(".sidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    if (sidebar) sidebar.classList.remove("open");
    if (backdrop) backdrop.classList.remove("active");
  },

  applyReservoirParamsLive() {
    const radiusEl = document.getElementById("cfg-radius");
    const leakEl = document.getElementById("cfg-leak");
    const params = {
      spectralRadius: radiusEl ? parseFloat(radiusEl.value) : 0.95,
      leakRate: leakEl ? parseFloat(leakEl.value) : 0.1,
    };
    if (this.localCore) {
      this.localCore.reconfigure(params);
    }
    if (typeof window.updateDreamConfig === "function") {
      window.updateDreamConfig(params);
    }
  },

  // =========================================================================
  // VIEW NAVIGATION
  // =========================================================================

  switchView(viewName) {
    document
      .querySelectorAll(".nav-item")
      .forEach((el) => el.classList.remove("active"));
    const activeNav = document.querySelector(`.nav-item[data-view="${viewName}"]`);
    if (activeNav) activeNav.classList.add("active");

    [
      "chatView",
      "dreamView",
      "statusView",
      "ecosystemView",
      "genesisView",
      "helpView",
      "profileView",
    ].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.style.display = "none";
    });

    this.state.currentView = viewName;

    const viewEl = document.getElementById(viewName + "View");
    if (viewEl) {
      viewEl.style.display = viewName === "chat" ? "flex" : "block";
    }

    if (viewName === "dream") {
      if (!window.dreamInitialized && typeof window.initDream === "function") {
        window.initDream();
        window.dreamInitialized = true;
        this.applyReservoirParamsLive();
      } else if (typeof window.resizeDream === "function") {
        window.resizeDream();
      }
    }

    if (viewName === "status") {
      if (this.isCloudOnline()) {
        this.loadStats();
        this.loadLearningStats();
      } else {
        this.renderEdgeMetrics();
      }
    }
  },

  // =========================================================================
  // CONFIG & PERSONALITY
  // =========================================================================

  async loadConfig() {
    if (!this.isCloudOnline()) return;
    const res = await window.EonApi.request("/api/config", {
      method: "GET",
      skipWhenOffline: true,
    });
    if (res.ok && res.data?.success && res.data.config) {
      this.state.config = { ...this.state.config, ...res.data.config };
      this.updateConfigUI(this.state.config);
      this.persistEdgeState();
    }
  },

  updateConfigUI(config) {
    const map = [
      ["temperature", "cfg-temp", "val-temp"],
      ["spectral_radius", "cfg-radius", "val-radius"],
      ["leak_rate", "cfg-leak", "val-leak"],
      ["top_p", "cfg-topp", "val-topp"],
      ["max_tokens", "cfg-tokens", "val-tokens"],
      ["learning_rate", "cfg-lr", "val-lr"],
    ];

    map.forEach(([key, inputId, valId]) => {
      if (config[key] !== undefined) {
        const input = document.getElementById(inputId);
        const val = document.getElementById(valId);
        if (input) input.value = config[key];
        if (val) val.textContent = config[key];
      }
    });

    const personalityEl = document.getElementById("cfg-personality");
    if (personalityEl && config.personality) {
      personalityEl.value = config.personality;
    }
    const verbosityEl = document.getElementById("cfg-verbosity");
    if (verbosityEl && config.verbosity) {
      verbosityEl.value = config.verbosity;
    }

    this.applyReservoirParamsLive();
  },

  async saveConfig() {
    const config = {
      temperature: parseFloat(document.getElementById("cfg-temp").value),
      spectral_radius: parseFloat(document.getElementById("cfg-radius").value),
      leak_rate: parseFloat(document.getElementById("cfg-leak").value),
      top_p: parseFloat(document.getElementById("cfg-topp").value),
      max_tokens: parseInt(document.getElementById("cfg-tokens").value, 10),
      learning_rate: parseFloat(document.getElementById("cfg-lr").value),
    };

    this.state.config = { ...this.state.config, ...config };
    this.persistEdgeState();
    this.applyReservoirParamsLive();

    if (this.isCloudOnline()) {
      const res = await window.EonApi.request("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(config),
        skipWhenOffline: true,
      });
      if (res.ok && res.data?.success) {
        this.showToast("Configuración guardada y sincronizada con la nube.", "success");
        return;
      }
    }

    this.showToast(
      "Configuración aplicada al núcleo Edge local (AeonJS).",
      "info"
    );
  },

  async savePersonality() {
    const personalitySelect = document.getElementById("cfg-personality");
    const verbositySelect = document.getElementById("cfg-verbosity");
    if (!personalitySelect) return;

    const payload = {
      personality: personalitySelect.value,
      verbosity: verbositySelect ? verbositySelect.value : "normal",
    };

    this.state.config = { ...this.state.config, ...payload };
    this.persistEdgeState();

    if (this.isCloudOnline()) {
      const res = await window.EonApi.request("/api/personality", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        skipWhenOffline: true,
      });
      if (res.ok && res.data?.success) {
        this.showToast(
          `Personalidad actualizada: ${res.data.personality} (${res.data.verbosity || payload.verbosity}).`,
          "success"
        );
        return;
      }
    }

    this.showToast(
      `Personalidad guardada localmente: ${payload.personality}.`,
      "info"
    );
  },

  // =========================================================================
  // STATUS, STATS & LEARNING METRICS
  // =========================================================================

  updateStatusUI(status, source = "cloud") {
    this.state.status = status;

    const nameEl = document.getElementById("statusName");
    const ageEl = document.getElementById("statusAge");
    const memEl = document.getElementById("statusMemory");
    const samplesEl = document.getElementById("statusSamples");

    if (nameEl) {
      nameEl.textContent =
        source === "edge" ? `${status.name} (Edge)` : status.name || "Eón";
    }
    if (ageEl) ageEl.textContent = status.age || "0s";
    if (memEl) {
      const kb = Number(status.memory_kb ?? status.memoryKB ?? 0);
      memEl.textContent = `${kb.toFixed(2)} KB`;
    }
    if (samplesEl) {
      samplesEl.textContent =
        status.total_samples_learned ?? status.samplesProcessed ?? 0;
    }
  },

  async loadStats() {
    if (!this.isCloudOnline()) {
      this.renderEdgeMetrics();
      return;
    }
    const res = await window.EonApi.request("/api/stats", {
      method: "GET",
      skipWhenOffline: true,
    });
    if (res.ok && res.data?.success && res.data.stats) {
      this.state.stats = res.data.stats;
      this.updateStatsUI(res.data.stats, "cloud");
    }
  },

  updateStatsUI(stats, source = "cloud") {
    const set = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    set("statMessages", stats.total_messages || 0);
    set("statImages", stats.total_images_generated || 0);
    set("statFiles", stats.total_files_processed || 0);
    set("statUptime", stats.session_uptime_formatted || "0h 0m");

    const lmStatusEl = document.getElementById("statLmStatus");
    if (lmStatusEl) {
      if (source === "edge") {
        lmStatusEl.textContent = "Edge ESN (Local)";
        lmStatusEl.style.color = "var(--accent)";
      } else {
        lmStatusEl.textContent = stats.lm_available ? "TinyLMv2 Activo" : "Inactivo";
        lmStatusEl.style.color = stats.lm_available
          ? "var(--success)"
          : "var(--text-secondary)";
      }
    }
  },

  async loadLearningStats() {
    if (!this.isCloudOnline()) {
      this.renderEdgeMetrics();
      return;
    }
    const res = await window.EonApi.request("/api/learning-stats", {
      method: "GET",
      skipWhenOffline: true,
    });
    if (res.ok && res.data?.success && res.data.learning) {
      this.updateLearningUI(res.data.learning);
    }
  },

  updateLearningUI(learn) {
    const el = (id) => document.getElementById(id);
    if (el("learnEvents")) el("learnEvents").textContent = learn.learning_events || 0;
    if (el("learnUsers")) el("learnUsers").textContent = learn.memory?.users_known || 0;
    if (el("learnFacts")) el("learnFacts").textContent = learn.memory?.facts_learned || 0;
    if (el("learnFeedback")) {
      el("learnFeedback").textContent = learn.feedback?.total_feedbacks || 0;
    }
    if (el("learnApproval")) {
      const approval = learn.feedback?.positive_rate;
      el("learnApproval").textContent =
        approval !== undefined ? `${(approval * 100).toFixed(0)}%` : "-%";
    }
    if (el("learnConsolidations")) {
      el("learnConsolidations").textContent =
        learn.consolidation?.consolidation_count || 0;
    }
  },

  // =========================================================================
  // CHAT, SAFE MARKDOWN & EDGE COMPUTATION
  // =========================================================================

  sendMessage() {
    if (this._isProcessing) return;
    const input = document.getElementById("chatInput");
    const text = input ? input.value.trim() : "";
    if (!text) return;

    this.addMessage(text, "user");
    input.value = "";
    input.style.height = "auto";

    const charCounter = document.getElementById("charCounter");
    if (charCounter) {
      charCounter.textContent = "0 / 2000";
      charCounter.className = "char-counter";
    }

    this.processMessage(text);
  },

  async processMessage(text) {
    if (this.detectImageRequest(text)) {
      const prompt =
        text
          .replace(
            /^(crea|genera|dibuja|haz|dame|quiero)\s*(una?\s*)?(imagen|foto|dibujo|arte|ilustraci[oó]n)?\s*(de\s*)?/i,
            ""
          )
          .trim() || text;
      await this.generateImage(prompt);
      return;
    }

    this._lastUserMessage = text;
    this._isProcessing = true;

    const sendBtn = document.getElementById("sendBtn");
    const typingIndicator = document.getElementById("typingIndicator");
    if (sendBtn) sendBtn.disabled = true;
    if (typingIndicator) typingIndicator.style.display = "flex";

    try {
      if (this.isCloudOnline()) {
        const res = await window.EonApi.request("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text }),
          skipWhenOffline: true,
        });

        if (res.ok && res.data?.success) {
          if (typingIndicator) typingIndicator.style.display = "none";
          this.addMessage(res.data.reply, "ai", true);
          if (res.data.learned) this.loadLearningStats();
          return;
        }
      }

      // Edge Local Processing using real AeonCore ESN + deterministic analyzers
      await new Promise((r) => setTimeout(r, 220));
      const edgeReply = this.computeEdgeReply(text);
      if (typingIndicator) typingIndicator.style.display = "none";
      this.addMessage(edgeReply, "ai", true, "EÓN · EDGE LOCAL");
    } finally {
      this._isProcessing = false;
      if (sendBtn) sendBtn.disabled = false;
      if (typingIndicator) typingIndicator.style.display = "none";
    }
  },

  computeEdgeReply(message) {
    // 1. Feed text signal into live browser AeonCore reservoir
    let reservoirEnergy = 0;
    if (this.localCore) {
      const chars = message.slice(0, 64);
      for (let i = 0; i < chars.length; i++) {
        this.localCore.update([(chars.charCodeAt(i) % 256) / 128 - 1]);
      }
      reservoirEnergy = this.localCore.energy;
    }

    this.edgeStats.total_messages += 1;
    this.edgeStats.learning_events += 1;

    const lower = message.toLowerCase().trim();

    // 2. Detect name introduction
    const nameMatch = lower.match(/(?:me llamo|mi nombre es)\s+([a-záéíóúñ]+)/i);
    if (nameMatch) {
      const name =
        nameMatch[1].charAt(0).toUpperCase() + nameMatch[1].slice(1).toLowerCase();
      if (!this.edgeMemory.users.some((u) => u.name === name)) {
        this.edgeMemory.users.push({ name, interaction_count: 1 });
      }
      this.persistEdgeState();
      this.renderEdgeMetrics();
      return `¡Mucho gusto, **${name}**! He registrado tu nombre en mi memoria Edge local. (Energía ESN: ${(reservoirEnergy * 100).toFixed(1)}%)`;
    }

    // 3. Store personal fact
    const factMatch = message.match(
      /mi\s+([\wáéíóúñ\s]{2,24}?)\s+favorit[oa]\s+es\s+(?:el\s+|la\s+)?(.+)/i
    );
    if (factMatch) {
      const key = factMatch[1].trim().toLowerCase();
      const val = factMatch[2].trim().replace(/\.$/, "");
      this.edgeMemory.facts.push({
        key,
        fact: `Tu ${key} favorito es ${val}`,
        confidence: 0.95,
        timestamp: Date.now(),
      });
      this.persistEdgeState();
      this.renderEdgeMetrics();
      return `Anotado en memoria local: tu **${key}** favorito es **${val}**.`;
    }

    // 4. Recall personal fact
    if (/(cu[aá]l es mi|recuerdas mi|qu[eé] te dije)/i.test(lower)) {
      const latest = this.edgeMemory.facts[this.edgeMemory.facts.length - 1];
      this.persistEdgeState();
      this.renderEdgeMetrics();
      if (latest) {
        return `Según mi memoria Edge local: **${latest.fact}**.`;
      }
      return "Aún no tengo hechos personales guardados en la memoria local. Cuéntame algo como 'mi color favorito es azul'.";
    }

    // 5. Safe arithmetic calculation (no eval)
    const mathMatch = message.match(
      /(-?\d+(?:\.\d+)?)\s*([\+\-\*\/×÷])\s*(-?\d+(?:\.\d+)?)/
    );
    if (mathMatch) {
      const a = parseFloat(mathMatch[1]);
      const op = mathMatch[2].replace("×", "*").replace("÷", "/");
      const b = parseFloat(mathMatch[3]);
      this.persistEdgeState();
      this.renderEdgeMetrics();
      if (op === "/" && b === 0) {
        return "División por cero detectada: indefinida en el reservorio.";
      }
      const res =
        op === "+" ? a + b : op === "-" ? a - b : op === "*" ? a * b : a / b;
      const formatted = Number.isInteger(res) ? res : Number(res.toFixed(4));
      return `Resultado de \`${a} ${op} ${b}\` = **${formatted}**.`;
    }

    // 6. Sequence prediction (3+ comma-separated numbers)
    if (message.includes(",")) {
      const nums = (message.match(/-?\d+(?:\.\d+)?/g) || []).map(Number);
      if (nums.length >= 3) {
        const diffs = nums.slice(1).map((n, i) => n - nums[i]);
        const sameDiff = diffs.every((d) => Math.abs(d - diffs[0]) < 1e-6);
        this.persistEdgeState();
        this.renderEdgeMetrics();
        if (sameDiff) {
          return `Progresión aritmética (Δ = ${diffs[0]}). Siguiente valor estimado: **${nums[nums.length - 1] + diffs[0]}**.`;
        }
        if (nums.every((n) => n !== 0)) {
          const ratios = nums.slice(1).map((n, i) => n / nums[i]);
          if (ratios.every((r) => Math.abs(r - ratios[0]) < 1e-4)) {
            const next = nums[nums.length - 1] * ratios[0];
            return `Progresión geométrica (r = ${Number(ratios[0].toFixed(3))}). Siguiente valor: **${Number(next.toFixed(3))}**.`;
          }
        }
        let isFib = true;
        for (let i = 2; i < nums.length; i++) {
          if (Math.abs(nums[i] - (nums[i - 1] + nums[i - 2])) > 1e-6) {
            isFib = false;
            break;
          }
        }
        if (isFib) {
          return `Secuencia tipo Fibonacci. Siguiente valor: **${nums[nums.length - 1] + nums[nums.length - 2]}**.`;
        }
      }
    }

    this.persistEdgeState();
    this.renderEdgeMetrics();

    // 7. Contextual architecture / greeting replies
    if (/^(hola|buenas|saludos|hey|hi)\b/i.test(lower)) {
      return (
        `¡Hola! Estoy operando en **Modo Edge Local (AeonJS)** directamente en tu navegador ` +
        `(reservorio de ${this.localCore?.config.reservoirSize || 100} neuronas, energía ${(reservoirEnergy * 100).toFixed(1)}%). ` +
        `Puedo resolver cálculos, analizar secuencias, generar arte neuronal procedural, ejecutar el filtro Kalman (Alquimia) o visualizar el reservorio en **Eón Dream**.`
      );
    }

    if (/(esn|reservorio|cholesky|cayley|oja|arquitectura|qu[eé] eres)/i.test(lower)) {
      return (
        `Soy **Eón AI v2.4.1**, un sistema de Inteligencia Emergente basado en **Echo State Networks (ESN)** ` +
        `diseñado por SenseLab para operar en microcontroladores con solo **1.3 KB de RAM**. ` +
        `Incluye solucionador analítico **Cholesky LLᵀ**, reservorios ortogonales de **Cayley**, plasticidad normalizada de **Oja** y protocolo de sincronización **1-Bit**.`
      );
    }

    if (/(ayuda|help|comandos|qu[eé] puedes hacer)/i.test(lower)) {
      return (
        `En **Modo Edge Local** puedes:\n` +
        `• Resolver operaciones matemáticas (ej. \`48 * 12\`)\n` +
        `• Predecir secuencias numéricas (ej. \`4, 8, 16, 32\`)\n` +
        `• Generar arte neuronal procedural desde tu reservorio (botón 🖼️ o escribe \`genera una imagen de aurora\`)\n` +
        `• Guardar hechos en memoria local (\`mi color favorito es cian\`)\n` +
        `• Ejecutar **Transmutación Alquímica (Kalman + ESN)** y ajustar hiperparámetros en **Estado & Config**`
      );
    }

    return (
      `Mensaje procesado por el reservorio **AeonJS** (energía RMS: **${(reservoirEnergy * 100).toFixed(1)}%**, ` +
      `muestras: **${this.localCore?.samplesProcessed || 0}**).\n\n` +
      `El servidor Cloud TinyLMv2 (\`api.eon.scisenselab.com\`) no responde en este momento, ` +
      `pero puedes usar cálculos, secuencias, arte neuronal procedural, Eón Dream y Transmutación Alquímica en modo Edge local.`
    );
  },

  /**
   * Renders basic Markdown (**bold**, `code`, newlines) into safe DOM nodes without innerHTML.
   */
  renderSafeFormattedText(container, text) {
    const lines = String(text || "").split("\n");
    lines.forEach((line, lineIdx) => {
      if (lineIdx > 0) container.appendChild(document.createElement("br"));

      const tokenRegex = /(\*\*[^*]+\*\*|`[^`]+`)/g;
      let lastIndex = 0;
      let match;

      while ((match = tokenRegex.exec(line)) !== null) {
        if (match.index > lastIndex) {
          container.appendChild(
            document.createTextNode(line.slice(lastIndex, match.index))
          );
        }
        const token = match[0];
        if (token.startsWith("**")) {
          const strong = document.createElement("strong");
          strong.textContent = token.slice(2, -2);
          container.appendChild(strong);
        } else if (token.startsWith("`")) {
          const code = document.createElement("code");
          code.className = "inline-code";
          code.textContent = token.slice(1, -1);
          container.appendChild(code);
        }
        lastIndex = tokenRegex.lastIndex;
      }

      if (lastIndex < line.length) {
        container.appendChild(document.createTextNode(line.slice(lastIndex)));
      }
    });
  },

  addMessage(text, type, showFeedback = false, customLabel = null) {
    const container =
      document.getElementById("chatContainer") ||
      document.querySelector(".chat-container");
    if (!container) return;

    const msgDiv = document.createElement("div");
    msgDiv.className = `message ${type}`;

    const header = document.createElement("div");
    header.className = "message-header";
    header.textContent = customLabel || (type === "user" ? "USUARIO" : "EÓN");

    const content = document.createElement("div");
    content.className = "message-body";
    this.renderSafeFormattedText(content, text);

    const timeEl = document.createElement("span");
    timeEl.className = "message-time";
    timeEl.textContent = new Date().toLocaleTimeString("es-CR", {
      hour: "2-digit",
      minute: "2-digit",
    });

    msgDiv.appendChild(header);
    msgDiv.appendChild(content);
    msgDiv.appendChild(timeEl);

    if (type === "ai" && showFeedback) {
      const feedbackDiv = document.createElement("div");
      feedbackDiv.className = "message-feedback";

      const thumbsUp = document.createElement("button");
      thumbsUp.type = "button";
      thumbsUp.className = "feedback-btn";
      thumbsUp.textContent = "👍";
      thumbsUp.title = "Buena respuesta";
      thumbsUp.onclick = () => this.sendFeedback(text, true, feedbackDiv);

      const thumbsDown = document.createElement("button");
      thumbsDown.type = "button";
      thumbsDown.className = "feedback-btn";
      thumbsDown.textContent = "👎";
      thumbsDown.title = "Respuesta mejorable";
      thumbsDown.onclick = () => this.sendFeedback(text, false, feedbackDiv);

      feedbackDiv.appendChild(thumbsUp);
      feedbackDiv.appendChild(thumbsDown);
      msgDiv.appendChild(feedbackDiv);
    }

    container.appendChild(msgDiv);

    const isNearBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight < 140;
    if (isNearBottom) {
      container.scrollTo({ top: container.scrollHeight, behavior: "smooth" });
    }
  },

  async sendFeedback(botResponse, isPositive, feedbackDiv) {
    if (this.isCloudOnline()) {
      const res = await window.EonApi.request("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_message: this._lastUserMessage || "",
          bot_response: botResponse,
          is_positive: isPositive,
        }),
        skipWhenOffline: true,
      });
      if (res.ok && res.data?.success) {
        feedbackDiv.innerHTML = `<span class="feedback-ack">${isPositive ? "✓ ¡Gracias!" : "✓ Anotado"}</span>`;
        this.loadLearningStats();
        return;
      }
    }

    // Local Edge feedback recording
    if (isPositive) this.edgeFeedback.positive += 1;
    else this.edgeFeedback.negative += 1;
    this.persistEdgeState();
    this.renderEdgeMetrics();
    feedbackDiv.innerHTML = `<span class="feedback-ack">${isPositive ? "✓ Guardado (Edge)" : "✓ Anotado (Edge)"}</span>`;
  },

  addSystemMessage(text) {
    this.addMessage(text, "ai", false, "SISTEMA");
  },

  // =========================================================================
  // GENERATIVE NEURAL ART (CLOUD + LOCAL PROCEDURAL CANVAS ENGINE)
  // =========================================================================

  promptForImage() {
    const input = document.getElementById("chatInput");
    const currentText = input ? input.value.trim() : "";
    if (currentText) {
      this.generateImage(currentText);
      input.value = "";
      input.style.height = "auto";
    } else if (input) {
      input.placeholder = "Describe el arte neuronal que quieres generar...";
      input.focus();
      this.showToast("Escribe una descripción en el chat y pulsa 🎨 o Enter.", "info");
    }
  },

  async generateImage(prompt) {
    this.addMessage(`Genera una imagen: ${prompt}`, "user");

    if (this.isCloudOnline()) {
      const res = await window.EonApi.request("/api/generate-image", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt, size: 256 }),
        skipWhenOffline: true,
        timeoutMs: 20000,
      });

      if (res.ok && res.data?.success && res.data.image) {
        this.addImageMessage(res.data.image, res.data.message || `Arte: ${prompt}`);
        this.loadStats();
        return;
      }
    }

    // Real procedural Canvas neural art driven by local AeonCore activations
    const dataUrl = this.renderLocalNeuralArt(prompt, 320);
    this.edgeStats.total_images_generated += 1;
    this.persistEdgeState();
    this.renderEdgeMetrics();
    this.addImageMessage(
      dataUrl,
      `Arte neuronal procedural generado en Edge Local (${this.localCore?.getStatus().name || "AeonJS"}) · "${prompt}"`
    );
  },

  renderLocalNeuralArt(prompt, size = 320) {
    const canvas = document.createElement("canvas");
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext("2d");

    // Seed from prompt + timestamp
    let seed = Date.now() & 0xffff;
    for (let i = 0; i < prompt.length; i++) {
      seed = (seed * 31 + prompt.charCodeAt(i)) >>> 0;
      if (this.localCore) {
        this.localCore.update([(prompt.charCodeAt(i) % 128) / 64 - 1]);
      }
    }

    const lower = prompt.toLowerCase();
    let palette = ["#337cfc", "#22d3ee", "#8b5cf6", "#ec4899"];
    if (/fuego|fire|lava|sol|sunset|atardecer/.test(lower)) {
      palette = ["#f97316", "#ef4444", "#fbbf24", "#fb7185"];
    } else if (/bosque|forest|naturaleza|verde|selva/.test(lower)) {
      palette = ["#10b981", "#22c55e", "#14b8a6", "#a3e635"];
    } else if (/mar|ocean|agua|hielo|ice/.test(lower)) {
      palette = ["#0ea5e9", "#22d3ee", "#38bdf8", "#818cf8"];
    } else if (/aurora|galaxia|cosmos|espacio|noche/.test(lower)) {
      palette = ["#10b981", "#38bdf8", "#8b5cf6", "#e879f9"];
    }

    // Deep dark gradient background
    const bg = ctx.createRadialGradient(
      size * 0.5,
      size * 0.5,
      size * 0.05,
      size * 0.5,
      size * 0.5,
      size * 0.72
    );
    bg.addColorStop(0, "#101935");
    bg.addColorStop(1, "#060914");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, size, size);

    const states = this.localCore ? this.localCore.states : new Float32Array(100);
    const nodes = [];

    for (let i = 0; i < 42; i++) {
      const s1 = states[i % states.length] || Math.sin(seed + i);
      const s2 = states[(i * 7 + 3) % states.length] || Math.cos(seed + i * 1.7);
      const x = ((s1 + 1) / 2) * (size - 48) + 24;
      const y = ((s2 + 1) / 2) * (size - 48) + 24;
      nodes.push({ x, y, val: Math.abs(s1), color: palette[i % palette.length] });
    }

    // Draw reservoir synaptic flow lines
    ctx.lineWidth = 1.1;
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const dx = nodes[i].x - nodes[j].x;
        const dy = nodes[i].y - nodes[j].y;
        const dist = Math.hypot(dx, dy);
        if (dist < size * 0.28) {
          ctx.strokeStyle = nodes[i].color + "44";
          ctx.beginPath();
          ctx.moveTo(nodes[i].x, nodes[i].y);
          ctx.lineTo(nodes[j].x, nodes[j].y);
          ctx.stroke();
        }
      }
    }

    // Draw harmonic waves modulated by reservoir states
    for (let w = 0; w < 5; w++) {
      ctx.beginPath();
      ctx.strokeStyle = palette[w % palette.length] + "66";
      ctx.lineWidth = 1.5;
      for (let x = 0; x <= size; x += 4) {
        const t = (x / size) * Math.PI * 4 + (states[w * 5] || 0) * 3;
        const y =
          size * 0.5 +
          Math.sin(t + w) * (35 + w * 14) * (0.6 + Math.abs(states[w] || 0.4));
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    // Draw glowing neuron nodes
    nodes.forEach((n) => {
      const r = 2.5 + n.val * 5.5;
      const glow = ctx.createRadialGradient(n.x, n.y, 0, n.x, n.y, r * 3.5);
      glow.addColorStop(0, n.color + "EE");
      glow.addColorStop(1, "transparent");
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(n.x, n.y, r * 3.5, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(n.x, n.y, Math.max(1.2, r * 0.4), 0, Math.PI * 2);
      ctx.fill();
    });

    return canvas.toDataURL("image/png");
  },

  addImageMessage(imageSrc, caption) {
    const container =
      document.getElementById("chatContainer") ||
      document.querySelector(".chat-container");
    if (!container) return;

    const msgDiv = document.createElement("div");
    msgDiv.className = "message ai";

    const header = document.createElement("div");
    header.className = "message-header";
    header.textContent = "EÓN · ARTE NEURONAL";

    const imgWrapper = document.createElement("div");
    imgWrapper.className = "chat-image-wrap";

    const img = document.createElement("img");
    img.src = imageSrc;
    img.alt = caption;
    img.className = "chat-generated-image";

    const captionEl = document.createElement("div");
    captionEl.className = "chat-image-caption";
    captionEl.textContent = caption;

    imgWrapper.appendChild(img);
    msgDiv.appendChild(header);
    msgDiv.appendChild(imgWrapper);
    msgDiv.appendChild(captionEl);

    container.appendChild(msgDiv);
    container.scrollTo({ top: container.scrollHeight, behavior: "smooth" });
  },

  detectImageRequest(text) {
    const lowerText = text.toLowerCase();
    const imagePatterns = [
      /\b(genera|crea|dibuja|haz|hazme|dame|quiero|necesito|puedes (hacer|crear|generar|dibujar))\s+(una?\s+)?(imagen|foto|dibujo|ilustraci[oó]n|arte|picture|image)/i,
      /\b(imagen|foto|dibujo|ilustraci[oó]n|picture|image)\s+(de|del|sobre|con)\b/i,
      /\bdibuja(me)?\s+(un|una|algo|el|la)\b/i,
      /\bgenera(me)?\s+arte\b/i,
      /\bcrea(me)?\s+algo\s+(visual|artístico)/i,
    ];
    return imagePatterns.some((pattern) => pattern.test(lowerText));
  },

  // =========================================================================
  // FILE UPLOAD, MEMORY, CONSOLIDATION & HISTORY
  // =========================================================================

  handleUpload() {
    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.accept = ".txt,.md,.py,.js,.json,.csv";
    fileInput.style.display = "none";

    fileInput.addEventListener("change", async (e) => {
      const file = e.target.files[0];
      if (!file) {
        fileInput.remove();
        return;
      }

      if (this.isCloudOnline()) {
        const formData = new FormData();
        formData.append("file", file);

        const res = await window.EonApi.request("/api/upload", {
          method: "POST",
          body: formData,
          skipWhenOffline: true,
        });

        if (res.ok && res.data?.success) {
          this.addSystemMessage(`✓ ${res.data.message}`);
          this.loadStats();
          fileInput.remove();
          return;
        }
      }

      // Local Edge ingestion
      try {
        const content = await file.text();
        const sample = content.slice(0, 1024);
        if (this.localCore) {
          for (let i = 0; i < sample.length; i++) {
            this.localCore.update([(sample.charCodeAt(i) % 256) / 128 - 1]);
          }
        }
        this.edgeStats.total_files_processed += 1;
        this.edgeStats.learning_events += 1;
        this.persistEdgeState();
        this.renderEdgeMetrics();
        this.addSystemMessage(
          `✓ Archivo **${file.name}** (${content.length} caracteres) ingerido por el núcleo Edge local AeonJS.`
        );
      } catch (err) {
        this.showToast(`Error al leer el archivo: ${err.message}`, "error");
      } finally {
        fileInput.remove();
      }
    });

    document.body.appendChild(fileInput);
    fileInput.click();
  },

  async clearHistory() {
    if (!confirm("¿Estás seguro de querer limpiar el historial de conversación?")) {
      return;
    }

    if (this.isCloudOnline()) {
      await window.EonApi.request("/api/history", {
        method: "DELETE",
        skipWhenOffline: true,
      });
    }

    const container = document.getElementById("chatContainer");
    if (container) container.innerHTML = "";
    this.addSystemMessage("Historial limpiado. Comenzando nueva conversación.");
    this.showToast("Historial de chat limpiado.", "success");
  },

  async forceConsolidation() {
    const btn = document.getElementById("forceConsolidateBtn");
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Consolidando...';
    }

    try {
      if (this.isCloudOnline()) {
        const res = await window.EonApi.request("/api/consolidate", {
          method: "POST",
          skipWhenOffline: true,
        });
        if (res.ok && res.data?.success) {
          this.showToast("Consolidación de memoria completada en la nube.", "success");
          this.loadLearningStats();
          return;
        }
      }

      // Real Tzimtzum consolidation on local AeonCore reservoir (synaptic pruning of tiny weights)
      if (this.localCore && this.localCore.sparseWeights.length > 0) {
        const sorted = [...this.localCore.sparseWeights]
          .map(Math.abs)
          .sort((a, b) => a - b);
        const cutoff = sorted[Math.floor(sorted.length * 0.1)] || 0;
        let pruned = 0;
        for (let i = 0; i < this.localCore.sparseWeights.length; i++) {
          if (Math.abs(this.localCore.sparseWeights[i]) < cutoff) {
            this.localCore.sparseWeights[i] *= 0.85;
            pruned++;
          }
        }
        this.edgeStats.consolidations += 1;
        this.persistEdgeState();
        this.renderEdgeMetrics();
        this.showToast(
          `Consolidación Tzimtzum (Edge): ${pruned} sinapsis atenuadas.`,
          "success"
        );
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-moon"></i> Consolidar Memoria';
      }
    }
  },

  async viewMemory() {
    if (this.isCloudOnline()) {
      const res = await window.EonApi.request("/api/memory?type=all", {
        method: "GET",
        skipWhenOffline: true,
      });
      if (res.ok && res.data?.success && res.data.memory) {
        this._displayMemorySummary(res.data.memory, "Cloud");
        return;
      }
    }

    const ageDays =
      (Date.now() - (this.edgeMemory.createdAt || Date.now())) / 86400000;
    this._displayMemorySummary(
      {
        users: this.edgeMemory.users,
        facts: this.edgeMemory.facts,
        stats: {
          memory_age_days: ageDays,
          total_interactions: this.edgeStats.total_messages,
        },
      },
      "Edge Local"
    );
  },

  _displayMemorySummary(mem, source) {
    let message = `📚 **Estado de la Memoria (${source})**\n\n`;

    if (mem.users && mem.users.length > 0) {
      message += `👥 Usuarios conocidos (${mem.users.length}):\n`;
      mem.users.slice(0, 5).forEach((u) => {
        const star = u.is_creator ? " ⭐" : "";
        message += `• ${u.name}${star} (${u.interaction_count || 1} interacciones)\n`;
      });
    } else {
      message += "👥 No hay usuarios registrados aún.\n";
    }

    message += "\n";

    if (mem.facts && mem.facts.length > 0) {
      message += `📝 Hechos aprendidos (${mem.facts.length}):\n`;
      mem.facts.slice(-5).forEach((f) => {
        const conf = Math.round((f.confidence ?? 0.9) * 100);
        message += `• "${f.fact}" (confianza: ${conf}%)\n`;
      });
    } else {
      message += "📝 No hay hechos aprendidos aún.\n";
    }

    if (mem.stats) {
      message += `\n📊 Edad de memoria: ${(mem.stats.memory_age_days || 0).toFixed(2)} días`;
      message += `\n📊 Total interacciones: ${mem.stats.total_interactions || 0}`;
    }

    this.addSystemMessage(message);
    this.switchView("chat");
  },

  // =========================================================================
  // TOAST NOTIFICATIONS
  // =========================================================================

  showToast(message, type = "info") {
    let container = document.getElementById("toastContainer");
    if (!container) {
      container = document.createElement("div");
      container.id = "toastContainer";
      container.className = "toast-container";
      container.setAttribute("aria-live", "polite");
      document.body.appendChild(container);
    }

    const icons = {
      success: "fa-circle-check",
      error: "fa-circle-exclamation",
      warning: "fa-triangle-exclamation",
      info: "fa-circle-info",
    };

    const toast = document.createElement("div");
    toast.className = `toast-item toast-${type}`;

    const iconEl = document.createElement("i");
    iconEl.className = `fa-solid ${icons[type] || icons.info}`;

    const textEl = document.createElement("span");
    textEl.textContent = message;

    toast.appendChild(iconEl);
    toast.appendChild(textEl);
    container.appendChild(toast);

    setTimeout(() => {
      toast.classList.add("toast-exit");
      setTimeout(() => toast.remove(), 260);
    }, 3800);
  },

  // =========================================================================
  // REAL SENSELAB ID SSO (Core API v6.1.0 + Wildcard Cookies + BroadcastChannel)
  // =========================================================================

  getCoreApiOrigin() {
    const hostname = window.location.hostname;
    if (hostname.includes("scisenselab.local")) {
      return "https://api.scisenselab.local";
    }
    if (hostname === "localhost" || hostname === "127.0.0.1") {
      return "http://localhost:8000";
    }
    return "https://api.scisenselab.com";
  },

  initSSO() {
    const sidebarLogoutBtn = document.getElementById("sidebarLogoutBtn");
    if (sidebarLogoutBtn) {
      sidebarLogoutBtn.addEventListener("click", () => this.logout(true));
    }

    const profileLogoutBtn = document.getElementById("profileLogoutBtn");
    if (profileLogoutBtn) {
      profileLogoutBtn.addEventListener("click", () => this.logout(true));
    }

    const ssoSyncBtn = document.getElementById("ssoSyncBtn");
    if (ssoSyncBtn) {
      ssoSyncBtn.addEventListener("click", async () => {
        const token =
          this.getCookie("senselab_session_token") ||
          localStorage.getItem("senselab_session_token");
        if (token && !token.startsWith("sl_mock_")) {
          await this.hydrateUserFromCoreApi(token);
          this.showToast("Perfil Senselab ID sincronizado con Core API.", "success");
        } else {
          this.syncSessionFromCookies();
          this.showToast("Estado SSO verificado desde cookies.", "info");
        }
      });
    }

    // Real Core API v6.1.0 Login Form
    const loginForm = document.getElementById("ssoLoginForm");
    if (loginForm) {
      loginForm.addEventListener("submit", (e) => this.handleLoginSubmit(e));
    }

    // Real Core API v6.1.0 MFA 2FA Verification Form
    const mfaForm = document.getElementById("ssoMfaForm");
    if (mfaForm) {
      mfaForm.addEventListener("submit", (e) => this.handleMfaSubmit(e));
    }

    const mfaCancelBtn = document.getElementById("ssoMfaCancelBtn");
    if (mfaCancelBtn) {
      mfaCancelBtn.addEventListener("click", () => this.resetMfaForm());
    }

    // Real OAuth buttons (Google / Apple via Core API v6.1.0)
    const googleBtn = document.getElementById("ssoGoogleBtn");
    if (googleBtn) {
      googleBtn.addEventListener("click", () => this.startOAuth("google"));
    }
    const appleBtn = document.getElementById("ssoAppleBtn");
    if (appleBtn) {
      appleBtn.addEventListener("click", () => this.startOAuth("apple"));
    }

    // BroadcastChannel for same-origin tab sync
    if ("BroadcastChannel" in window) {
      try {
        this.authChannel = new BroadcastChannel("senselab_session_sync");
        this.authChannel.onmessage = (event) => {
          if (!event.data) return;
          if (event.data.type === "LOGOUT") {
            this.logout(false);
          } else if (
            event.data.type === "LOGIN" ||
            event.data.type === "TENANT_CHANGE"
          ) {
            const userObj =
              typeof event.data.user === "string"
                ? JSON.parse(event.data.user)
                : event.data.user;
            if (event.data.token && userObj) {
              this.applyAuthenticatedSession(userObj, event.data.token, false);
            }
          }
        };
      } catch (_err) {
        // Ignore environments without BroadcastChannel support
      }
    }

    // Handle OAuth callback (?oauth_code=...) if returning from Google/Apple SSO
    this.processOAuthCallbackIfPresent();

    // Sync initial session from .scisenselab.com wildcard cookies
    this.syncSessionFromCookies();

    window.addEventListener("focus", () => this.syncSessionFromCookies());
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        this.syncSessionFromCookies();
      }
    });
    setInterval(() => {
      if (document.visibilityState === "visible") {
        this.syncSessionFromCookies();
      }
    }, 10000);
  },

  setAuthError(message) {
    const errBox = document.getElementById("ssoAuthError");
    if (!errBox) return;
    if (message) {
      errBox.textContent = message;
      errBox.style.display = "block";
    } else {
      errBox.textContent = "";
      errBox.style.display = "none";
    }
  },

  startOAuth(provider) {
    const origin = encodeURIComponent(window.location.origin);
    window.location.href = `${this.getCoreApiOrigin()}/api/${provider}/redirect?redirect_origin=${origin}`;
  },

  async processOAuthCallbackIfPresent() {
    const params = new URLSearchParams(window.location.search);
    const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    const oauthCode = params.get("oauth_code") || hashParams.get("oauth_code");
    const urlError = params.get("error");

    if (urlError) {
      window.history.replaceState({}, document.title, window.location.pathname);
      this.switchView("profile");
      this.setAuthError(`Error de autenticación OAuth (${urlError}). Intenta nuevamente.`);
      return;
    }

    if (!oauthCode) return;

    window.history.replaceState({}, document.title, window.location.pathname);

    try {
      const res = await fetch(`${this.getCoreApiOrigin()}/api/oauth/exchange`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ code: oauthCode }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        this.switchView("profile");
        this.setAuthError(
          data.message || "El código OAuth expiró. Inicia sesión nuevamente."
        );
        return;
      }

      if (data.mfa_required && data.mfa_token) {
        this.showMfaChallenge(data.mfa_token);
        this.switchView("profile");
        return;
      }

      if (data.token && data.user) {
        this.applyAuthenticatedSession(data.user, data.token, true);
        this.showToast("Sesión iniciada con Senselab ID.", "success");
      }
    } catch (_err) {
      this.switchView("profile");
      this.setAuthError(
        "No se pudo completar el intercambio OAuth con Core API v6.1.0."
      );
    }
  },

  async handleLoginSubmit(e) {
    e.preventDefault();
    this.setAuthError("");

    const emailEl = document.getElementById("sso-email");
    const pwdEl = document.getElementById("sso-password");
    const submitBtn = document.getElementById("ssoSubmitBtn");

    const email = (emailEl?.value || "").trim().toLowerCase();
    const password = pwdEl?.value || "";

    if (!email || !password) {
      this.setAuthError("Ingresa tu correo electrónico y contraseña.");
      return;
    }

    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.innerHTML =
        '<i class="fa-solid fa-spinner fa-spin"></i> Verificando...';
    }

    try {
      const res = await fetch(`${this.getCoreApiOrigin()}/api/login`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ email, password }),
      });

      const contentType = (res.headers.get("content-type") || "").toLowerCase();
      const data = contentType.includes("application/json")
        ? await res.json().catch(() => ({}))
        : {};

      if (!res.ok) {
        const firstFieldErr =
          data.errors && typeof data.errors === "object"
            ? Object.values(data.errors)
                .flat()
                .find((m) => typeof m === "string" && m.trim() !== "")
            : null;
        this.setAuthError(
          firstFieldErr ||
            data.message ||
            "Credenciales inválidas o servicio no disponible."
        );
        return;
      }

      if (data.mfa_required || data.twofa_required) {
        this.showMfaChallenge(data.mfa_token || data.temp_token || "");
        return;
      }

      if (data.token && data.user) {
        if (pwdEl) pwdEl.value = "";
        this.applyAuthenticatedSession(data.user, data.token, true);
        this.showToast(`Bienvenido, ${this.state.user?.name || email}.`, "success");
      } else {
        this.setAuthError("Respuesta inesperada del servidor de autenticación.");
      }
    } catch (_err) {
      this.setAuthError(
        "No se pudo conectar con api.scisenselab.com. Verifica tu conexión."
      );
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.innerHTML =
          '<i class="fa-solid fa-right-to-bracket"></i> Iniciar Sesión con Senselab ID';
      }
    }
  },

  showMfaChallenge(mfaToken) {
    this.state.pendingMfaToken = mfaToken;
    const loginForm = document.getElementById("ssoLoginForm");
    const mfaForm = document.getElementById("ssoMfaForm");
    if (loginForm) loginForm.style.display = "none";
    if (mfaForm) mfaForm.style.display = "flex";
    const codeInput = document.getElementById("sso-mfa-code");
    if (codeInput) {
      codeInput.value = "";
      codeInput.focus();
    }
  },

  resetMfaForm() {
    this.state.pendingMfaToken = "";
    const loginForm = document.getElementById("ssoLoginForm");
    const mfaForm = document.getElementById("ssoMfaForm");
    if (mfaForm) mfaForm.style.display = "none";
    if (loginForm) loginForm.style.display = "flex";
    this.setAuthError("");
  },

  async handleMfaSubmit(e) {
    e.preventDefault();
    this.setAuthError("");
    const code = (document.getElementById("sso-mfa-code")?.value || "").trim();
    if (!/^\d{6}$/.test(code)) {
      this.setAuthError("Ingresa el código de verificación de 6 dígitos.");
      return;
    }

    const btn = document.getElementById("ssoMfaSubmitBtn");
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Verificando...';
    }

    try {
      const res = await fetch(`${this.getCoreApiOrigin()}/api/login/mfa`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          mfa_token: this.state.pendingMfaToken,
          code,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        this.setAuthError(data.message || "Código 2FA inválido o expirado.");
        return;
      }
      if (data.token && data.user) {
        this.resetMfaForm();
        this.applyAuthenticatedSession(data.user, data.token, true);
        this.showToast("Autenticación 2FA completada.", "success");
      }
    } catch (_err) {
      this.setAuthError("Error al verificar el código 2FA.");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML =
          '<i class="fa-solid fa-shield-check"></i> Verificar Código 2FA';
      }
    }
  },

  serializeCompactUser(profile) {
    if (!profile || typeof profile !== "object") return "";
    const src =
      profile.data && typeof profile.data === "object" ? profile.data : profile;
    const fullName =
      src.name ||
      src.nombre_completo ||
      `${src.nombre || ""} ${src.apellidos || ""}`.trim() ||
      (src.email ? src.email.split("@")[0] : "Usuario");
    const empresaId = src.empresa_id ?? (src.empresa && src.empresa.id) ?? null;
    const tenantId =
      src.tenant_id ||
      (empresaId
        ? `sl_tenant_${String(empresaId).padStart(6, "0")}`
        : "sl_tenant_000003");
    return JSON.stringify({
      id: src.id ?? null,
      name: fullName,
      nombre: src.nombre || fullName.split(" ")[0] || "Usuario",
      apellidos: src.apellidos || fullName.split(" ").slice(1).join(" ") || "",
      email: src.email || "",
      empresa_id: empresaId,
      tenant_id: tenantId,
      company_name:
        src.company_name ||
        (src.empresa && src.empresa.nombre) ||
        "Senselab Corp S.A.",
      plan: src.plan || (src.subscription && src.subscription.plan) || "business",
      twofa_enabled: Boolean(src.twofa_enabled ?? src.mfa_enabled ?? false),
    });
  },

  async hydrateUserFromCoreApi(token) {
    if (!token || token.startsWith("sl_mock_")) return;
    try {
      const res = await fetch(`${this.getCoreApiOrigin()}/api/me`, {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: `Bearer ${token}`,
        },
      });
      if (!res.ok) return;
      const payload = await res.json().catch(() => null);
      if (!payload) return;
      const compactStr = this.serializeCompactUser(payload);
      if (!compactStr) return;
      const user = JSON.parse(compactStr);
      this.applyAuthenticatedSession(user, token, false);
    } catch (_err) {
      // Silent fail if Core API unreachable temporarily
    }
  },

  syncSessionFromCookies() {
    let token = this.getCookie("senselab_session_token");
    let userStr = this.getCookie("senselab_session_user");

    if (token) {
      localStorage.setItem("senselab_session_token", token);
      if (userStr) {
        localStorage.setItem("senselab_session_user", userStr);
      } else {
        this.hydrateUserFromCoreApi(token);
        return;
      }
    } else if (this.state.user) {
      // Session logged out from another .scisenselab.com subdomain
      this.clearSessionUIOnly();
      return;
    } else {
      token = localStorage.getItem("senselab_session_token");
      userStr = localStorage.getItem("senselab_session_user");

      // Purge any legacy mock tokens from older builds
      if (token && token.startsWith("sl_mock_")) {
        this.logout(false);
        return;
      }

      if (token && userStr) {
        this.setCookie("senselab_session_token", token);
        this.setCookie("senselab_session_user", userStr);
      }
    }

    if (token && userStr) {
      try {
        const user = JSON.parse(userStr);
        this.state.user = user;
        this.updateAuthUI(user);
      } catch (_e) {
        this.clearSessionUIOnly();
      }
    } else {
      this.clearSessionUIOnly();
    }
  },

  applyAuthenticatedSession(profile, token, broadcast = true) {
    const compactStr =
      this.serializeCompactUser(profile) || JSON.stringify(profile);
    const compactProfile = JSON.parse(compactStr);
    this.state.user = compactProfile;

    localStorage.setItem("senselab_session_token", token);
    localStorage.setItem("senselab_session_user", compactStr);
    localStorage.setItem("senselab_tenant_id", compactProfile.tenant_id);

    this.setCookie("senselab_session_token", token);
    this.setCookie("senselab_session_user", compactStr);
    this.setCookie("senselab_tenant_id", compactProfile.tenant_id);

    if (broadcast && this.authChannel) {
      try {
        this.authChannel.postMessage({
          type: "LOGIN",
          token,
          user: compactProfile,
        });
      } catch (_e) {}
    }

    this.updateAuthUI(compactProfile);
  },

  clearSessionUIOnly() {
    this.state.user = null;

    const userCard = document.getElementById("sidebarUserCard");
    if (userCard) userCard.style.display = "none";

    const guestBtn = document.getElementById("sidebarGuestCard");
    if (guestBtn) guestBtn.style.display = "flex";

    const mobileProfileBtn = document.getElementById("mobileProfileBtn");
    if (mobileProfileBtn) {
      mobileProfileBtn.innerHTML = '<i class="fa-regular fa-user"></i>';
      mobileProfileBtn.classList.remove("logged-in");
    }

    const loginScreen = document.getElementById("ssoLoginScreen");
    const profileScreen = document.getElementById("ssoProfileScreen");
    if (loginScreen) loginScreen.style.display = "block";
    if (profileScreen) profileScreen.style.display = "none";

    this.updateEcosystemSsoCard(null);
  },

  logout(postBroadcast = true) {
    localStorage.removeItem("senselab_session_token");
    localStorage.removeItem("senselab_token");
    localStorage.removeItem("senselab_session_user");
    localStorage.removeItem("senselab_tenant_id");

    this.eraseCookie("senselab_session_token");
    this.eraseCookie("senselab_session_user");
    this.eraseCookie("senselab_tenant_id");

    if (postBroadcast && this.authChannel) {
      try {
        this.authChannel.postMessage({ type: "LOGOUT" });
      } catch (_e) {}
    }

    this.clearSessionUIOnly();
    if (postBroadcast) {
      this.showToast("Sesión de Senselab ID cerrada.", "info");
    }
  },

  updateAuthUI(profile) {
    const userCard = document.getElementById("sidebarUserCard");
    const guestCard = document.getElementById("sidebarGuestCard");
    if (guestCard) guestCard.style.display = "none";
    if (userCard) {
      userCard.style.display = "flex";
      const nameEl = document.getElementById("sidebarUserName");
      const planEl = document.getElementById("sidebarUserPlan");
      if (nameEl) nameEl.textContent = profile.name || "Usuario";
      if (planEl) {
        planEl.textContent =
          profile.plan === "business"
            ? "Business 2.0 (Gratis)"
            : `Plan ${(profile.plan || "free").toUpperCase()}`;
      }
    }

    const mobileProfileBtn = document.getElementById("mobileProfileBtn");
    if (mobileProfileBtn) {
      mobileProfileBtn.innerHTML =
        '<i class="fa-solid fa-user-astronaut text-accent"></i><span class="active-dot"></span>';
      mobileProfileBtn.classList.add("logged-in");
    }

    const loginScreen = document.getElementById("ssoLoginScreen");
    const profileScreen = document.getElementById("ssoProfileScreen");
    if (loginScreen) loginScreen.style.display = "none";
    if (profileScreen) {
      profileScreen.style.display = "block";

      const setTxt = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = val;
      };

      setTxt("profile-name", profile.name || "Usuario");
      setTxt("profile-email", profile.email || "-");
      setTxt("profile-company", profile.company_name || "Senselab");

      const mfaEl = document.getElementById("profile-mfa");
      if (mfaEl) {
        mfaEl.textContent = profile.twofa_enabled ? "Activo" : "Inactivo";
        mfaEl.className =
          "stat-value " + (profile.twofa_enabled ? "highlight" : "text-muted");
      }

      const planBadge = document.getElementById("profile-plan-badge");
      if (planBadge) {
        const plan = profile.plan || "business";
        planBadge.textContent =
          plan === "business" ? "BUSINESS 2.0 (GRATIS)" : plan.toUpperCase();
        planBadge.className =
          "tenant-badge " +
          (plan === "business" ? "admin" : plan === "pro" ? "pro" : "sandbox");
      }

      setTxt("profile-tenant-badge", profile.tenant_id || "sl_tenant_000003");
      setTxt(
        "profile-cookie-token",
        this.getCookie("senselab_session_token") ? "Sincronizado" : "Local"
      );
    }

    this.updateEcosystemSsoCard(profile);
  },

  updateEcosystemSsoCard(profile) {
    const setTxt = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    if (!profile) {
      setTxt("sso-user-name", "Modo Invitado (Open Source)");
      setTxt("sso-user-email", "Sin sesión iniciada");
      setTxt("sso-user-tenant", "—");
      const planEl = document.getElementById("sso-user-plan");
      if (planEl) {
        planEl.textContent = "INVITADO";
        planEl.className = "tenant-badge sandbox";
      }
      return;
    }

    setTxt("sso-user-name", profile.name || "Usuario");
    setTxt("sso-user-email", profile.email || "-");
    setTxt("sso-user-tenant", profile.tenant_id || "-");

    const planEl = document.getElementById("sso-user-plan");
    if (planEl) {
      const plan = profile.plan || "business";
      planEl.textContent =
        plan === "business" ? "BUSINESS 2.0 (GRATIS)" : plan.toUpperCase();
      planEl.className =
        "tenant-badge " +
        (plan === "business" ? "admin" : plan === "pro" ? "pro" : "sandbox");
    }
  },

  getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length === 2) {
      const raw = parts.pop().split(";").shift();
      try {
        return decodeURIComponent(raw);
      } catch (_e) {
        return raw;
      }
    }
    return null;
  },

  setCookie(name, value, days = 30) {
    let expires = "";
    if (days) {
      const date = new Date();
      date.setTime(date.getTime() + days * 24 * 60 * 60 * 1000);
      expires = "; expires=" + date.toUTCString();
    }
    const hostname = window.location.hostname;
    let domain = "";
    if (hostname.includes("scisenselab.com")) {
      domain = "; domain=.scisenselab.com";
    } else if (hostname.includes("scisenselab.local")) {
      domain = "; domain=.scisenselab.local";
    }
    const isSecure = window.location.protocol === "https:" ? "; Secure" : "";
    document.cookie = `${name}=${encodeURIComponent(value)}${expires}; path=/${isSecure}; SameSite=Lax${domain}`;
  },

  eraseCookie(name) {
    const hostname = window.location.hostname;
    let domain = "";
    if (hostname.includes("scisenselab.com")) {
      domain = "; domain=.scisenselab.com";
    } else if (hostname.includes("scisenselab.local")) {
      domain = "; domain=.scisenselab.local";
    }
    const isSecure = window.location.protocol === "https:" ? "; Secure" : "";
    document.cookie = `${name}=; Path=/; Expires=Thu, 01 Jan 1970 00:00:01 GMT${isSecure}; SameSite=Lax${domain}`;
    document.cookie = `${name}=; Path=/; Expires=Thu, 01 Jan 1970 00:00:01 GMT${isSecure}; SameSite=Lax`;
  },
};

if (typeof window !== "undefined") {
  window.App = App;
  window.addEventListener("DOMContentLoaded", () => {
    App.init();
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { App };
}
