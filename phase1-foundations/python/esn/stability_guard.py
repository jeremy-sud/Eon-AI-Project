"""
Proyecto Eón - Guardián de Estabilidad Numérica y Control de Lyapunov
====================================================================

Monitoreo en tiempo real de la Echo State Property (ESP) y estabilidad
dinámica del reservoir computing para despliegues edge de larga duración.

Fundamentos Matemáticos:
- Condición de estabilidad: rho(W) < 1
- Exponente local de Lyapunov: lambda_max < 0
- Control de contracción espectral instantáneo O(N^2)

(c) 2024-2026 SenseLab - Build with Sense
"""

import numpy as np
import logging
from typing import Optional, Dict, Tuple, List

try:
    from utils.matrix_init import compute_spectral_radius
except ImportError:
    def compute_spectral_radius(W: np.ndarray, **kwargs) -> float:
        eigenvalues = np.abs(np.linalg.eigvals(W))
        return float(eigenvalues.max()) if len(eigenvalues) > 0 else 0.0

logger = logging.getLogger(__name__)


class StabilityGuard:
    """
    Guardián de estabilidad para Echo State Networks en tiempo real.
    
    Monitorea:
    1. Exponente Máximo de Lyapunov (MLE, algoritmo de Benettin en espacio tangente):
       Propaga un vector tangente unitario v(t) por el Jacobiano exacto de la leaky-ESN:
           J(t) = (1 - alpha) * I + alpha * diag(1 - tanh²(a(t))) * W
           lambda_max = lim_{T->inf} (1 / T) * sum_{t=1}^T ln ||J(t) v(t-1)||_2
       Detecta rigurosamente el borde del caos (lambda_max = 0) y divergencia caótica (> 0).
    2. Radio espectral dinámico: verifica rho(W) <= rho_max tras plasticidad o poda.
    3. Saturación neuronal: ratio de neuronas con |x_i| cercano a 1.0 (saturación tanh).
    4. Integridad de punto flotante: detección preventiva de NaN/Inf.
    """
    
    def __init__(
        self,
        spectral_radius_target: float = 0.90,
        spectral_radius_max: float = 0.99,
        lyapunov_window: int = 50,
        saturation_threshold: float = 0.995,
        max_saturation_ratio: float = 0.80,
        damping_factor: float = 0.90
    ):
        self.spectral_radius_target = spectral_radius_target
        self.spectral_radius_max = spectral_radius_max
        self.lyapunov_window = lyapunov_window
        self.saturation_threshold = saturation_threshold
        self.max_saturation_ratio = max_saturation_ratio
        self.damping_factor = damping_factor
        
        # Estado y métricas
        self.divergence_history: List[float] = []
        self.last_lyapunov_exponent: float = 0.0
        self.contraction_events: int = 0
        self.saturation_events: int = 0
        self._tangent_vec: Optional[np.ndarray] = None
        self._lyapunov_sum: float = 0.0
        self._lyapunov_steps: int = 0
        self._prev_state: Optional[np.ndarray] = None
        
    def update_jacobian_lyapunov(
        self,
        W: np.ndarray,
        tanh_activation: np.ndarray,
        leak_rate: float = 1.0
    ) -> float:
        """
        Paso online exacto de Benettin (1980) / Verstraeten et al. (2007) para el
        Exponente Máximo de Lyapunov (MLE) en una Leaky-Integrator ESN.

        El Jacobiano instantáneo del mapa x(t) = (1-a)x(t-1) + a*tanh(W_in u + W x(t-1)) es:
            J(t) = (1 - a) * I + a * diag(1 - tanh_activation²) * W

        Complejidad: O(N²) (una sola multiplicación matriz-vector W @ v).

        Args:
            W: Matriz recurrente del reservoir (N x N)
            tanh_activation: Activación post-tanh h(t) = tanh(W_in u(t) + W x(t-1)) de longitud N
            leak_rate: Tasa de fuga alpha in (0, 1]

        Returns:
            Exponente máximo de Lyapunov acumulado/ventana actualizado
        """
        n = W.shape[0]
        if self._tangent_vec is None or len(self._tangent_vec) != n:
            rng = np.random.default_rng(42)
            v = rng.standard_normal(n)
            self._tangent_vec = v / np.linalg.norm(v)

        h = np.asarray(tanh_activation, dtype=np.float64).ravel()
        # Derivada de tanh: sech²(a) = 1 - tanh²(a)
        dtanh = np.clip(1.0 - h * h, 0.0, 1.0)

        # J(t) @ v = (1 - alpha) * v + alpha * (dtanh * (W @ v))
        Wv = W @ self._tangent_vec
        v_next = (1.0 - leak_rate) * self._tangent_vec + leak_rate * (dtanh * Wv)
        norm_next = float(np.linalg.norm(v_next))

        if norm_next > 1e-15:
            local_rate = float(np.log(norm_next))
            self._tangent_vec = v_next / norm_next
        else:
            local_rate = -34.5  # Contracción extrema (~ln(1e-15))
            # Re-inicializar dirección tangente para evitar colapso a cero
            rng = np.random.default_rng(self._lyapunov_steps + 1)
            v = rng.standard_normal(n)
            self._tangent_vec = v / np.linalg.norm(v)

        self.divergence_history.append(local_rate)
        if len(self.divergence_history) > self.lyapunov_window:
            self.divergence_history.pop(0)

        self._lyapunov_sum += local_rate
        self._lyapunov_steps += 1
        self.last_lyapunov_exponent = float(np.mean(self.divergence_history))
        return self.last_lyapunov_exponent

    def check_state(
        self,
        state: np.ndarray,
        W: Optional[np.ndarray] = None,
        tanh_activation: Optional[np.ndarray] = None,
        leak_rate: float = 1.0
    ) -> Tuple[bool, Dict[str, float]]:
        """
        Analiza un vector de estado x(t) para verificar estabilidad numérica.

        Si se suministra `W` (y opcionalmente `tanh_activation`), actualiza el
        Exponente Máximo de Lyapunov exacto mediante propagación del Jacobiano
        (Benettin). Sin `W`, estima la cota superior local por contracción de
        la derivada promedio `mean(ln(max(eps, 1 - x_i²)))`.
        
        Args:
            state: Vector de estado x(t) del reservoir (N,)
            W: Matriz recurrente opcional para cálculo exacto de Lyapunov
            tanh_activation: Activación post-tanh opcional (si difiere de state por leak_rate)
            leak_rate: Tasa de fuga alpha
            
        Returns:
            Tuple (is_stable, metrics_dict)
        """
        # 1. Chequeo de NaN/Inf
        if not np.all(np.isfinite(state)):
            raise FloatingPointError("Guardián de Estabilidad: Detectado NaN/Inf en el estado del reservoir.")
            
        state_flat = np.asarray(state, dtype=np.float64).ravel()
        n_neurons = len(state_flat)
        
        # 2. Análisis de saturación
        saturated_count = np.sum(np.abs(state_flat) >= self.saturation_threshold)
        saturation_ratio = float(saturated_count) / float(n_neurons)
        
        # 3. Estimación de Lyapunov
        if W is not None:
            act = tanh_activation if tanh_activation is not None else state_flat
            self.update_jacobian_lyapunov(W, act, leak_rate=leak_rate)
        else:
            # Cota local basada en ganancia diferencial media de tanh + radio objetivo
            # Evita la suma telescópica espuria log(delta_t / delta_{t-1}) -> 0
            dtanh_rms = float(np.sqrt(np.mean(np.clip(1.0 - state_flat * state_flat, 1e-12, 1.0) ** 2)))
            local_contract = (1.0 - leak_rate) + leak_rate * self.spectral_radius_target * dtanh_rms
            local_rate = float(np.log(max(local_contract, 1e-12)))
            self.divergence_history.append(local_rate)
            if len(self.divergence_history) > self.lyapunov_window:
                self.divergence_history.pop(0)
            self.last_lyapunov_exponent = float(np.mean(self.divergence_history))
            
        self._prev_state = state_flat.copy()
        
        # Determinar si el estado está en régimen estable
        is_stable = True
        if saturation_ratio > self.max_saturation_ratio:
            self.saturation_events += 1
            is_stable = False
            
        metrics = {
            "saturation_ratio": saturation_ratio,
            "lyapunov_exponent": self.last_lyapunov_exponent,
            "contraction_events": float(self.contraction_events),
            "saturation_events": float(self.saturation_events)
        }
        
        return is_stable, metrics
        
    def check_and_stabilize_weights(self, W: np.ndarray) -> Tuple[np.ndarray, bool, float]:
        """
        Verifica el radio espectral de W y aplica contracción si excede el límite máximo.
        
        Args:
            W: Matriz de conexiones del reservoir (N x N)
            
        Returns:
            Tuple (W_stabilized, was_contracted, current_spectral_radius)
        """
        current_rho = compute_spectral_radius(W, method='auto')
        was_contracted = False
        
        if current_rho > self.spectral_radius_max:
            # Contracción instantánea hacia rho_target
            scaling = self.spectral_radius_target / current_rho
            W = W * scaling
            self.contraction_events += 1
            was_contracted = True
            current_rho = self.spectral_radius_target
            logger.warning(
                f"Estabilidad: Matriz W contraída por factor {scaling:.4f} "
                f"(rho_prev={current_rho/scaling:.3f} -> rho_new={current_rho:.3f})"
            )
            
        return W, was_contracted, current_rho

    def stabilize_state(self, state: np.ndarray) -> np.ndarray:
        """
        Aplica amortiguamiento suave a un estado saturado para evitar pérdida de dinámica.
        
        Args:
            state: Vector de estado saturado
            
        Returns:
            Vector de estado estabilizado
        """
        return np.tanh(state * self.damping_factor)

    def reset(self) -> None:
        """Reinicia los acumuladores temporales del guardián."""
        self.divergence_history.clear()
        self.last_lyapunov_exponent = 0.0
        self._tangent_vec = None
        self._lyapunov_sum = 0.0
        self._lyapunov_steps = 0
        self._prev_state = None


