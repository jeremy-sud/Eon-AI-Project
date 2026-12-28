"""
Tests de Co-Simulación Bit-Exacta Python <-> C99 (`eon2c` + `BitExactESNSimulator`)
y Compuerta Neuromórfica Event-Driven (`NeuromorphicEventGate`).

Valida Roadmap Fases 14.4, 16.1 y 16.2:
- Compilación real de código generado por `eon2c` con:
      gcc -Wall -Wextra -Werror -pedantic -std=c99 -O2
  (sin -lm, sin malloc, pesos const en Flash ROM).
- Discrepancia estricta de 0 LSB entre Python y C99 tanto en Q8.8 como Q1.14.
- Ventaja de precisión de Q1.14 sobre Q8.8 frente al ESN float64 de referencia.
- Ahorro energético y exactitud de unidades físicas en `NeuromorphicEventGate`.
"""

import os
import shutil
import subprocess
import numpy as np
import pytest

from esn.esn import EchoStateNetwork, generate_mackey_glass
from esn.bit_exact_simulator import (
    BitExactESNSimulator,
    float_to_fixed_i16,
    tanh_q14_exact,
    tanh_q88_exact,
)
from esn.event_gate import EnergyProfile, NeuromorphicEventGate
from compiler.eon2c import Eon2CCompiler, export_esn_to_c


