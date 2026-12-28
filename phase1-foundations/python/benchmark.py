"""
Proyecto Eón - Benchmark Matemático del Núcleo ESN (v2.5)
Demuestra precisión, memoria, estabilidad dinámica y compresión en recursos mínimos.

Benchmarks incluidos:
1. Tamaño del Reservoir (Random vs Ortogonal Cayley) y Capacidad de Memoria (MC)
2. Cuantización Simétrica (8/4/2/1-bit con preservación de cero y ESP) + Adaptativa
3. Plasticidad Sináptica (Hebb, Anti-Hebb, Oja, STDP exponencial, Intrinsic Plasticity)
4. Aprendizaje Online Streaming con U-D Factorized RLS (Bierman-Thornton)
"""

import time
import numpy as np

from esn.esn import EchoStateNetwork, generate_mackey_glass
from esn.memory_tuner import compute_memory_capacity
from esn.streaming_esn import StreamingESN
from quantization.quantizer import QuantizedESN
from quantization.adaptive_quantizer import AdaptiveQuantizer
from plasticity.hebbian import HebbianESN


def format_bytes(bytes_val: float) -> str:
    """Formatea bytes a unidad legible."""
    if bytes_val < 1024:
        return f"{bytes_val:.0f} B"
    if bytes_val < 1024 * 1024:
        return f"{bytes_val / 1024:.2f} KB"
    return f"{bytes_val / (1024 * 1024):.2f} MB"


def benchmark_reservoir_sizes():
    """Benchmark de tamaños de reservoir (aleatorio vs ortogonal de Cayley)."""
    print("\n" + "=" * 78)
    print(" BENCHMARK 1: Tamaño del Reservoir, Topología Cayley y Memory Capacity (MC)")
    print("=" * 78 + "\n")

    data = generate_mackey_glass(3000)
    data = (data - data.mean()) / data.std()
    X = data[:-1].reshape(-1, 1)
    y = data[1:].reshape(-1, 1)

    train_size = 2000
    X_train, X_test = X[:train_size], X[train_size:]
    y_train, y_test = y[:train_size], y[train_size:]

    sizes = [10, 25, 50, 75, 100, 150]
    results = []

    for n_reservoir in sizes:
        for topology in ("random", "orthogonal"):
            t0 = time.perf_counter()
            esn = EchoStateNetwork(
                n_inputs=1,
                n_reservoir=n_reservoir,
                n_outputs=1,
                spectral_radius=0.9,
                topology=topology,
                random_state=42,
            )
            esn.fit(X_train, y_train, washout=100)
            train_ms = (time.perf_counter() - t0) * 1000.0

            esn.reset()
            t1 = time.perf_counter()
            predictions = esn.predict(X_test)
            predict_ms = (time.perf_counter() - t1) * 1000.0

            mse = float(np.mean((predictions - y_test) ** 2))
            mc, _ = compute_memory_capacity(
                esn, n_steps=1000, max_delay=min(40, n_reservoir), washout=100
            )
            memory = esn.get_memory_footprint()

            results.append({
                "n_reservoir": n_reservoir,
                "topology": topology,
                "mse": mse,
                "mc": mc,
                "memory_bytes": memory["total_bytes"],
                "train_time_ms": train_ms,
                "predict_time_ms": predict_ms,
            })

    print(f"{'N':<5} {'Topología':<12} {'MSE':<12} {'MC':<8} {'Memoria':<11} {'Train(ms)':<10} {'Pred(ms)':<10}")
    print("-" * 72)
    for r in results:
        print(
            f"{r['n_reservoir']:<5} {r['topology']:<12} {r['mse']:<12.6f} {r['mc']:<8.2f} "
            f"{format_bytes(r['memory_bytes']):<11} {r['train_time_ms']:<10.1f} {r['predict_time_ms']:<10.1f}"
        )
    return results


