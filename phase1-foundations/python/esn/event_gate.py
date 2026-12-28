"""
Proyecto Eón - Compuerta Neuromórfica Event-Driven (Roadmap Fase 14.4)
======================================================================

Implementa procesamiento disparado por eventos (Level-Crossing / Delta Gating):
el reservorio permanece en estado dormido (deep-sleep / cero MACs) mientras la
variación de la señal de entrada se mantenga por debajo de un umbral epsilon,
despertando únicamente cuando:

    ||u(t) - u_last_active||_inf > epsilon_eff

o cuando se cumple un intervalo de latido (max_sleep_steps) para prevenir
deriva lenta en sensores industriales y biomédicos.

Equivalente Python bit-conceptual de `aeon_event_gate_t` en `libAeon_bfp.c`.

(c) 2024-2026 SenseLab - Build with Sense
"""

from dataclasses import dataclass
from typing import Dict, Optional, Tuple
import numpy as np


@dataclass
class EnergyProfile:
    """Perfil de potencia de un MCU edge (en miliwatts y microsegundos)."""
    active_power_mw: float = 50.0
    sleep_power_mw: float = 0.05  # 50 uW deep sleep (STM32L4 / nRF52840 / ESP32-C3)
    inference_time_us: float = 32.5
    sample_period_ms: float = 10.0  # 100 Hz


