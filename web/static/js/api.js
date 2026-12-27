/**
 * Eón Web Interface - Resilient API Client
 *
 * Centralizes all HTTP communication with the Eón AI backend:
 * - Safe JSON parsing (never throws SyntaxError on 502/503 HTML/plain-text gateway errors)
 * - Request timeouts via AbortController
 * - Circuit breaker & exponential backoff when remote cloud backend is unreachable
 * - Visibility-aware polling (pauses background checks when tab is hidden)
 */

(function (global) {
  "use strict";

  const BACKOFF_SCHEDULE_MS = [15000, 30000, 60000, 120000];
  const ONLINE_POLL_INTERVAL_MS = 10000;

  const EonApi = {
    API_BASE: "",
    state: {
      mode: "connecting", // 'connecting' | 'online' | 'edge-fallback'
      lastError: null,
      lastStatusCode: null,
      lastCheckedAt: null,
      lastOnlineAt: null,
      retryCount: 0,
      nextRetryAt: null,
    },

    _listeners: new Set(),
    _pollTimer: null,
    _probeHandler: null,
    _inFlightProbe: null,
    _visibilityBound: false,
    _hasLoggedOffline: false,

    isOnline() {
      return this.state.mode === "online";
    },

    isEdgeFallback() {
      return this.state.mode === "edge-fallback";
    },

    getState() {
      return { ...this.state };
    },

    subscribe(listener) {
      if (typeof listener === "function") {
        this._listeners.add(listener);
        listener(this.getState());
      }
      return () => this._listeners.delete(listener);
    },

    _notify() {
      const snapshot = this.getState();
      this._listeners.forEach((fn) => {
        try {
          fn(snapshot);
        } catch (err) {
          console.warn("[EonApi] Listener error:", err);
        }
      });
    },

    _setOnline() {
      const prevMode = this.state.mode;
      this.state.mode = "online";
      this.state.lastError = null;
      this.state.lastStatusCode = 200;
      this.state.lastCheckedAt = Date.now();
      this.state.lastOnlineAt = Date.now();
      this.state.retryCount = 0;
      this.state.nextRetryAt = null;
      this._hasLoggedOffline = false;

      if (prevMode !== "online") {
        console.info("[Eón API] Conectado al backend remoto.");
      }
      this._notify();
    },

    _setOffline(statusCode, reason) {
      const prevMode = this.state.mode;
      this.state.mode = "edge-fallback";
      this.state.lastStatusCode = statusCode || 0;
      this.state.lastError = reason || "Backend remoto no disponible";
      this.state.lastCheckedAt = Date.now();
      this.state.retryCount += 1;

      if (prevMode !== "edge-fallback" || !this._hasLoggedOffline) {
        this._hasLoggedOffline = true;
        console.info(
          `[Eón API] Backend remoto no disponible (${statusCode || "red"}). Activando modo Edge Local (AeonJS).`
        );
      }
      this._notify();
    },

    /**
     * Performs a safe JSON fetch that NEVER throws SyntaxError on 502/HTML gateway responses.
     *
     * @param {string} path - Relative API path (e.g. '/api/status')
     * @param {object} [options] - Fetch options + { timeoutMs, skipWhenOffline, isProbe }
     * @returns {Promise<{ok: boolean, status: number, data: any, error: string|null, backendUnavailable: boolean, skipped?: boolean}>}
     */
    async request(path, options = {}) {
      const {
        timeoutMs,
        skipWhenOffline = false,
        isProbe = false,
        headers: customHeaders = {},
        ...fetchOptions
      } = options;

      if (skipWhenOffline && this.state.mode === "edge-fallback") {
        return {
          ok: false,
          status: this.state.lastStatusCode || 502,
          data: null,
          error: this.state.lastError || "Backend remoto en modo Edge local",
          backendUnavailable: true,
          skipped: true,
        };
      }

      const method = (fetchOptions.method || "GET").toUpperCase();
      const effectiveTimeout =
        typeof timeoutMs === "number"
          ? timeoutMs
          : method === "GET"
          ? 4500
          : 12000;

      const controller =
        typeof AbortController !== "undefined" ? new AbortController() : null;
      const timerId = controller
        ? setTimeout(() => controller.abort(), effectiveTimeout)
        : null;

      const headers = { Accept: "application/json", ...customHeaders };
      const isFormData =
        typeof FormData !== "undefined" && fetchOptions.body instanceof FormData;
      if (isFormData) {
        delete headers["Content-Type"];
      }

      try {
        const res = await fetch(`${this.API_BASE}${path}`, {
          ...fetchOptions,
          method,
          headers,
          signal: controller ? controller.signal : undefined,
        });

        const contentType = (res.headers.get("content-type") || "").toLowerCase();
        const rawText = await res.text();
        const trimmed = rawText.trim();

        let parsed = null;
        if (
          trimmed.length > 0 &&
          (contentType.includes("application/json") ||
            trimmed.startsWith("{") ||
            trimmed.startsWith("["))
        ) {
          try {
            parsed = JSON.parse(trimmed);
          } catch (_parseErr) {
            parsed = null;
          }
        }

        const isGatewayFailure =
          res.status === 502 || res.status === 503 || res.status === 504;

        if (!res.ok) {
          const message =
            (parsed && (parsed.error || parsed.message)) ||
            (isGatewayFailure
              ? `Servidor remoto no disponible (HTTP ${res.status})`
              : `Error del servidor (HTTP ${res.status})`);

          if (isGatewayFailure || (isProbe && res.status >= 500)) {
            this._setOffline(res.status, message);
          }

          return {
            ok: false,
            status: res.status,
            data: parsed,
            error: message,
            backendUnavailable: isGatewayFailure || (isProbe && res.status >= 500),
          };
        }

        if (parsed === null) {
          const message = "El servidor devolvió una respuesta no JSON inesperada";
          if (isProbe) {
            this._setOffline(res.status, message);
          }
          return {
            ok: false,
            status: res.status,
            data: null,
            error: message,
            backendUnavailable: true,
          };
        }

        if (isProbe || this.state.mode !== "online") {
          this._setOnline();
        }

        return {
          ok: true,
          status: res.status,
          data: parsed,
          error: null,
          backendUnavailable: false,
        };
      } catch (err) {
        const isTimeout = err && err.name === "AbortError";
        const message = isTimeout
          ? "Tiempo de espera agotado al conectar con el servidor remoto"
          : "No se pudo conectar con el servidor remoto";

        this._setOffline(0, message);
        return {
          ok: false,
          status: 0,
          data: null,
          error: message,
          backendUnavailable: true,
          timedOut: isTimeout,
        };
      } finally {
        if (timerId !== null) {
          clearTimeout(timerId);
        }
      }
    },

    /**
     * Runs a single deduplicated health probe against /api/status.
     */
    async probeHealth() {
      if (this._inFlightProbe) {
        return this._inFlightProbe;
      }

      this._inFlightProbe = (async () => {
        const result = await this.request("/api/status", {
          method: "GET",
          timeoutMs: 4000,
          isProbe: true,
        });

        if (this._probeHandler) {
          try {
            this._probeHandler(result);
          } catch (err) {
            console.warn("[EonApi] Probe handler error:", err);
          }
        }

        return result;
      })();

      try {
        return await this._inFlightProbe;
      } finally {
        this._inFlightProbe = null;
      }
    },

    /**
     * Starts adaptive health monitoring with exponential backoff when offline.
     */
    startHealthMonitor(onProbeResult) {
      this._probeHandler = onProbeResult || null;

      if (!this._visibilityBound && typeof document !== "undefined") {
        this._visibilityBound = true;

        document.addEventListener("visibilitychange", () => {
          if (document.visibilityState === "hidden") {
            this._clearPollTimer();
          } else if (document.visibilityState === "visible") {
            const elapsed = Date.now() - (this.state.lastCheckedAt || 0);
            const minGap = this.isOnline() ? ONLINE_POLL_INTERVAL_MS : 15000;
            if (elapsed >= minGap) {
              this._runScheduledProbe();
            } else {
              this._scheduleNextProbe(minGap - elapsed);
            }
          }
        });

        if (typeof window !== "undefined") {
          window.addEventListener("online", () => {
            this.reconnectNow();
          });
        }
      }

      this._runScheduledProbe();
    },

    async reconnectNow() {
      this._clearPollTimer();
      this.state.mode = "connecting";
      this.state.nextRetryAt = null;
      this._notify();
      const result = await this.probeHealth();
      this._scheduleNextProbe();
      return result;
    },

    _clearPollTimer() {
      if (this._pollTimer !== null) {
        clearTimeout(this._pollTimer);
        this._pollTimer = null;
      }
    },

    _getNextDelayMs() {
      if (this.isOnline()) {
        return ONLINE_POLL_INTERVAL_MS;
      }
      const idx = Math.min(
        Math.max(0, this.state.retryCount - 1),
        BACKOFF_SCHEDULE_MS.length - 1
      );
      return BACKOFF_SCHEDULE_MS[idx];
    },

    _scheduleNextProbe(overrideMs) {
      this._clearPollTimer();
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      const delay = typeof overrideMs === "number" ? overrideMs : this._getNextDelayMs();
      this.state.nextRetryAt = Date.now() + delay;
      this._notify();
      this._pollTimer = setTimeout(() => {
        this._runScheduledProbe();
      }, delay);
    },

    async _runScheduledProbe() {
      this._clearPollTimer();
      await this.probeHealth();
      this._scheduleNextProbe();
    },
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { EonApi };
  }
  if (global) {
    global.EonApi = EonApi;
  }
})(typeof window !== "undefined" ? window : globalThis);
