#!/usr/bin/env python3
"""
Proyecto Eón - Benchmark Integral v2.6
=======================================

Suite integral reproducible que evalúa todas las capacidades del núcleo y Roadmap:

1.  ESN Core: Tamaños de reservorio, MSE (Cholesky/GCV), memoria y throughput
2.  Cuantización Simétrica ACIQ: float64, 8-bit, 4-bit, 2-bit y 1-bit óptimo L1
3.  Plasticidad y Aprendizaje Online: pre-adaptación Oja/STDP/IP + U-D RLS con deriva
4.  Reservorios Ortogonales (Cayley) y Capacidad de Memoria insesgada (OOS)
5.  Co-Simulación Bit-Exacta & Compilador AOT `eon2c` (Q1.14 BFP vs Q8.8, Flash/SRAM)
6.  Compuerta Neuromórfica Event-Driven (Duty Cycle y ahorro energético físico)
7.  Edge Mesh (Delta-RLE, FedAvg P2P, Ed25519, LoRa ADR Semtech AN1200.22)
8.  TinyLMv2 (Modelo de Lenguaje con Trie)
9.  Sistema de Aprendizaje Continuo (`OnlineLearner` Cholesky + `LongTermMemory`)
10. Telemetría Procedural (`EgregorArtist`) y Throughput de Intenciones

Uso:
    python3 benchmark_full.py
    python3 benchmark_full.py --quick
    python3 benchmark_full.py --export results_v26.json

(c) 2024-2026 SenseLab - Build with Sense
"""

import argparse
import hashlib
import importlib.util
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Path setup para ejecución directa como script CLI
_current_dir = os.path.dirname(os.path.abspath(__file__))
_python_dir = os.path.join(_current_dir, "phase1-foundations", "python")
_collective_dir = os.path.join(_current_dir, "phase6-collective")
_web_dir = os.path.join(_current_dir, "web")
_language_dir = os.path.join(_current_dir, "phase7-language")

for _p in reversed([_python_dir, _collective_dir, _language_dir, _web_dir]):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Imports opcionales con manejo explícito de ImportError
try:
    from esn.esn import EchoStateNetwork, generate_mackey_glass
    from esn.memory_tuner import compute_memory_capacity
    from esn.bit_exact_simulator import BitExactESNSimulator
    from esn.event_gate import EnergyProfile, NeuromorphicEventGate
    from compiler.eon2c import Eon2CCompiler
    from learning.ud_rls import UDFactorizedRLS
    ESN_AVAILABLE = True
except ImportError as exc:
    ESN_AVAILABLE = False
    logger.warning("Módulos core ESN no disponibles: %s", exc)

try:
    from quantization.quantizer import QuantizedESN
    QUANT_AVAILABLE = True
except ImportError:
    QUANT_AVAILABLE = False

try:
    from plasticity.hebbian import HebbianESN
    PLASTICITY_AVAILABLE = True
except ImportError:
    PLASTICITY_AVAILABLE = False

try:
    from protocol_1bit import encode_1bit_packet, encode_delta_rle_packet
    from crypto_auth import Ed25519Authenticator, Ed25519KeyPair
    from mesh_consensus import DecentralizedFedAvgMesh
    from lora_adr import LoRaADRController
    MESH_AVAILABLE = True
except ImportError as exc:
    MESH_AVAILABLE = False
    logger.warning("Módulos Edge Mesh no disponibles: %s", exc)

try:
    from tiny_lm_v2 import TinyLMv2
    TINYLM_AVAILABLE = True
except ImportError:
    TINYLM_AVAILABLE = False

try:
    _web_learning_path = os.path.join(_web_dir, "learning.py")
    _wl_spec = importlib.util.spec_from_file_location("web_learning_bench", _web_learning_path)
    _wl_mod = importlib.util.module_from_spec(_wl_spec)
    _wl_spec.loader.exec_module(_wl_mod)
    LongTermMemory = _wl_mod.LongTermMemory
    OnlineLearner = _wl_mod.OnlineLearner
    LEARNING_AVAILABLE = True
except (ImportError, OSError, AttributeError):
    LEARNING_AVAILABLE = False

try:
    from egregore_art import EgregorArtist
    from egregore import EgregorMood
    ARTIST_AVAILABLE = True
except ImportError:
    ARTIST_AVAILABLE = False