def _compile_and_run_c_harness(
    tmp_path,
    prefix: str,
    header_path: str,
    source_path: str,
    inputs_q: np.ndarray,
) -> tuple:
    """Compila el modelo generado con -Wall -Wextra -Werror -pedantic -std=c99 y lo ejecuta."""
    if shutil.which("gcc") is None:
        pytest.skip("gcc no disponible en el entorno")

    T, n_in = inputs_q.shape
    harness_c = os.path.join(tmp_path, f"harness_{prefix}.c")
    bin_path = os.path.join(tmp_path, f"harness_{prefix}")

    flat_inputs = ", ".join(str(int(v)) for v in inputs_q.ravel())
    code = f"""#include <stdio.h>
#include "{prefix}.h"

static const int16_t TEST_INPUTS[{T * n_in}] = {{ {flat_inputs} }};

int main(void) {{
  {prefix}_ctx_t ctx;
  {prefix}_reset(&ctx);
  printf("META %u %u\\n", {prefix}_flash_bytes(), {prefix}_sram_bytes());
  for (int t = 0; t < {T}; t++) {{
    int32_t out_q[{prefix.upper()}_OUTPUT_SIZE];
    {prefix}_step_fixed(&ctx, &TEST_INPUTS[t * {n_in}], out_q);
    for (int o = 0; o < {prefix.upper()}_OUTPUT_SIZE; o++) {{
      printf("%ld%s", (long)out_q[o], (o + 1 == {prefix.upper()}_OUTPUT_SIZE) ? "\\n" : " ");
    }}
  }}
  return 0;
}}
"""
    with open(harness_c, "w", encoding="utf-8") as fh:
        fh.write(code)

    # Notar: SIN -lm (cero dependencia de math.h) y con -Werror -pedantic -std=c99
    cmd = [
        "gcc",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-pedantic",
        "-std=c99",
        "-O2",
        f"-I{os.path.dirname(header_path)}",
        harness_c,
        source_path,
        "-o",
        bin_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"gcc falló:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    run = subprocess.run([bin_path], capture_output=True, text=True, check=True)
    lines = [ln.strip() for ln in run.stdout.strip().splitlines() if ln.strip()]
    meta_parts = lines[0].split()
    assert meta_parts[0] == "META"
    flash_b = int(meta_parts[1])
    sram_b = int(meta_parts[2])

    rows = [[int(tok) for tok in ln.split()] for ln in lines[1:]]
    return np.array(rows, dtype=np.int32), flash_b, sram_b


class TestBitExactPrimitives:
    def test_tanh_q14_and_q88_symmetry_and_accuracy(self):
        assert tanh_q88_exact(0) == 0
        assert tanh_q14_exact(0) == 0

        max_err_q14 = 0.0
        prev = -16384
        for xq in range(-96000, 96001, 512):
            y = tanh_q14_exact(xq)
            assert y == -tanh_q14_exact(-xq)
            assert y >= prev
            prev = y
            err = abs(y / 16384.0 - np.tanh(xq / 16384.0))
            max_err_q14 = max(max_err_q14, err)
        assert max_err_q14 <= 2.0 / 16384.0

    def test_q14_beats_q88_on_mackey_glass(self):
        mg = generate_mackey_glass(450)
        X = mg[:-1].reshape(-1, 1)
        Y = mg[1:].reshape(-1, 1)

        esn = EchoStateNetwork(
            n_inputs=1,
            n_reservoir=40,
            n_outputs=1,
            spectral_radius=0.90,
            sparsity=0.25,
            leak_rate=0.75,
            random_state=7,
        )
        esn.fit(X[:300], Y[:300], washout=50, regularization=1e-4)

        sim_q8 = BitExactESNSimulator.from_esn(esn, precision="q8.8")
        sim_q14 = BitExactESNSimulator.from_esn(esn, precision="q1.14")

        m_q8 = sim_q8.compare_with_float_esn(esn, X[300:], washout=20)
        m_q14 = sim_q14.compare_with_float_esn(esn, X[300:], washout=20)

        assert m_q14["mse_vs_float64"] < m_q8["mse_vs_float64"]
        assert m_q14["mse_vs_float64"] < 1e-5


class TestEon2CCompilerBitExact:
    @pytest.mark.parametrize(
        "precision,leak_rate,n_inputs,n_outputs",
        [
            ("q1.14", 0.65, 1, 1),
            ("q8.8", 1.0, 1, 1),
            ("q1.14", 0.80, 3, 2),
        ],
    )
    def test_zero_lsb_discrepancy_python_vs_c99(
        self, tmp_path, precision, leak_rate, n_inputs, n_outputs
    ):
        rng = np.random.default_rng(123)
        T_train = 220
        T_test = 120
        t_axis = np.linspace(0.0, 12.0, T_train + T_test)

        X_all = np.column_stack(
            [0.5 * np.sin((k + 1) * t_axis) + 0.1 * rng.standard_normal(len(t_axis)) for k in range(n_inputs)]
        )
        Y_all = np.column_stack(
            [0.6 * np.cos((o + 1) * t_axis) for o in range(n_outputs)]
        )

        esn = EchoStateNetwork(
            n_inputs=n_inputs,
            n_reservoir=32,
            n_outputs=n_outputs,
            spectral_radius=0.88,
            sparsity=0.25,
            leak_rate=leak_rate,
            random_state=123,
        )
        esn.fit(X_all[:T_train], Y_all[:T_train], washout=30, regularization=1e-3)

        prefix = f"eon_{precision.replace('.', '_')}_{n_inputs}x{n_outputs}"
        export_info = export_esn_to_c(
            esn, str(tmp_path), precision=precision, prefix=prefix
        )
        model = export_info["model"]
        sim = BitExactESNSimulator(model)

        X_test = X_all[T_train:]
        inputs_q = np.array(
            [
                [float_to_fixed_i16(float(X_test[t, j]), model.frac_bits) for j in range(n_inputs)]
                for t in range(T_test)
            ],
            dtype=np.int16,
        )

        py_out_q = np.array(
            [sim.step_fixed(inputs_q[t].tolist()) for t in range(T_test)],
            dtype=np.int32,
        )
        c_out_q, c_flash, c_sram = _compile_and_run_c_harness(
            str(tmp_path),
            prefix,
            export_info["header_path"],
            export_info["source_path"],
            inputs_q,
        )

        # Invariante principal de Roadmap 16.2: estrictamente 0 LSB de discrepancia
        max_lsb_diff = int(np.max(np.abs(py_out_q - c_out_q)))
        assert max_lsb_diff == 0, f"Discrepancia Python vs C99: {max_lsb_diff} LSB"

        # Verificación exacta de huella Flash ROM y SRAM persistente
        fp = export_info["footprint"]
        assert c_flash == fp["flash_total_bytes"]
        assert c_sram == fp["sram_persistent_bytes"] == 32 * 2

        # El archivo generado no debe usar malloc ni math.h
        with open(export_info["source_path"], "r", encoding="utf-8") as fc:
            c_src = fc.read()
        assert "malloc" not in c_src
        assert "<math.h>" not in c_src


class TestNeuromorphicEventGate:
    def test_sparse_burst_duty_cycle_and_energy_units(self):
        gate = NeuromorphicEventGate(threshold=0.05, hysteresis=0.5, max_sleep_steps=50)
        t = np.arange(500)
        signal = np.full(500, 0.10, dtype=np.float64) + 0.004 * np.sin(0.1 * t)
        for start in (100, 250, 400):
            signal[start : start + 10] = 0.8 * np.sin(0.5 * np.arange(10))

        wakes = [gate.should_wake(np.array([val])) for val in signal]
        assert wakes[0] is True
        assert gate.duty_cycle < 0.20

        metrics = gate.estimate_energy_metrics(
            profile=EnergyProfile(active_power_mw=50.0, sleep_power_mw=0.05, inference_time_us=32.5)
        )
        # Verificación explícita de consistencia dimensional: 50 mW * 32.5 us = 1.625 uJ
        assert np.isclose(metrics["energy_per_active_inference_uj"], 1.625, rtol=1e-9)
        assert metrics["compute_savings_pct"] > 80.0
        assert metrics["battery_life_gated_days"] > metrics["battery_life_always_days"]

    def test_gated_predict_integrates_with_esn(self):
        mg = generate_mackey_glass(300)
        esn = EchoStateNetwork(n_inputs=1, n_reservoir=32, n_outputs=1, random_state=42)
        esn.fit(mg[:200].reshape(-1, 1), mg[1:201].reshape(-1, 1), washout=30)

        # Señal plana por tramos -> muchos pasos dormidos
        piecewise = np.concatenate([np.full(40, 0.3), np.full(40, 0.9), np.full(40, 0.2)])
        gate = NeuromorphicEventGate(threshold=0.05, hysteresis=0.5, max_sleep_steps=0)
        preds, mask = gate.run_gated_predict(esn, piecewise)

        assert preds.shape == (120, 1)
        assert int(np.sum(mask)) == 3  # Solo los 3 escalones despiertan el reservorio
        assert np.all(np.isfinite(preds))