def benchmark_quantization():
    """Benchmark de cuantización simétrica con cero exacto y adaptativa."""
    print("\n" + "=" * 78)
    print(" BENCHMARK 2: Cuantización Simétrica (Cero Exacto + ESP) y Adaptativa")
    print("=" * 78 + "\n")

    data = generate_mackey_glass(3000)
    data = (data - data.mean()) / data.std()
    X = data[:-1].reshape(-1, 1)
    y = data[1:].reshape(-1, 1)

    train_size = 2000
    X_train, X_test = X[:train_size], X[train_size:]
    y_train, y_test = y[:train_size], y[train_size:]

    esn = EchoStateNetwork(
        n_inputs=1, n_reservoir=100, n_outputs=1,
        spectral_radius=0.9, random_state=42
    )
    esn.fit(X_train, y_train, washout=100)

    esn.reset()
    pred_base = esn.predict(X_test)
    mse_base = float(np.mean((pred_base - y_test) ** 2))
    mem_base = esn.get_memory_footprint()

    results = [{
        "bits": 64,
        "name": "float64 (base)",
        "mse": mse_base,
        "memory_kb": mem_base["total_kb"],
        "compression": 1.0,
    }]

    for bits in (8, 4, 2, 1):
        q_esn = QuantizedESN(esn, bits=bits, preserve_spectral_radius=True)
        q_esn.reset()
        pred = q_esn.predict(X_test)
        mse = float(np.mean((pred - y_test) ** 2))
        mem = q_esn.get_memory_footprint()
        results.append({
            "bits": bits,
            "name": f"{bits}-bit simétrico" if bits > 1 else "1-bit (L1 óptimo)",
            "mse": mse,
            "memory_kb": mem["theoretical_kb"],
            "compression": mem["compression_ratio"],
        })

    # Cuantización adaptativa con escalas compartidas por tier
    aq = AdaptiveQuantizer(esn)
    aq.compute_importance(X_test[:500])
    aq_esn = aq.quantize_adaptive()
    aq_esn.reset()
    pred_aq = aq_esn.predict(X_test)
    mse_aq = float(np.mean((pred_aq - y_test) ** 2))
    results.append({
        "bits": 0,
        "name": "Adaptativa (tier)",
        "mse": mse_aq,
        "memory_kb": aq.stats.quantized_bytes / 1024.0,
        "compression": aq.stats.compression_ratio,
    })

    print(f"{'Esquema':<22} {'MSE':<12} {'Memoria (KB)':<14} {'Compresión':<12}")
    print("-" * 64)
    for r in results:
        print(f"{r['name']:<22} {r['mse']:<12.6f} {r['memory_kb']:<14.2f} {r['compression']:<10.2f}x")
    return results


def benchmark_plasticity():
    """Benchmark comparativo de las 5 reglas de plasticidad."""
    print("\n" + "=" * 78)
    print(" BENCHMARK 3: Plasticidad Sináptica e Intrínseca + U-D Streaming RLS")
    print("=" * 78 + "\n")

    data = generate_mackey_glass(3000)
    data = (data - data.mean()) / data.std()
    X = data[:-1].reshape(-1, 1)
    y = data[1:].reshape(-1, 1)

    train_size, adapt_size = 1500, 500
    X_train, X_adapt, X_test = (
        X[:train_size],
        X[train_size:train_size + adapt_size],
        X[train_size + adapt_size:],
    )
    y_train, y_adapt, y_test = (
        y[:train_size],
        y[train_size:train_size + adapt_size],
        y[train_size + adapt_size:],
    )

    results = []
    esn = EchoStateNetwork(
        n_inputs=1, n_reservoir=100, n_outputs=1,
        spectral_radius=0.9, random_state=42
    )
    esn.fit(X_train, y_train, washout=100)
    esn.reset()
    mse = float(np.mean((esn.predict(X_test) - y_test) ** 2))
    results.append({"name": "ESN Estándar", "mse": mse, "adaptations": 0})

    for ptype in ("hebbian", "anti_hebbian", "oja", "stdp", "intrinsic"):
        esn_p = HebbianESN(
            n_inputs=1, n_reservoir=100, n_outputs=1,
            spectral_radius=0.9, learning_rate=0.0001,
            plasticity_type=ptype, random_state=42
        )
        # Protocolo canónico: auto-organización no supervisada del reservoir -> lectura Ridge
        esn_p.adapt_online(X_adapt)
        esn_p.fit(X_train, y_train, washout=100)
        esn_p.reset()
        mse_p = float(np.mean((esn_p.predict(X_test) - y_test) ** 2))
        results.append({
            "name": f"ESN + {ptype}",
            "mse": mse_p,
            "adaptations": esn_p.get_adaptation_stats()["total_adaptations"],
        })

    # U-D Factorized Streaming RLS
    s_esn = StreamingESN(
        n_inputs=1, n_reservoir=100, n_outputs=1,
        spectral_radius=0.9, forgetting_factor=0.998,
        use_ud_factorization=True, random_state=42
    )
    s_esn.fit(X_train, y_train, washout=100)
    s_esn.stream_fit(X_adapt, y_adapt)
    mse_s = float(np.mean((s_esn.predict(X_test) - y_test) ** 2))
    results.append({
        "name": "StreamingESN (U-D RLS)",
        "mse": mse_s,
        "adaptations": s_esn._online_updates,
    })

    print(f"{'Modelo':<26} {'MSE':<12} {'Adaptaciones':<14}")
    print("-" * 54)
    for r in results:
        print(f"{r['name']:<26} {r['mse']:<12.6f} {r['adaptations']:<14}")
    return results


def main():
    print("=" * 78)
    print("  PROYECTO EÓN — BENCHMARK MATEMÁTICO DEL NÚCLEO (v2.5)")
    print("=" * 78)
    benchmark_reservoir_sizes()
    benchmark_quantization()
    benchmark_plasticity()


if __name__ == "__main__":
    main()
