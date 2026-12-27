/**
 * 🌌 Eón Dashboard v2.0 — Monitoreo en Tiempo Real (Cloud + Edge Local)
 *
 * - Usa EonApi para evitar SyntaxError ante respuestas 502/HTML
 * - Esquemas alineados con web/server.py (/api/nodes, /api/egregore, /api/anomalies, /api/dashboard/stats)
 * - Fallback real en modo Edge Local usando nodos AeonCore en navegador cuando la nube no responde
 */

(function (global) {
  "use strict";

  const HEXAGRAMS = [
    { symbol: "☰", name: "Lo Creativo (Qian)" },
    { symbol: "☷", name: "Lo Receptivo (Kun)" },
    { symbol: "☵", name: "Lo Abismal (Kan)" },
    { symbol: "☲", name: "Lo Adherente (Li)" },
    { symbol: "☳", name: "Lo Suscitativo (Zhen)" },
    { symbol: "☴", name: "Lo Suave (Xun)" },
    { symbol: "☶", name: "El Aquietamiento (Gen)" },
    { symbol: "☱", name: "Lo Sereno (Dui)" },
  ];

  class EonDashboard {
    constructor() {
      this.nodes = new Map();
      this.links = [];
      this.anomalies = [];
      this.startTime = Date.now();
      this.egregore = {
        mood: "BALANCED",
        intensity: 0.65,
        energy_level: 0.65,
        coherence: 0.78,
        stability: 0.82,
        entropy: 0.22,
      };
      this.localReservoirs = [];
      this._pollTimer = null;
      this._edgeTickTimer = null;

      this.initLocalEdgeNodes();
      this.initNetworkGraph();
      this.bindControls();
      this.startMonitoring();
    }

    initLocalEdgeNodes() {
      if (typeof AeonCore === "undefined") return;
      const specs = [
        { id: "eon-edge-core", name: "Eón Core (AeonJS)", domain: "RESERVOIR", spectralRadius: 0.95 },
        { id: "kalman-node", name: "Filtro Kalman", domain: "TIMESERIES", spectralRadius: 0.82 },
        { id: "oracle-node", name: "Oráculo I-Ching", domain: "CLASSIFICATION", spectralRadius: 0.9 },
        { id: "monitor-node", name: "Monitor Anomalías", domain: "MONITOR", spectralRadius: 0.78 },
      ];
      this.localReservoirs = specs.map((spec) => ({
        ...spec,
        core: new AeonCore({
          reservoirSize: 32,
          spectralRadius: spec.spectralRadius,
          leakRate: 0.25,
          sparsityFactor: 4,
        }),
      }));
    }

    bindControls() {
      const retryBtn = document.getElementById("dashboardRetryBtn");
      if (retryBtn) {
        retryBtn.addEventListener("click", async () => {
          retryBtn.disabled = true;
          if (global.EonApi) {
            await global.EonApi.reconnectNow();
          }
          retryBtn.disabled = false;
        });
      }

      window.addEventListener("resize", () => this.resizeGraph());
    }

    initNetworkGraph() {
      const svgEl = document.getElementById("network-graph");
      if (!svgEl || typeof d3 === "undefined") return;

      const rect = svgEl.parentElement.getBoundingClientRect();
      this.width = Math.max(280, Math.floor(rect.width - 32));
      this.height = Math.max(260, Math.floor(rect.height - 48));

      this.svg = d3
        .select("#network-graph")
        .attr("width", this.width)
        .attr("height", this.height);

      this.svg.selectAll("*").remove();

      this.svg
        .append("defs")
        .append("marker")
        .attr("id", "arrowhead")
        .attr("viewBox", "-0 -5 10 10")
        .attr("refX", 22)
        .attr("refY", 0)
        .attr("orient", "auto")
        .attr("markerWidth", 6)
        .attr("markerHeight", 6)
        .append("path")
        .attr("d", "M 0,-5 L 10,0 L 0,5")
        .attr("fill", "rgba(89, 159, 255, 0.55)");

      this.linkGroup = this.svg.append("g").attr("class", "links");
      this.nodeGroup = this.svg.append("g").attr("class", "nodes");

      this.simulation = d3
        .forceSimulation()
        .force("link", d3.forceLink().id((d) => d.id).distance(115))
        .force("charge", d3.forceManyBody().strength(-320))
        .force("center", d3.forceCenter(this.width / 2, this.height / 2))
        .force("collision", d3.forceCollide().radius(34));
    }

    resizeGraph() {
      const svgEl = document.getElementById("network-graph");
      if (!svgEl || !this.svg || !this.simulation) return;
      const rect = svgEl.parentElement.getBoundingClientRect();
      this.width = Math.max(280, Math.floor(rect.width - 32));
      this.height = Math.max(260, Math.floor(rect.height - 48));
      this.svg.attr("width", this.width).attr("height", this.height);
      this.simulation
        .force("center", d3.forceCenter(this.width / 2, this.height / 2))
        .alpha(0.3)
        .restart();
    }

    startMonitoring() {
      if (global.EonApi) {
        global.EonApi.subscribe((apiState) => {
          this.updateConnectionBadge(apiState);
          if (apiState.mode === "online") {
            this.fetchCloudAll();
          } else if (apiState.mode === "edge-fallback") {
            this.stepLocalEdgeTelemetry();
          }
        });

        global.EonApi.startHealthMonitor(() => {});
      }

      // Poll cloud endpoints ONLY when cloud is online and tab is visible
      this._pollTimer = setInterval(() => {
        if (document.visibilityState === "hidden") return;
        if (global.EonApi && global.EonApi.isOnline()) {
          this.fetchCloudAll();
        }
      }, 5000);

      // Update local AeonCore telemetry when in edge-fallback mode
      this._edgeTickTimer = setInterval(() => {
        if (document.visibilityState === "hidden") return;
        if (!global.EonApi || !global.EonApi.isOnline()) {
          this.stepLocalEdgeTelemetry();
        }
      }, 2500);

      // Initial edge render so screen is immediately alive
      this.stepLocalEdgeTelemetry();
    }

    updateConnectionBadge(apiState) {
      const statusEl = document.getElementById("connection-status");
      const badgeEl = document.getElementById("status-badge");
      const dotEl = document.getElementById("status-dot");
      if (!statusEl) return;

      if (apiState.mode === "online") {
        statusEl.textContent = "Cloud API Activa";
        if (badgeEl) badgeEl.className = "status-badge online";
        if (dotEl) dotEl.className = "status-dot online";
      } else if (apiState.mode === "edge-fallback") {
        statusEl.textContent = "Modo Edge Local (AeonJS)";
        if (badgeEl) badgeEl.className = "status-badge edge";
        if (dotEl) dotEl.className = "status-dot edge";
      } else {
        statusEl.textContent = "Conectando...";
        if (badgeEl) badgeEl.className = "status-badge connecting";
        if (dotEl) dotEl.className = "status-dot connecting";
      }
    }

    async fetchCloudAll() {
      if (!global.EonApi || !global.EonApi.isOnline()) return;

      const [nodesRes, egRes, anomRes, statsRes] = await Promise.all([
        global.EonApi.request("/api/nodes", { skipWhenOffline: true }),
        global.EonApi.request("/api/egregore", { skipWhenOffline: true }),
        global.EonApi.request("/api/anomalies", { skipWhenOffline: true }),
        global.EonApi.request("/api/dashboard/stats", { skipWhenOffline: true }),
      ]);

      if (nodesRes.ok && nodesRes.data?.success) {
        const prevPositions = new Map(
          Array.from(this.nodes.values()).map((n) => [n.id, { x: n.x, y: n.y }])
        );
        this.nodes.clear();
        (nodesRes.data.nodes || []).forEach((n) => {
          const prev = prevPositions.get(n.id);
          this.nodes.set(n.id, {
            id: n.id,
            name: n.name || n.id,
            domain: String(n.type || "GENERIC").toUpperCase(),
            coherence: Number(n.coherence ?? 0.8),
            error: 1 - Number(n.coherence ?? 0.8),
            x: prev ? prev.x : this.width / 2 + (Math.random() - 0.5) * 120,
            y: prev ? prev.y : this.height / 2 + (Math.random() - 0.5) * 120,
          });
        });
        this.links = (nodesRes.data.connections || []).map((c) => ({
          source: c.source,
          target: c.target,
          weight: Number(c.weight ?? 0.5),
        }));
        this.updateNetwork();
      }

      if (egRes.ok && egRes.data?.success && egRes.data.egregore) {
        const eg = egRes.data.egregore;
        const coherence = Number(eg.coherence ?? 0.75);
        const energy = Number(eg.energy ?? 0.6);
        this.egregore = {
          mood: String(eg.mood || "BALANCED").toUpperCase(),
          intensity: energy,
          energy_level: energy,
          coherence,
          stability: coherence,
          entropy: Math.max(0, 1 - coherence),
        };
        this.updateEgregore();
      }

      if (anomRes.ok && anomRes.data?.success) {
        this.anomalies = (anomRes.data.anomalies || []).slice(0, 10).map((a) => ({
          nodeId: a.source || "eon-core",
          zScore: Number(a.value ?? 0),
          severity: a.severity === "high" ? "critical" : "warning",
          timestamp: (a.timestamp || Date.now() / 1000) * 1000,
          type: a.type || "drift",
          resolved: Boolean(a.resolved),
        }));
        this.renderAnomalies();
      }

      if (statsRes.ok && statsRes.data?.success && statsRes.data.stats) {
        const s = statsRes.data.stats;
        this.renderMetricValues({
          activeNodes: s.active_nodes ?? this.nodes.size,
          coherence: Number(s.avg_coherence ?? this.egregore.coherence),
          uptimeSeconds: Number(s.uptime_seconds ?? 0),
        });
      }
    }

    stepLocalEdgeTelemetry() {
      const t = (Date.now() - this.startTime) / 1000;
      const stimulus = Math.sin(t * 0.7) * 0.6 + Math.cos(t * 0.23) * 0.3;

      const prevPositions = new Map(
        Array.from(this.nodes.values()).map((n) => [n.id, { x: n.x, y: n.y }])
      );

      let sumEnergy = 0;
      let sumCoherence = 0;

      this.nodes.clear();
      this.localReservoirs.forEach((entry, idx) => {
        entry.core.update([stimulus + (idx - 1.5) * 0.12]);
        const energy = Math.min(1, Math.max(0.15, entry.core.energy * 1.6));
        const coherence = Math.min(0.99, Math.max(0.45, 1 - Math.abs(entry.core.states[0]) * 0.35));
        sumEnergy += energy;
        sumCoherence += coherence;

        const prev = prevPositions.get(entry.id);
        this.nodes.set(entry.id, {
          id: entry.id,
          name: entry.name,
          domain: entry.domain,
          coherence,
          error: 1 - coherence,
          x: prev ? prev.x : this.width / 2 + Math.cos(idx * 1.57) * 90,
          y: prev ? prev.y : this.height / 2 + Math.sin(idx * 1.57) * 90,
        });
      });

      const ids = Array.from(this.nodes.keys());
      this.links = [];
      for (let i = 0; i < ids.length; i++) {
        for (let j = i + 1; j < ids.length; j++) {
          this.links.push({ source: ids[i], target: ids[j], weight: 0.8 });
        }
      }

      const count = Math.max(1, this.localReservoirs.length);
      const avgEnergy = sumEnergy / count;
      const avgCoherence = sumCoherence / count;

      const mood =
        avgCoherence > 0.84
          ? "HARMONIZING"
          : avgEnergy > 0.7
          ? "DYNAMIC"
          : avgCoherence > 0.7
          ? "BALANCED"
          : "OBSERVANT";

      this.egregore = {
        mood,
        intensity: avgEnergy,
        energy_level: avgEnergy,
        coherence: avgCoherence,
        stability: Math.min(0.99, (avgCoherence + 0.1) * 0.95),
        entropy: Math.max(0.05, 1 - avgCoherence),
      };

      this.updateNetwork();
      this.updateEgregore();
      this.renderMetricValues({
        activeNodes: this.nodes.size,
        coherence: avgCoherence,
        uptimeSeconds: t,
      });

      // Update Oracle Hexagram from live reservoir bit signature
      if (this.localReservoirs[0]) {
        const s = this.localReservoirs[0].core.states;
        const idx =
          ((s[0] > 0 ? 1 : 0) | (s[1] > 0 ? 2 : 0) | (s[2] > 0 ? 4 : 0)) %
          HEXAGRAMS.length;
        const hex = HEXAGRAMS[idx];
        const symEl = document.getElementById("hexagram-symbol");
        const nameEl = document.getElementById("hexagram-name");
        if (symEl) symEl.textContent = hex.symbol;
        if (nameEl) nameEl.textContent = hex.name;
      }
    }

    renderMetricValues({ activeNodes, coherence, uptimeSeconds }) {
      const setTxt = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = val;
      };
      setTxt("total-nodes", String(activeNodes));
      setTxt("sync-rate", `${Math.round(coherence * 100)}%`);
      setTxt("avg-error", Math.max(0, 1 - coherence).toFixed(4));

      const secs = Math.max(0, Math.floor(uptimeSeconds));
      const h = Math.floor(secs / 3600);
      const m = Math.floor((secs % 3600) / 60);
      setTxt("uptime", h > 0 ? `${h}h ${m}m` : `${m}m ${secs % 60}s`);
    }

    renderAnomalies() {
      const list = document.getElementById("anomaly-list");
      if (!list) return;
      list.innerHTML = "";

      if (this.anomalies.length === 0) {
        const item = document.createElement("div");
        item.className = "anomaly-item";
        item.innerHTML =
          '<div>Sin anomalías detectadas</div><div class="anomaly-time">Sistema estable</div>';
        list.appendChild(item);
        return;
      }

      this.anomalies.forEach((a) => {
        const item = document.createElement("div");
        item.className = `anomaly-item${a.severity === "warning" ? " warning" : ""}${
          a.resolved ? " resolved" : ""
        }`;

        const line1 = document.createElement("div");
        line1.textContent = `${a.type} @ ${a.nodeId}: z=${a.zScore.toFixed(2)}`;

        const line2 = document.createElement("div");
        line2.className = "anomaly-time";
        line2.textContent = new Date(a.timestamp).toLocaleTimeString("es-CR");

        item.appendChild(line1);
        item.appendChild(line2);
        list.appendChild(item);
      });
    }

    updateNetwork() {
      if (!this.linkGroup || !this.nodeGroup || !this.simulation) return;
      const nodeArray = Array.from(this.nodes.values());

      const link = this.linkGroup
        .selectAll(".link")
        .data(this.links, (d) => `${d.source.id || d.source}-${d.target.id || d.target}`);

      link.exit().remove();

      const linkEnter = link
        .enter()
        .append("line")
        .attr("class", "link")
        .attr("stroke-dasharray", "5,5");

      this.linkElements = linkEnter.merge(link);

      const node = this.nodeGroup.selectAll(".node").data(nodeArray, (d) => d.id);
      node.exit().remove();

      const nodeEnter = node
        .enter()
        .append("g")
        .attr("class", "node")
        .call(
          d3
            .drag()
            .on("start", (event, d) => {
              if (!event.active) this.simulation.alphaTarget(0.3).restart();
              d.fx = d.x;
              d.fy = d.y;
            })
            .on("drag", (event, d) => {
              d.fx = event.x;
              d.fy = event.y;
            })
            .on("end", (event, d) => {
              if (!event.active) this.simulation.alphaTarget(0);
              d.fx = null;
              d.fy = null;
            })
        );

      nodeEnter.append("circle").attr("r", 16);
      nodeEnter
        .append("text")
        .attr("class", "node-label")
        .attr("dy", 28)
        .attr("text-anchor", "middle");
      nodeEnter.append("title");

      this.nodeElements = nodeEnter.merge(node);
      this.nodeElements.select("circle").attr("fill", (d) => this.getNodeColor(d));
      this.nodeElements.select("text").text((d) => d.name || d.id);
      this.nodeElements
        .select("title")
        .text((d) => `${d.name}\nCoherencia: ${Math.round(d.coherence * 100)}%`);

      this.simulation.nodes(nodeArray);
      this.simulation.force("link").links(this.links);
      this.simulation.alpha(0.22).restart();

      this.simulation.on("tick", () => {
        this.linkElements
          .attr("x1", (d) => d.source.x)
          .attr("y1", (d) => d.source.y)
          .attr("x2", (d) => d.target.x)
          .attr("y2", (d) => d.target.y);

        this.nodeElements.attr("transform", (d) => `translate(${d.x},${d.y})`);
      });
    }

    getNodeColor(node) {
      const colors = {
        RESERVOIR: "#599fff",
        TIMESERIES: "#22d3ee",
        CLASSIFICATION: "#a78bfa",
        ORACLE: "#a78bfa",
        MONITOR: "#10b981",
        LANGUAGE: "#fbbf24",
      };
      return colors[node.domain] || "#599fff";
    }

    updateEgregore() {
      const eg = this.egregore;
      const fillHeight = Math.max(0, Math.min(100, (1 - eg.intensity) * 100));
      const fillEl = document.getElementById("thermo-fill");
      const markerEl = document.getElementById("thermo-marker");
      const moodEl = document.getElementById("mood-display");

      if (fillEl) fillEl.style.height = `${fillHeight}%`;
      if (markerEl) markerEl.style.bottom = `${Math.max(0, Math.min(100, eg.intensity * 100))}%`;
      if (moodEl) {
        moodEl.textContent = eg.mood;
        moodEl.className = `mood-label mood-${eg.mood}`;
      }

      const setTxt = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = val;
      };

      setTxt("energy-level", `${Math.round(eg.energy_level * 100)}%`);
      setTxt("coherence", `${Math.round(eg.coherence * 100)}%`);
      setTxt("stability", `${Math.round(eg.stability * 100)}%`);
      setTxt("entropy", `${Math.round(eg.entropy * 100)}%`);
    }
  }

  if (typeof document !== "undefined") {
    document.addEventListener("DOMContentLoaded", () => {
      if (document.getElementById("network-graph")) {
        global.eonDashboard = new EonDashboard();
      }
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { EonDashboard };
  }
  if (global) {
    global.EonDashboard = EonDashboard;
  }
})(typeof window !== "undefined" ? window : globalThis);
