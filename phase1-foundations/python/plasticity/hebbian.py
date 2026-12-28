"""
Proyecto Eón - Plasticidad Hebbiana
Implementación de aprendizaje local continuo inspirado en neurociencia.

"Las neuronas que disparan juntas, se conectan juntas" - Donald Hebb (1949)
"""

import numpy as np
from typing import Optional, Tuple
import os

from esn.esn import EchoStateNetwork, generate_mackey_glass
from utils.matrix_init import compute_spectral_radius

class HebbianESN(EchoStateNetwork):
    """
    ESN con plasticidad Hebbiana para aprendizaje continuo.
    
    A diferencia del ESN estándar donde el reservoir es estático,
    esta versión permite que las conexiones del reservoir se
    adapten gradualmente según la actividad, emulando la plasticidad
    sináptica biológica.
    
    Tipos de plasticidad soportados:
    - Hebb clásico: Δw = η * pre * post
    - STDP simplificado: considera timing entre activaciones
    - Anti-Hebbiano: para diversificar representaciones
    """
    
    def __init__(
        self,
        n_inputs: int = 1,
        n_reservoir: int = 100,
        n_outputs: int = 1,
        spectral_radius: float = 0.9,
        sparsity: float = 0.9,
        noise: float = 0.001,
        learning_rate: float = 0.001,
        plasticity_type: str = 'hebbian',
        random_state: Optional[int] = None,
        stdp_tau_plus: float = 5.0,
        stdp_tau_minus: float = 5.0,
        stdp_a_plus: float = 1.0,
        stdp_a_minus: float = 0.5,
        ip_target_mean: float = 0.0,
        ip_target_std: float = 0.2,
        homeostatic_decay: float = 1.0
    ):
        """
        Inicializa ESN con plasticidad.
        
        Args:
            learning_rate: Tasa de aprendizaje para plasticidad (η)
            plasticity_type: 'hebbian', 'stdp', 'anti_hebbian', 'oja',
                'normalized_hebbian', o 'intrinsic' (Schrauwen et al. 2008)
            stdp_tau_plus: Constante temporal de potenciación STDP (pasos)
            stdp_tau_minus: Constante temporal de depresión STDP (pasos)
            stdp_a_plus: Amplitud LTP para STDP
            stdp_a_minus: Amplitud LTD para STDP
            ip_target_mean: Media gaussiana objetivo para Intrinsic Plasticity
            ip_target_std: Desviación estándar gaussiana objetivo para IP
        """
        super().__init__(
            n_inputs=n_inputs,
            n_reservoir=n_reservoir,
            n_outputs=n_outputs,
            spectral_radius=spectral_radius,
            sparsity=sparsity,
            noise=noise,
            random_state=random_state
        )
        
        self.learning_rate = learning_rate
        self.plasticity_type = plasticity_type
        self.homeostatic_decay = homeostatic_decay
        
        # Estados previos y trazas exponenciales para STDP (Bi & Poo, 1998)
        self._prev_state = np.zeros(n_reservoir)
        self._prev_prev_state = np.zeros(n_reservoir)
        self._stdp_gamma_plus = float(np.exp(-1.0 / max(1e-6, stdp_tau_plus)))
        self._stdp_gamma_minus = float(np.exp(-1.0 / max(1e-6, stdp_tau_minus)))
        self._stdp_a_plus = stdp_a_plus
        self._stdp_a_minus = stdp_a_minus
        self._trace_plus = np.zeros(n_reservoir, dtype=np.float64)
        self._trace_minus = np.zeros(n_reservoir, dtype=np.float64)

        # Parámetros de Intrinsic Plasticity (Schrauwen et al., 2008)
        self.ip_target_mean = ip_target_mean
        self.ip_target_var = max(1e-4, ip_target_std ** 2)
        self.ip_gain = np.ones(n_reservoir, dtype=np.float64)
        self.ip_bias = np.zeros(n_reservoir, dtype=np.float64)
        self._last_pre_activation = np.zeros(n_reservoir, dtype=np.float64)
        
        # Historial para análisis
        self.weight_history = []
        self._adaptation_count = 0
        
    def _hebbian_update(self, pre: np.ndarray, post: np.ndarray) -> np.ndarray:
        """
        Regla de Hebb con estabilización homeostática (Oja-regularizada):
            Δw_ij = η * (post_i * pre_j - γ * post_i² * w_ij)

        Conserva la correlación Hebbiana cuando pre y post disparan juntas y
        evita la divergencia monótona / colapso a rango 1 de la regla sin acotar
        (con γ = homeostatic_decay > 0; γ = 0 recupera Hebb puro sin decaimiento).
        """
        hebbian_term = np.outer(post, pre)
        if self.homeostatic_decay > 0.0:
            decay_term = self.homeostatic_decay * (post ** 2)[:, np.newaxis] * self.W_reservoir
            return self.learning_rate * (hebbian_term - decay_term)
        return self.learning_rate * hebbian_term
    
    def _stdp_update(self, pre: np.ndarray, post: np.ndarray, 
                     prev_pre: np.ndarray, prev_post: np.ndarray) -> np.ndarray:
        """
        Spike-Timing-Dependent Plasticity (Bi & Poo, 1998) mediante trazas de
        elegibilidad exponenciales O(N²) sin buffer histórico.

        - Núcleo causal exacto:
            e^+(t) = exp(-1/tau_+) * e^+(t-1) + s_pre(t)
            e^-(t) = exp(-1/tau_-) * e^-(t-1) + s_post(t)
            ΔW = η * (A_+ * outer(s_post, e^+) - A_- * outer(e^-, s_pre))
        - Los pseudo-spikes se detectan por cruce ascendente de umbral (0.35) o
          derivada positiva de activación continua max(0, x(t) - x(t-1)),
          evitando que ΔW colapse a cero en regímenes sub-umbral.
        """
        # Eventos causales de disparo (cruce de umbral + componente continua positiva)
        pre_crossing = ((pre > 0.35) & (prev_pre <= 0.35)).astype(np.float64)
        post_crossing = ((post > 0.35) & (prev_post <= 0.35)).astype(np.float64)

        pre_slope = np.maximum(0.0, pre - prev_pre)
        post_slope = np.maximum(0.0, post - prev_post)

        s_pre = np.maximum(pre_crossing, pre_slope)
        s_post = np.maximum(post_crossing, post_slope)

        # Actualizar trazas exponenciales (memoria temporal de spikes previos)
        self._trace_plus = self._stdp_gamma_plus * self._trace_plus + s_pre
        self._trace_minus = self._stdp_gamma_minus * self._trace_minus + s_post

        # LTP: post dispara después de pre (e^+) | LTD: pre dispara después de post (e^-)
        ltp = self._stdp_a_plus * np.outer(s_post, self._trace_plus)
        ltd = self._stdp_a_minus * np.outer(self._trace_minus, s_pre)

        delta_w = self.learning_rate * (ltp - ltd)
        return delta_w
    
    def _anti_hebbian_update(self, pre: np.ndarray, post: np.ndarray) -> np.ndarray:
        """
        Plasticidad anti-Hebbiana: Δw = -η * pre * post
        
        Las conexiones se DEBILITAN cuando ambas neuronas están activas.
        Promueve diversificación de representaciones y evita saturación.
        """
        delta_w = -self.learning_rate * np.outer(post, pre)
        return delta_w
    
    def _oja_update(self, pre: np.ndarray, post: np.ndarray) -> np.ndarray:
        """
        Regla de plasticidad normalizada de Oja (1982):
        Δw_ij = η * (post_i * pre_j - post_i² * w_ij)
        
        Equivalente matricial:
        ΔW = η * (outer(post, pre) - diag(post²) @ W)
        
        Garantiza asintóticamente la normalización de pesos y convergencia
        al subespacio principal (PCA no lineal local) sin explosión numérica.
        """
        post_sq = post ** 2
        hebbian_term = np.outer(post, pre)
        decay_term = post_sq[:, np.newaxis] * self.W_reservoir
        delta_w = self.learning_rate * (hebbian_term - decay_term)
        return delta_w

    def _intrinsic_plasticity_update(self, pre_act: np.ndarray, y: np.ndarray) -> None:
        """
        Intrinsic Plasticity de Schrauwen et al. (2008) para activación tanh:
        Minimiza D_KL(p(y_i) || N(mu, sigma²)) ajustando ganancia a_i y sesgo b_i:
            Δb_i = -η * (-mu/σ² + (y_i/σ²) * (2σ² + 1 - y_i² + mu*y_i))
            Δa_i =  η / a_i + Δb_i * pre_act_i
        Maximiza la entropía de activación del reservoir sin alterar W_reservoir.
        """
        mu = self.ip_target_mean
        var = self.ip_target_var
        delta_b = -self.learning_rate * (
            (-mu / var) + (y / var) * (2.0 * var + 1.0 - y * y + mu * y)
        )
        safe_gain = np.where(np.abs(self.ip_gain) > 1e-4, self.ip_gain, 1e-4)
        delta_a = (self.learning_rate / safe_gain) + delta_b * pre_act
        self.ip_bias = np.clip(self.ip_bias + delta_b, -2.0, 2.0)
        self.ip_gain = np.clip(self.ip_gain + delta_a, 0.1, 3.0)
    
    def _apply_plasticity(self, input_vector: np.ndarray, new_state: np.ndarray):
        """
        Aplica la regla de plasticidad seleccionada al reservoir.
        """
        if self.plasticity_type == 'intrinsic':
            self._intrinsic_plasticity_update(self._last_pre_activation, new_state)
            self._adaptation_count += 1
            return

        if self.plasticity_type == 'hebbian':
            delta_w = self._hebbian_update(self._prev_state, new_state)
        elif self.plasticity_type == 'stdp':
            delta_w = self._stdp_update(
                self._prev_state, new_state,
                self._prev_prev_state, self._prev_state
            )
        elif self.plasticity_type == 'anti_hebbian':
            delta_w = self._anti_hebbian_update(self._prev_state, new_state)
        elif self.plasticity_type in ('oja', 'normalized_hebbian'):
            delta_w = self._oja_update(self._prev_state, new_state)
        else:
            return
        
        # Aplicar actualización manteniendo la máscara de escasez
        mask = (self.W_reservoir != 0)
        self.W_reservoir += delta_w * mask
        
        self._adaptation_count += 1
        
        # Mantener radio espectral bajo control (estabilidad) cada 10 pasos o en el primer paso
        if self._adaptation_count % 10 == 0 or self._adaptation_count == 1:
            self._normalize_spectral_radius()
        
    def _normalize_spectral_radius(self):
        """Renormaliza el reservoir para mantener estabilidad."""
        # Usar compute_spectral_radius de utils/matrix_init.py
        # method='auto' usa Arnoldi para matrices grandes (más eficiente y exacto)
        current_radius = compute_spectral_radius(self.W_reservoir, method='auto')
        
        if current_radius > self.spectral_radius * 1.1:  # 10% tolerancia
            self.W_reservoir *= self.spectral_radius / current_radius
    
    def _update_state(self, input_vector: np.ndarray) -> np.ndarray:
        """
        Actualiza estado con plasticidad (incluye afinación intrínseca IP si está activa).
        """
        # Guardar estados previos reales x(t-2) y x(t-1) para causalidad STDP
        self._prev_prev_state = self._prev_state.copy()
        self._prev_state = self.state.copy()
        
        if self.plasticity_type == 'intrinsic':
            is_training = not getattr(self, '_inference_mode', False)
            pre = np.dot(self.W_in, input_vector) + np.dot(self.W_reservoir, self.state)
            if is_training and self.noise > 0.0:
                pre = pre + self.noise * self.rng.standard_normal(self.n_reservoir)
            self._last_pre_activation = pre
            new_h = np.tanh(self.ip_gain * pre + self.ip_bias)
            if self.leak_rate < 1.0:
                self.state = (1.0 - self.leak_rate) * self.state + self.leak_rate * new_h
            else:
                self.state = new_h
            new_state = self.state
        else:
            new_state = super()._update_state(input_vector)
        
        # Aplicar plasticidad únicamente fuera del modo inferencia (predict)
        if not getattr(self, '_inference_mode', False):
            self._apply_plasticity(input_vector, new_state)
        
        return new_state
    
    def adapt_online(self, inputs: np.ndarray, record_weights: bool = False) -> 'HebbianESN':
        """
        Adaptación continua online sin target explícito.
        
        El reservoir se adapta basándose solo en correlaciones de actividad.
        Esto simula aprendizaje no supervisado continuo.
        
        Args:
            inputs: Secuencia de entrada
            record_weights: Si guardar historial de pesos
            
        Returns:
            self
        """
        T = inputs.shape[0]
        
        if inputs.ndim == 1:
            inputs = inputs.reshape(-1, 1)
        
        for t in range(T):
            self._update_state(inputs[t])
            
            if record_weights and t % 100 == 0:
                self.weight_history.append({
                    'step': t,
                    'mean_weight': np.mean(np.abs(self.W_reservoir)),
                    'max_weight': np.max(np.abs(self.W_reservoir)),
                    'sparsity': np.mean(self.W_reservoir == 0)
                })
        
        # Normalización final garantizada
        self._normalize_spectral_radius()
        
        return self
    
    def get_adaptation_stats(self) -> dict:
        """Retorna estadísticas de la adaptación."""
        return {
            'total_adaptations': self._adaptation_count,
            'current_mean_weight': np.mean(np.abs(self.W_reservoir)),
            'current_max_weight': np.max(np.abs(self.W_reservoir)),
            'current_sparsity': np.mean(self.W_reservoir == 0),
            'weight_history': self.weight_history
        }
    
    def reset_plasticity(self):
        """Resetea contadores de plasticidad (no los pesos)."""
        self._prev_state = np.zeros(self.n_reservoir)
        self.weight_history = []
        self._adaptation_count = 0