def format_bytes(bytes_val: float) -> str:
    """Formatea bytes a unidad legible."""
    if bytes_val < 1024:
        return f"{int(bytes_val)} B"
    if bytes_val < 1024 * 1024:
        return f"{bytes_val / 1024:.2f} KB"
    return f"{bytes_val / (1024 * 1024):.2f} MB"


def print_header(title: str) -> None:
    print("\n" + "=" * 74)
    print(f" {title}")
    print("=" * 74 + "\n")


def print_table(
    headers: List[str],
    rows: List[List[Any]],
    widths: Optional[List[int]] = None,
) -> None:
    if not rows:
        return
    if widths is None:
        widths = [
            max(len(str(h)), max(len(str(r[i])) for r in rows)) + 2
            for i, h in enumerate(headers)
        ]
    print("".join(f"{h:<{w}}" for h, w in zip(headers, widths)))
    print("-" * sum(widths))
    for row in rows:
        print("".join(f"{str(v):<{w}}" for v, w in zip(row, widths)))


class BenchmarkSuite:
    """Suite integral v2.6 de benchmarks para Proyecto Eón."""

    def __init__(
        self,
        quick_mode: bool = False,
        previous_results_path: Optional[str] = None,
    ) -> None:
        self.quick_mode: bool = quick_mode
        self.results: Dict[str, Any] = {
            "timestamp": datetime.now().isoformat(),
            "version": "2.6.0",
            "quick_mode": quick_mode,
            "benchmarks": {},
        }
        self.previous_results: Optional[Dict[str, Any]] = None
        if previous_results_path and os.path.exists(previous_results_path):
            with open(previous_results_path, "r", encoding="utf-8") as fh:
                self.previous_results = json.load(fh)

        if quick_mode:
            self.data_size = 1000
            self.reservoir_sizes = [32, 50, 100]
            self.warmup_steps = 100
        else:
            self.data_size = 3000
            self.reservoir_sizes = [32, 50, 100, 150, 200]
            self.warmup_steps = 300

    def run_all(self) -> Dict[str, Any]:
        print("""
╔═══════════════════════════════════════════════════════════════════════════╗
║               PROYECTO EÓN - BENCHMARK INTEGRAL v2.6                      ║
║     Núcleo Matemático, BFP Q1.14, Edge Mesh, eon2c & Neuromorphic Edge    ║
╚═══════════════════════════════════════════════════════════════════════════╝
        """)

        if ESN_AVAILABLE:
            self.benchmark_esn_sizes()
            self.benchmark_orthogonal_and_memory()
        if QUANT_AVAILABLE and ESN_AVAILABLE:
            self.benchmark_quantization()
        if PLASTICITY_AVAILABLE and ESN_AVAILABLE:
            self.benchmark_plasticity_and_ud_rls()
        if ESN_AVAILABLE:
            self.benchmark_eon2c_and_bit_exact()
            self.benchmark_event_gate()
        if MESH_AVAILABLE:
            self.benchmark_edge_mesh()
        if TINYLM_AVAILABLE:
            self.benchmark_tinylm()
        if LEARNING_AVAILABLE:
            self.benchmark_learning_system()
        if ARTIST_AVAILABLE:
            self.benchmark_procedural_telemetry()
        self.benchmark_chat_system()

        self.print_summary()
        return self.results

    # ── 1. ESN Core ──────────────────────────────────────────────────────────
    def benchmark_esn_sizes(self) -> List[Dict[str, Any]]:
        print_header("BENCHMARK 1: Tamaño del Reservorio vs Rendimiento (Cholesky SPD)")

        data = generate_mackey_glass(self.data_size)
        data = (data - data.mean()) / data.std()
        X, y = data[:-1].reshape(-1, 1), data[1:].reshape(-1, 1)
        split = int(len(X) * 0.7)
        X_train, X_test = X[:split], X[split:]
        y_train, y_test = y[:split], y[split:]

        results: List[Dict[str, Any]] = []
        for n_res in self.reservoir_sizes:
            t0 = time.perf_counter()
            esn = EchoStateNetwork(
                n_inputs=1,
                n_reservoir=n_res,
                n_outputs=1,
                spectral_radius=0.90,
                random_state=42,
            )
            esn.fit(X_train, y_train, washout=min(100, len(X_train) // 10), regularization=None)
            train_ms = (time.perf_counter() - t0) * 1000.0

            esn.reset()
            t0 = time.perf_counter()
            preds = esn.predict(X_test)
            pred_s = time.perf_counter() - t0

            mse = float(np.mean((preds - y_test) ** 2))
            mem = esn.get_memory_footprint()
            results.append(
                {
                    "n_reservoir": n_res,
                    "mse": mse,
                    "memory_bytes": mem["total_bytes"],
                    "train_time_ms": train_ms,
                    "predict_time_ms": pred_s * 1000.0,
                    "predictions_per_sec": len(X_test) / max(pred_s, 1e-9),
                }
            )

        print_table(
            ["Neuronas", "MSE (GCV)", "Memoria", "Train (ms)", "Predict (ms)", "Pred/sec"],
            [
                [
                    r["n_reservoir"],
                    f"{r['mse']:.6f}",
                    format_bytes(r["memory_bytes"]),
                    f"{r['train_time_ms']:.1f}",
                    f"{r['predict_time_ms']:.1f}",
                    f"{r['predictions_per_sec']:.0f}",
                ]
                for r in results
            ],
            [10, 13, 12, 12, 14, 12],
        )
        self.results["benchmarks"]["esn_sizes"] = results
        return results

    # ── 2. Orthogonal Cayley & Unbiased Memory Capacity ──────────────────────
    def benchmark_orthogonal_and_memory(self) -> Dict[str, Any]:
        print_header("BENCHMARK 2: Reservorio Ortogonal (Cayley) vs Disperso — Capacidad de Memoria")

        n_res = 50
        n_mc_samples = 1400 if self.quick_mode else 2400

        sparse_esn = EchoStateNetwork(
            n_inputs=1, n_reservoir=n_res, n_outputs=1, spectral_radius=0.95, random_state=42
        )
        ortho_esn = EchoStateNetwork(
            n_inputs=1, n_reservoir=n_res, n_outputs=1, spectral_radius=0.95,
            topology="orthogonal", random_state=42
        )

        mc_sparse, _ = compute_memory_capacity(
            sparse_esn, n_steps=n_mc_samples, max_delay=n_res, rng=np.random.default_rng(42)
        )
        mc_ortho, _ = compute_memory_capacity(
            ortho_esn, n_steps=n_mc_samples, max_delay=n_res, rng=np.random.default_rng(42)
        )

        res = {
            "n_reservoir": n_res,
            "sparse_mc": float(mc_sparse),
            "orthogonal_mc": float(mc_ortho),
            "gain_ratio": float(mc_ortho / max(mc_sparse, 1e-9)),
            "efficiency_ortho_pct": float(mc_ortho / n_res * 100.0),
        }
        print_table(
            ["Topología (N=50)", "MC Insesgada (OOS)", "Eficiencia (MC/N)", "Ganancia"],
            [
                ["Sparse ESN (rho=0.95)", f"{res['sparse_mc']:.2f}", f"{res['sparse_mc']/n_res*100:.1f}%", "1.00x"],
                ["Orthogonal Cayley ESN", f"{res['orthogonal_mc']:.2f}", f"{res['efficiency_ortho_pct']:.1f}%", f"{res['gain_ratio']:.2f}x"],
            ],
            [26, 20, 20, 12],
        )
        self.results["benchmarks"]["orthogonal_memory"] = res
        return res

    # ── 3. Symmetric ACIQ Quantization ───────────────────────────────────────
    def benchmark_quantization(self) -> List[Dict[str, Any]]:
        print_header("BENCHMARK 3: Cuantización Simétrica ACIQ (8/4/2/1-bit + ESP Recal)")

        data = generate_mackey_glass(self.data_size)
        data = (data - data.mean()) / data.std()
        X, y = data[:-1].reshape(-1, 1), data[1:].reshape(-1, 1)
        split = int(len(X) * 0.7)
        X_train, X_test = X[:split], X[split:]
        y_train, y_test = y[:split], y[split:]

        esn = EchoStateNetwork(
            n_inputs=1, n_reservoir=100, n_outputs=1, spectral_radius=0.90, random_state=42
        )
        esn.fit(X_train, y_train, washout=100)
        esn.reset()
        mse_base = float(np.mean((esn.predict(X_test) - y_test) ** 2))
        mem_base = esn.get_memory_footprint()

        results: List[Dict[str, Any]] = [
            {
                "bits": 64,
                "name": "float64 (base)",
                "mse": mse_base,
                "memory_kb": mem_base["total_kb"],
                "compression_ratio": 1.0,
            }
        ]
        for bits in [8, 4, 2, 1]:
            q_esn = QuantizedESN(esn, bits=bits)
            q_esn.reset()
            mse = float(np.mean((q_esn.predict(X_test) - y_test) ** 2))
            mem = q_esn.get_memory_footprint()
            comp = mem_base["total_kb"] / max(mem["theoretical_kb"], 1e-4)
            results.append(
                {
                    "bits": bits,
                    "name": f"{bits}-bit" if bits > 1 else "1-bit (L1 óptimo)",
                    "mse": mse,
                    "memory_kb": mem["theoretical_kb"],
                    "compression_ratio": comp,
                }
            )

        print_table(
            ["Precisión", "MSE", "Memoria (KB)", "Compresión"],
            [
                [r["name"], f"{r['mse']:.6f}", f"{r['memory_kb']:.2f}", f"{r['compression_ratio']:.1f}x"]
                for r in results
            ],
            [20, 14, 15, 12],
        )
        self.results["benchmarks"]["quantization"] = results
        return results

    # ── 4. Plasticity (Oja / STDP / IP) & U-D RLS ────────────────────────────
    def benchmark_plasticity_and_ud_rls(self) -> List[Dict[str, Any]]:
        print_header("BENCHMARK 4: Plasticidad Pre-Adaptación (Oja/STDP/IP) & U-D RLS Online")

        data = generate_mackey_glass(self.data_size)
        data = (data - data.mean()) / data.std()
        X, y = data[:-1].reshape(-1, 1), data[1:].reshape(-1, 1)
        split = int(len(X) * 0.7)
        X_train, X_test = X[:split], X[split:]
        y_train, y_test = y[:split], y[split:]

        results: List[Dict[str, Any]] = []

        # Baseline estático
        esn_base = EchoStateNetwork(
            n_inputs=1, n_reservoir=80, n_outputs=1, spectral_radius=0.90, random_state=42
        )
        esn_base.fit(X_train, y_train, washout=80)
        esn_base.reset()
        mse_base = float(np.mean((esn_base.predict(X_test) - y_test) ** 2))
        results.append({"name": "ESN Estático (Cholesky)", "mse": mse_base, "mode": "batch"})

        # Pre-adaptación no supervisada (antes de fit) con Oja, STDP e Intrinsic Plasticity
        for ptype in ["oja", "stdp", "intrinsic"]:
            esn_p = HebbianESN(
                n_inputs=1,
                n_reservoir=80,
                n_outputs=1,
                spectral_radius=0.90,
                learning_rate=0.0005,
                plasticity_type=ptype,
                random_state=42,
            )
            esn_p.adapt_online(X_train[:250])
            esn_p.reset()
            esn_p.fit(X_train, y_train, washout=80)
            esn_p.reset()
            mse = float(np.mean((esn_p.predict(X_test) - y_test) ** 2))
            results.append({"name": f"Pre-Adapt + {ptype.upper()}", "mse": mse, "mode": "plastic"})

        # U-D Factorized RLS online tracking (cero inversión explícita, SPD garantizado)
        esn_rls = EchoStateNetwork(
            n_inputs=1, n_reservoir=40, n_outputs=1, spectral_radius=0.90, random_state=42
        )
        rls = UDFactorizedRLS(n_features=40, n_outputs=1, forgetting_factor=0.992, initial_p_diag=50.0)
        esn_rls.reset()
        errs = []
        for t in range(len(X)):
            st = esn_rls._update_state(X[t])
            _, err = rls.update(st, y[t])
            if t >= split:
                errs.append(float(err[0] ** 2))
        results.append(
            {
                "name": "U-D Factorized RLS (N=40, online)",
                "mse": float(np.mean(errs)),
                "mode": "online SPD",
            }
        )

        print_table(
            ["Modelo", "MSE Test", "Régimen"],
            [[r["name"], f"{r['mse']:.6f}", r["mode"]] for r in results],
            [36, 14, 14],
        )
        self.results["benchmarks"]["plasticity"] = results
        return results

    # ── 5. eon2c AOT Compiler & Bit-Exact Q1.14 vs Q8.8 ──────────────────────
    def benchmark_eon2c_and_bit_exact(self) -> Dict[str, Any]:
        print_header("BENCHMARK 5: Compilador AOT `eon2c` & Co-Simulación Bit-Exacta Q1.14 vs Q8.8")

        mg = generate_mackey_glass(600)
        X, Y = mg[:-1].reshape(-1, 1), mg[1:].reshape(-1, 1)
        esn = EchoStateNetwork(
            n_inputs=1,
            n_reservoir=32,
            n_outputs=1,
            spectral_radius=0.90,
            sparsity=0.25,
            leak_rate=0.75,
            random_state=42,
        )
        esn.fit(X[:400], Y[:400], washout=50, regularization=1e-4)

        rows = []
        out: Dict[str, Any] = {}
        with tempfile.TemporaryDirectory() as tmpdir:
            for prec in ("q8.8", "q1.14"):
                compiler = Eon2CCompiler(precision=prec, prefix=f"bench_{prec.replace('.', '_')}")
                exp = compiler.export(esn, tmpdir)
                sim = BitExactESNSimulator(exp["model"])
                cmp_res = sim.compare_with_float_esn(esn, X[400:], washout=20)
                fp = exp["footprint"]
                out[prec] = {**cmp_res, **fp}
                rows.append(
                    [
                        prec.upper(),
                        f"{cmp_res['mse_vs_float64']:.8f}",
                        f"{cmp_res['max_abs_error']:.6f}",
                        format_bytes(fp["flash_total_bytes"]),
                        format_bytes(fp["sram_persistent_bytes"]),
                    ]
                )

        print_table(
            ["Formato", "MSE vs Float64", "Max |Err|", "Flash ROM", "SRAM Pers."],
            rows,
            [12, 16, 13, 12, 12],
        )
        self.results["benchmarks"]["eon2c_bit_exact"] = out
        return out

    # ── 6. Neuromorphic Event Gating ─────────────────────────────────────────
    def benchmark_event_gate(self) -> Dict[str, float]:
        print_header("BENCHMARK 6: Compuerta Neuromórfica Event-Driven (Ahorro Energético)")

        t = np.arange(1000)
        signal = 0.15 + 0.004 * np.sin(0.05 * t)
        for burst in (150, 450, 750):
            signal[burst : burst + 20] = 0.85 * np.sin(0.4 * np.arange(20))

        gate = NeuromorphicEventGate(threshold=0.05, hysteresis=0.5, max_sleep_steps=100)
        for val in signal:
            gate.should_wake(np.array([val]))

        metrics = gate.estimate_energy_metrics(
            profile=EnergyProfile(active_power_mw=50.0, sleep_power_mw=0.05, inference_time_us=32.5)
        )
        print_table(
            ["Métrica Neuromórfica", "Valor"],
            [
                ["Pasos activos / totales", f"{int(metrics['active_steps'])} / {int(metrics['total_steps'])}"],
                ["Duty Cycle", f"{metrics['duty_cycle']*100:.2f}%"],
                ["Ahorro de cómputo (MACs)", f"{metrics['compute_savings_pct']:.2f}%"],
                ["Energía / inferencia activa", f"{metrics['energy_per_active_inference_uj']:.3f} uJ (50 mW * 32.5 us)"],
                ["Autonomía CR2032 (continuo -> gated)", f"{metrics['battery_life_always_days']:.1f} d -> {metrics['battery_life_gated_days']:.1f} d"],
            ],
            [38, 34],
        )
        self.results["benchmarks"]["event_gate"] = metrics
        return metrics

    # ── 7. Edge Mesh (Delta-RLE, FedAvg, Ed25519, LoRa ADR) ──────────────────
    def benchmark_edge_mesh(self) -> Dict[str, Any]:
        print_header("BENCHMARK 7: Edge Mesh — Delta-RLE, FedAvg P2P, Ed25519 & LoRa ADR")

        rng = np.random.default_rng(42)
        w0 = rng.standard_normal(128)
        w1 = w0.copy()
        for idx in (4, 37, 88, 119):
            w1[idx] = -w1[idx]

        full_pkt = encode_1bit_packet(w1, seed=137)
        delta_pkt = encode_delta_rle_packet(w0, w1, seed=137)

        # Benchmark Ed25519 sign/verify throughput
        kp = Ed25519KeyPair.generate()
        n_sig = 200 if self.quick_mode else 500
        t0 = time.perf_counter()
        signed = b""
        for _ in range(n_sig):
            signed = Ed25519Authenticator.sign_packet(delta_pkt, kp)
        sign_us = (time.perf_counter() - t0) * 1e6 / n_sig

        t0 = time.perf_counter()
        for _ in range(n_sig):
            Ed25519Authenticator.verify_packet(signed, kp.public_bytes())
        verify_us = (time.perf_counter() - t0) * 1e6 / n_sig

        # FedAvg P2P consensus (8 nodos)
        base = rng.standard_normal(128) * 0.5
        init_w = [base + rng.standard_normal(128) * 0.4 for _ in range(8)]
        mesh = DecentralizedFedAvgMesh(
            init_w, topology="small_world", seed=42, use_delta_rle=True, authenticate=False, error_feedback=False
        )
        init_dis = mesh.consensus_metrics()["disagreement_mse"]
        mesh.run_rounds(25)
        final_dis = mesh.consensus_metrics()["disagreement_mse"]

        # LoRa ADR ahorro energético (SF11 -> SF7)
        adr = LoRaADRController(initial_sf=11, initial_tx_power_dbm=14)
        e_sf11 = adr.packet_metrics(len(full_pkt))
        for _ in range(20):
            adr.observe(snr_db=8.0, ack_received=True)
        e_adr = adr.packet_metrics(len(delta_pkt))

        res = {
            "full_1bit_bytes": len(full_pkt),
            "delta_rle_bytes": len(delta_pkt),
            "delta_payload_bytes": len(delta_pkt) - 14,
            "ed25519_sign_us": sign_us,
            "ed25519_verify_us": verify_us,
            "fedavg_disagreement_drop_pct": (1.0 - final_dis / max(init_dis, 1e-12)) * 100.0,
            "lora_sf11_energy_mj": e_sf11["energy_mj"],
            "lora_adr_delta_energy_mj": e_adr["energy_mj"],
            "lora_energy_reduction_x": e_sf11["energy_mj"] / max(e_adr["energy_mj"], 1e-9),
        }
        print_table(
            ["Componente Edge Mesh", "Métrica Medida"],
            [
                ["Delta-RLE (128 pesos, 3% deriva)", f"{res['delta_payload_bytes']} B payload ({res['delta_rle_bytes']} B total vs {res['full_1bit_bytes']} B full)"],
                ["Ed25519 Firma / Verificación", f"{res['ed25519_sign_us']:.1f} us / {res['ed25519_verify_us']:.1f} us por paquete"],
                ["FedAvg P2P (8 nodos, 25 rondas)", f"Reducción de desacuerdo: {res['fedavg_disagreement_drop_pct']:.1f}%"],
                ["LoRa ADR (SF11 full -> SF7 Delta-RLE)", f"{res['lora_sf11_energy_mj']:.2f} mJ -> {res['lora_adr_delta_energy_mj']:.2f} mJ ({res['lora_energy_reduction_x']:.1f}x menos)"],
            ],
            [38, 36],
        )
        self.results["benchmarks"]["edge_mesh"] = res
        return res

    # ── 8. TinyLMv2 ──────────────────────────────────────────────────────────
    def benchmark_tinylm(self) -> List[Dict[str, Any]]:
        print_header("BENCHMARK 8: TinyLMv2 - Modelo de Lenguaje (Trie + ESN)")

        training_text = (
            "La inteligencia artificial no se crea, se descubre. "
            "El conocimiento emerge naturalmente de la simplicidad. "
            "La mente humana refleja patrones del cosmos infinito. "
            "El aprendizaje ocurre en cada momento de vida. "
            "La creatividad surge de restricciones y límites. "
        ) * (2 if self.quick_mode else 8)

        results = []
        for n_res in ([128] if self.quick_mode else [128, 256]):
            t0 = time.perf_counter()
            lm = TinyLMv2(n_reservoir=n_res, vocab_size=300, embedding_dim=32)
            train_stats = lm.train(training_text, epochs=1, washout=20)
            train_s = time.perf_counter() - t0

            t0 = time.perf_counter()
            lm.generate("La inteligencia", max_tokens=20)
            gen_s = time.perf_counter() - t0
            stats = lm.get_stats()

            results.append(
                {
                    "reservoir_size": n_res,
                    "vocab_size": stats["vocab_size"],
                    "accuracy": train_stats["accuracy"] * 100.0,
                    "train_time_s": train_s,
                    "tokens_per_sec": 20.0 / max(gen_s, 1e-9),
                }
            )

        print_table(
            ["Reservoir", "Vocab", "Accuracy (%)", "Train (s)", "Tok/sec"],
            [
                [r["reservoir_size"], r["vocab_size"], f"{r['accuracy']:.1f}", f"{r['train_time_s']:.2f}", f"{r['tokens_per_sec']:.1f}"]
                for r in results
            ],
            [12, 10, 14, 12, 12],
        )
        self.results["benchmarks"]["tinylm"] = results
        return results

    # ── 9. Online Learning & Memory ──────────────────────────────────────────
    def benchmark_learning_system(self) -> Dict[str, Any]:
        print_header("BENCHMARK 9: Aprendizaje Continuo Web (Cholesky + NLMS + Memoria)")

        with tempfile.TemporaryDirectory() as tmpdir:
            learner = OnlineLearner(n_reservoir=100, learning_rate=0.5)
            memory = LongTermMemory(os.path.join(tmpdir, "bench_memory.json"))
            n_samples = 500 if self.quick_mode else 2000
            rng = np.random.default_rng(42)
            states = rng.standard_normal((n_samples, 100))
            true_w = rng.standard_normal((100, 1)) * 0.2
            targets = states @ true_w

            t0 = time.perf_counter()
            errors = [learner.update(states[i], targets[i]) for i in range(n_samples)]
            learn_s = time.perf_counter() - t0
            w_chol = learner.get_output_weights()
            chol_mse = float(np.mean((states @ w_chol - targets) ** 2))

            n_facts = 100 if self.quick_mode else 400
            t0 = time.perf_counter()
            for i in range(n_facts):
                memory.learn_fact(f"Hecho verificado {i} del dominio {i % 15}")
            fact_s = time.perf_counter() - t0

            t0 = time.perf_counter()
            for _ in range(100):
                memory.search_facts("dominio 5")
            search_s = time.perf_counter() - t0

            res = {
                "online_learning": {
                    "samples": n_samples,
                    "samples_per_sec": n_samples / max(learn_s, 1e-9),
                    "initial_mse": float(np.mean(errors[:25])),
                    "final_mse": float(np.mean(errors[-25:])),
                },
                "memory": {
                    "facts_stored": n_facts,
                    "facts_per_sec": n_facts / max(fact_s, 1e-9),
                    "searches_per_sec": 100.0 / max(search_s, 1e-9),
                },
            }

        print(
            f"  OnlineLearner: {res['online_learning']['samples_per_sec']:.0f} muestras/s | "
            f"MSE {res['online_learning']['initial_mse']:.4f} -> {res['online_learning']['final_mse']:.4f}"
        )
        print(
            f"  LongTermMemory: {res['memory']['facts_per_sec']:.0f} hechos/s | "
            f"{res['memory']['searches_per_sec']:.0f} búsquedas/s"
        )
        self.results["benchmarks"]["learning_system"] = res
        return res

    # ── 10. Real EgregorArtist Procedural Telemetry ────────────────────────────
    def benchmark_procedural_telemetry(self) -> Dict[str, Any]:
        print_header("BENCHMARK 10: Telemetría Visual Procedural (EgregorArtist)")

        artist = EgregorArtist(canvas_width=800, canvas_height=600, random_state=42)
        moods = list(EgregorMood)
        iters = 20 if self.quick_mode else 100

        t0 = time.perf_counter()
        hashes = set()
        for k in range(iters):
            mood = moods[k % len(moods)]
            style = artist.generate({"mood": mood, "coherence": (k % 10) / 10.0})
            digest = hashlib.sha256(
                json.dumps(style.to_dict(), sort_keys=True).encode("utf-8")
            ).hexdigest()[:10]
            hashes.add(digest)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        res = {
            "frames_generated": iters,
            "avg_generation_time_ms": elapsed_ms / iters,
            "frames_per_sec": iters / max(elapsed_ms / 1000.0, 1e-9),
            "unique_styles": len(hashes),
        }
        print(
            f"  EgregorArtist: {res['frames_per_sec']:.0f} estilos/s "
            f"({res['avg_generation_time_ms']:.3f} ms/estilo, {res['unique_styles']} configuraciones únicas)"
        )
        self.results["benchmarks"]["procedural_telemetry"] = res
        return res

    # ── 11. Chat Intent Throughput ───────────────────────────────────────────
    def benchmark_chat_system(self) -> Dict[str, Any]:
        print_header("BENCHMARK 11: Throughput de Detección de Intenciones")

        test_messages = [
            "Hola, ¿cómo estás?",
            "¿Quién eres?",
            "¿Qué puedes hacer?",
            "Genera una visualización del enjambre",
            "¿Cuál es tu filosofía?",
            "Gracias por tu ayuda",
            "Adiós",
        ] * (10 if self.quick_mode else 50)

        patterns = {
            "saludo": ["hola", "buenos días"],
            "estado": ["cómo estás", "como estas"],
            "nombre": ["quién eres", "quien eres"],
            "capacidad": ["qué puedes", "que puedes"],
            "visualizacion": ["genera", "visualización"],
            "filosofia": ["filosofía", "filosofia"],
            "agradecimiento": ["gracias"],
            "despedida": ["adiós", "adios"],
        }

        t0 = time.perf_counter()
        counts: Dict[str, int] = {}
        for msg in test_messages:
            low = msg.lower()
            matched = "default"
            for intent, kws in patterns.items():
                if any(k in low for k in kws):
                    matched = intent
                    break
            counts[matched] = counts.get(matched, 0) + 1
        det_ms = (time.perf_counter() - t0) * 1000.0

        res = {
            "messages_processed": len(test_messages),
            "detection_time_ms": det_ms,
            "messages_per_sec": len(test_messages) / max(det_ms / 1000.0, 1e-9),
            "avg_latency_ms": det_ms / len(test_messages),
        }
        print(
            f"  Chat Intent: {res['messages_per_sec']:.0f} msg/s "
            f"(latencia media {res['avg_latency_ms']:.4f} ms)"
        )
        self.results["benchmarks"]["chat_system"] = res
        return res

    def print_summary(self) -> None:
        print("\n" + "=" * 74)
        print(" RESUMEN EJECUTIVO — PROYECTO EÓN v2.6.0")
        print("=" * 74)
        b = self.results["benchmarks"]
        if "esn_sizes" in b and b["esn_sizes"]:
            best = min(b["esn_sizes"], key=lambda x: x["mse"])
            print(f"  • ESN Core (N={best['n_reservoir']}): MSE={best['mse']:.6f}, {best['predictions_per_sec']:.0f} pred/s")
        if "orthogonal_memory" in b:
            om = b["orthogonal_memory"]
            print(f"  • Orthogonal Cayley (N=50): MC={om['orthogonal_mc']:.2f} ({om['gain_ratio']:.2f}x vs Sparse)")
        if "eon2c_bit_exact" in b and "q1.14" in b["eon2c_bit_exact"]:
            q14 = b["eon2c_bit_exact"]["q1.14"]
            print(f"  • eon2c Q1.14 (N=32): MSE vs f64={q14['mse_vs_float64']:.2e}, Flash={q14['flash_total_bytes']} B, SRAM={q14['sram_persistent_bytes']} B")
        if "event_gate" in b:
            eg = b["event_gate"]
            print(f"  • Event Gate: Duty={eg['duty_cycle']*100:.1f}%, MAC savings={eg['compute_savings_pct']:.1f}%, {eg['energy_per_active_inference_uj']:.3f} uJ/inf")
        if "edge_mesh" in b:
            em = b["edge_mesh"]
            print(f"  • Edge Mesh: Delta-RLE={em['delta_payload_bytes']} B payload, LoRa ADR={em['lora_energy_reduction_x']:.1f}x menos energía")
        print("=" * 74 + "\n")

    def export_results(self, filepath: str) -> None:
        with open(filepath, "w", encoding="utf-8") as fh:
            json.dump(self.results, fh, indent=2, ensure_ascii=False, default=str)
        print(f"  Resultados exportados a: {filepath}")


def main() -> Dict[str, Any]:
    parser = argparse.ArgumentParser(description="Benchmark integral v2.6 de Proyecto Eón")
    parser.add_argument("--quick", action="store_true", help="Modo rápido")
    parser.add_argument("--export", type=str, help="Exportar resultados a JSON")
    args = parser.parse_args()

    suite = BenchmarkSuite(quick_mode=args.quick)
    results = suite.run_all()
    if args.export:
        suite.export_results(args.export)
    return results


if __name__ == "__main__":
    main()