def compute_lyapunov_spectrum(
    W_in: np.ndarray,
    W_reservoir: np.ndarray,
    inputs: np.ndarray,
    leak_rate: float = 1.0,
    n_exponents: int = 1,
    washout: int = 100,
    rng: Optional[np.random.Generator] = None
) -> np.ndarray:
    """
    Calcula los `n_exponents` mayores exponentes de Lyapunov de una Leaky-ESN
    mediante el método ortonormal QR de Benettin-Shimada-Nagashima (1979/1980).

    Para k = 1 retorna el Exponente Máximo de Lyapunov (MLE):
      - lambda_1 < 0 : régimen subcrítico (ESP satisfecha)
      - lambda_1 ≈ 0 : borde del caos (máxima capacidad computacional)
      - lambda_1 > 0 : régimen caótico (pérdida de ESP)

    Args:
        W_in: Matriz de entrada (N, K)
        W_reservoir: Matriz del reservoir (N, N)
        inputs: Secuencia de entrada (T, K) o (T,)
        leak_rate: Tasa de fuga alpha in (0, 1]
        n_exponents: Número de exponentes principales a estimar (1 <= k <= N)
        washout: Pasos transitorios iniciales a descartar antes de acumular
        rng: Generador aleatorio opcional

    Returns:
        Array ordenado descendentemente de los `n_exponents` mayores exponentes.
    """
    if inputs.ndim == 1:
        inputs = inputs.reshape(-1, 1)
    T = inputs.shape[0]
    N = W_reservoir.shape[0]
    k = max(1, min(int(n_exponents), N))

    if T <= washout:
        raise ValueError(f"Se requieren más pasos ({T}) que washout ({washout}).")

    if rng is None:
        rng = np.random.default_rng(42)

    # Base ortonormal inicial Q (N x k)
    Q, _ = np.linalg.qr(rng.standard_normal((N, k)))
    x = np.zeros(N, dtype=np.float64)
    log_diag_sum = np.zeros(k, dtype=np.float64)
    counted = 0

    for t in range(T):
        pre = W_in @ inputs[t] + W_reservoir @ x
        h = np.tanh(pre)
        x = (1.0 - leak_rate) * x + leak_rate * h

        if t >= washout:
            dtanh = 1.0 - h * h
            # J(t) @ Q = (1 - alpha) * Q + alpha * diag(1 - h²) * (W @ Q)
            JQ = (1.0 - leak_rate) * Q + leak_rate * (dtanh[:, np.newaxis] * (W_reservoir @ Q))
            if k == 1:
                norm_q = float(np.linalg.norm(JQ[:, 0]))
                log_diag_sum[0] += np.log(max(norm_q, 1e-15))
                if norm_q > 1e-15:
                    Q[:, 0] = JQ[:, 0] / norm_q
            else:
                Q, R = np.linalg.qr(JQ)
                diag_r = np.abs(np.diag(R))
                log_diag_sum += np.log(np.maximum(diag_r, 1e-15))
            counted += 1

    exponents = log_diag_sum / max(1, counted)
    return np.sort(exponents)[::-1]