def compare_plasticity_types():
    """
    Compara diferentes tipos de plasticidad.
    """
    print("""
╔═══════════════════════════════════════════════════════════════╗
║         PROYECTO EÓN - Plasticidad Hebbiana                   ║
║   "Las neuronas que disparan juntas, se conectan juntas"      ║
╚═══════════════════════════════════════════════════════════════╝
    """)
    
    # Generar datos
    print("[1/4] Preparando datos...")
    data = generate_mackey_glass(2500)
    data = (data - data.mean()) / data.std()
    
    X = data[:-1].reshape(-1, 1)
    y = data[1:].reshape(-1, 1)
    
    train_size = 1500
    adapt_size = 500
    X_train, X_adapt, X_test = X[:train_size], X[train_size:train_size+adapt_size], X[train_size+adapt_size:]
    y_train, y_adapt, y_test = y[:train_size], y[train_size:train_size+adapt_size], y[train_size+adapt_size:]
    
    results = []
    
    # ESN estándar (sin plasticidad)
    print("\n[2/4] Entrenando ESN estándar (sin plasticidad)...")
    esn_standard = EchoStateNetwork(
        n_inputs=1, n_reservoir=100, n_outputs=1,
        spectral_radius=0.9, random_state=42
    )
    esn_standard.fit(X_train, y_train)
    esn_standard.reset()
    pred_standard = esn_standard.predict(X_test)
    mse_standard = np.mean((pred_standard - y_test)**2)
    
    results.append({
        'name': 'ESN Estándar',
        'mse': mse_standard,
        'adaptations': 0
    })
    
    # Probar diferentes tipos de plasticidad
    print("[3/4] Probando tipos de plasticidad...")
    
    for plasticity_type in ['hebbian', 'anti_hebbian']:
        esn_plastic = HebbianESN(
            n_inputs=1, n_reservoir=100, n_outputs=1,
            spectral_radius=0.9, learning_rate=0.0001,
            plasticity_type=plasticity_type, random_state=42
        )
        
        # Entrenar inicialmente
        esn_plastic.fit(X_train, y_train)
        
        # Adaptación online
        esn_plastic.reset()
        esn_plastic.adapt_online(X_adapt, record_weights=True)
        
        # Evaluar
        pred = esn_plastic.predict(X_test)
        mse = np.mean((pred - y_test)**2)
        stats = esn_plastic.get_adaptation_stats()
        
        results.append({
            'name': f'ESN + {plasticity_type.title()}',
            'mse': mse,
            'adaptations': stats['total_adaptations']
        })
    
    # Mostrar resultados
    print("\n[4/4] Resultados:")
    print("-" * 60)
    print(f"{'Modelo':<25} {'MSE':<12} {'Adaptaciones':<15}")
    print("-" * 60)
    
    for r in results:
        print(f"{r['name']:<25} {r['mse']:<12.6f} {r['adaptations']:<15}")
    
    print("-" * 60)
    
    # Análisis
    print("""
╔═══════════════════════════════════════════════════════════════╗
║                      OBSERVACIONES                            ║
╠═══════════════════════════════════════════════════════════════╣
║  • La plasticidad Hebbiana permite adaptación continua        ║
║  • El reservoir se auto-organiza sin etiquetas                ║
║  • STDP respeta causalidad temporal (más biológico)           ║
║  • Anti-Hebbiano promueve representaciones dispersas          ║
║                                                               ║
║  PRINCIPIO CLAVE:                                             ║
║  El aprendizaje ocurre LOCALMENTE en cada sinapsis,           ║
║  sin necesidad de backpropagation global.                     ║
╚═══════════════════════════════════════════════════════════════╝
    """)

if __name__ == "__main__":
    compare_plasticity_types()