class NeuromorphicEventGate:
    """
    Compuerta neuromórfica basada en eventos con histéresis y latido máximo.

    Reduce el ciclo de trabajo (duty cycle) en señales cuasi-estacionarias
    (temperatura, vibración en reposo, ECG entre complejos QRS), permitiendo
    ahorros energéticos del 70% al 95%+ con mínima pérdida de precisión.
    """

    def __init__(
        self,
        threshold: float = 0.02,
        hysteresis: float = 0.5,
        max_sleep_steps: int = 0,
    ) -> None:
        if threshold < 0.0:
            raise ValueError(f"threshold debe ser >= 0, recibido {threshold}")
        if not (0.0 < hysteresis <= 1.0):
            raise ValueError(f"hysteresis debe estar en (0, 1], recibido {hysteresis}")
        if max_sleep_steps < 0:
            raise ValueError(f"max_sleep_steps debe ser >= 0, recibido {max_sleep_steps}")

        self.threshold = float(threshold)
        self.hysteresis = float(hysteresis)
        self.max_sleep_steps = int(max_sleep_steps)

        self._last_active_input: Optional[np.ndarray] = None
        self.total_steps: int = 0
        self.active_steps: int = 0
        self.sleep_steps: int = 0
        self.consecutive_sleep: int = 0

    def reset(self) -> None:
        """Reinicia la memoria de entrada y los contadores de telemetría."""
        self._last_active_input = None
        self.total_steps = 0
        self.active_steps = 0
        self.sleep_steps = 0
        self.consecutive_sleep = 0

    def should_wake(self, u: np.ndarray) -> bool:
        """
        Evalúa si el vector de entrada u(t) debe despertar el reservorio.

        Args:
            u: Escalar o vector de entrada de la muestra actual.

        Returns:
            True si el reservorio debe ejecutar un paso activo; False si puede dormir.
        """
        vec = np.atleast_1d(np.asarray(u, dtype=np.float64)).ravel()
        self.total_steps += 1

        if self._last_active_input is None:
            self._last_active_input = vec.copy()
            self.active_steps += 1
            self.consecutive_sleep = 0
            return True

        max_delta = float(np.max(np.abs(vec - self._last_active_input)))
        eff_thresh = (
            self.threshold
            if self.consecutive_sleep > 0
            else self.threshold * self.hysteresis
        )
        heartbeat_due = (
            self.max_sleep_steps > 0
            and self.consecutive_sleep >= self.max_sleep_steps
        )

        if max_delta > eff_thresh or heartbeat_due:
            self._last_active_input = vec.copy()
            self.active_steps += 1
            self.consecutive_sleep = 0
            return True

        self.sleep_steps += 1
        self.consecutive_sleep += 1
        return False

    def run_gated_predict(
        self, esn, inputs: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        """
        Ejecuta inferencia event-driven sobre una secuencia usando un ESN entrenado.
        Cuando la compuerta mantiene dormido el MCU, se sostiene la última predicción
        válida (Zero-Order Hold) con costo computacional ~0 MACs.

        Args:
            esn: Instancia entrenada de EchoStateNetwork (con .W_out y .update())
            inputs: Array de forma (T, n_inputs) o (T,)

        Returns:
            Tuple (predictions, wake_mask) donde wake_mask[t] indica si hubo cálculo.
        """
        X = np.asarray(inputs, dtype=np.float64)
        if X.ndim == 1:
            X = X.reshape(-1, 1)

        T = X.shape[0]
        n_out = esn.n_outputs
        preds = np.zeros((T, n_out), dtype=np.float64)
        wake_mask = np.zeros(T, dtype=bool)
        last_pred = np.zeros(n_out, dtype=np.float64)

        prev_mode = getattr(esn, "_inference_mode", False)
        esn._inference_mode = True
        try:
            for t in range(T):
                if self.should_wake(X[t]):
                    if hasattr(esn, "_update_state"):
                        state = esn._update_state(X[t])
                    else:
                        state = esn.update(X[t])
                    if esn.W_out is not None:
                        w = esn.W_out
                        if w.shape == (state.shape[0], n_out):
                            last_pred = (state @ w).ravel()
                        elif w.shape == (n_out, state.shape[0]):
                            last_pred = (w @ state).ravel()
                        else:
                            extended = np.concatenate([[1.0], X[t], state])
                            if w.shape == (n_out, extended.shape[0]):
                                last_pred = (w @ extended).ravel()
                            elif w.shape == (extended.shape[0], n_out):
                                last_pred = (extended @ w).ravel()
                    wake_mask[t] = True
                preds[t] = last_pred
        finally:
            esn._inference_mode = prev_mode

        return preds, wake_mask

    @property
    def duty_cycle(self) -> float:
        """Fracción de pasos en los que el reservorio despertó [0, 1]."""
        if self.total_steps == 0:
            return 0.0
        return self.active_steps / self.total_steps

    def estimate_energy_metrics(
        self,
        profile: Optional[EnergyProfile] = None,
        battery_mah: float = 220.0,
        battery_voltage_v: float = 3.0,
    ) -> Dict[str, float]:
        """
        Calcula métricas energéticas físicas consistentes (mW, uJ, años de batería).

        Verifica: E = P * t (50 mW * 32.5 us = 1.625 uJ por inferencia activa).
        """
        p = profile or EnergyProfile()
        duty = self.duty_cycle

        # Energía por inferencia activa (uJ): mW * us / 1000 = uJ
        energy_per_active_inf_uj = (p.active_power_mw * p.inference_time_us) / 1000.0

        # Potencia promedio en modo continuo (siempre inferencia cada sample_period_ms)
        active_frac_always = min(1.0, (p.inference_time_us / 1000.0) / p.sample_period_ms)
        avg_power_always_mw = (
            active_frac_always * p.active_power_mw
            + (1.0 - active_frac_always) * p.sleep_power_mw
        )

        # Potencia promedio con Event Gating
        active_frac_gated = active_frac_always * duty
        avg_power_gated_mw = (
            active_frac_gated * p.active_power_mw
            + (1.0 - active_frac_gated) * p.sleep_power_mw
        )

        # Ahorro de energía de cómputo activo (MACs) y ahorro total de sistema
        compute_savings = 1.0 - duty
        system_savings = (
            1.0 - (avg_power_gated_mw / avg_power_always_mw)
            if avg_power_always_mw > 0
            else 0.0
        )

        # Autonomía estimada en batería (ej. CR2032 = 220 mAh @ 3.0V = 660 mWh)
        battery_mwh = battery_mah * battery_voltage_v
        life_always_hours = battery_mwh / max(avg_power_always_mw, 1e-9)
        life_gated_hours = battery_mwh / max(avg_power_gated_mw, 1e-9)

        return {
            "total_steps": float(self.total_steps),
            "active_steps": float(self.active_steps),
            "sleep_steps": float(self.sleep_steps),
            "duty_cycle": float(duty),
            "compute_savings_pct": float(compute_savings * 100.0),
            "system_energy_savings_pct": float(system_savings * 100.0),
            "energy_per_active_inference_uj": float(energy_per_active_inf_uj),
            "avg_power_always_mw": float(avg_power_always_mw),
            "avg_power_gated_mw": float(avg_power_gated_mw),
            "battery_life_always_days": float(life_always_hours / 24.0),
            "battery_life_gated_days": float(life_gated_hours / 24.0),
        }
