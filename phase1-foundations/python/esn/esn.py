"""
Proyecto Eón - Echo State Network (ESN)
Implementación minimalista usando solo NumPy

"La Nada es Todo" - El reservoir aleatorio no entrenado contiene
toda la computación necesaria. Solo entrenamos la capa de salida.
"""

import numpy as np
import time
import warnings
import logging
from typing import Optional, Tuple

import os

_CIRCADIAN_AVAILABLE = None

def _check_circadian() -> bool:
    global _CIRCADIAN_AVAILABLE
    if _CIRCADIAN_AVAILABLE is None:
        try:
            from core.circadian import CircadianClock
            _CIRCADIAN_AVAILABLE = True
        except ImportError:
            _CIRCADIAN_AVAILABLE = False
    return _CIRCADIAN_AVAILABLE

try:
    from utils.matrix_init import (
        generate_birth_hash,
        create_reservoir_matrix,
        validate_esn_parameters,
        validate_training_data,
        check_numerical_stability,
        ridge_regression,
        select_optimal_ridge_lambda,
        compute_spectral_radius,
        compute_effective_spectral_radius,
    )
    _UTILS_AVAILABLE = True
except ImportError:
    _UTILS_AVAILABLE = False

logger = logging.getLogger(__name__)

class EchoStateNetwork:
    """
    Echo State Network para Proyecto Eón.
    
    Filosofía: El reservoir es aleatorio y NUNCA se entrena.
    Solo la matriz de salida (W_out) aprende mediante regresión lineal.
    
    Attributes:
        n_inputs: Número de entradas
        n_reservoir: Número de neuronas en el reservoir
        n_outputs: Número de salidas
        spectral_radius: Radio espectral (controla estabilidad)
        sparsity: Proporción de conexiones cero en el reservoir
        noise: Ruido añadido para regularización
        circadian_clock: Reloj circadiano opcional para modulación adaptativa
    """
    
    def __init__(
        self,
        n_inputs: int = 1,
        n_reservoir: int = 100,
        n_outputs: int = 1,
        spectral_radius: float = 0.9,
        sparsity: float = 0.9,
        noise: float = 0.001,
        leak_rate: float = 1.0,
        circadian_clock: Optional['CircadianClock'] = None,
        use_circadian: bool = False,
        dropout: float = 0.0,
        learning_rate: float = 0.01,
        random_state: Optional[int] = None,
        topology: str = 'random',
        enable_stability_guard: bool = False
    ):
        # Validar parámetros
        if _UTILS_AVAILABLE:
            validate_esn_parameters(
                n_inputs, n_reservoir, n_outputs,
                spectral_radius, sparsity, noise
            )
        
        self.n_inputs = n_inputs
        self.n_reservoir = n_reservoir
        self.n_outputs = n_outputs
        self.spectral_radius = spectral_radius
        self.sparsity = sparsity
        self.noise = noise
        self.leak_rate = leak_rate  # Nuevo: para leaky integration
        self.use_circadian = use_circadian
        self.dropout = dropout
        self.base_learning_rate = learning_rate
        self.learning_rate = learning_rate
        
        # Soportar activación automática si use_circadian=True
        if self.use_circadian and circadian_clock is None and _check_circadian():
            from core.circadian import CircadianClock
            self.circadian_clock = CircadianClock(random_state=random_state)
        else:
            self.circadian_clock = circadian_clock
        
        # Inicializar generador aleatorio (API moderno)
        self.rng = np.random.default_rng(random_state)
        
        # === MOMENTO CERO (Standardized DNA) ===
        self.birth_time = int(time.time())
        seed = random_state if random_state is not None else self.birth_time
        
        # Usar utilidad compartida si está disponible
        if _UTILS_AVAILABLE:
            self.birth_hash = generate_birth_hash(seed, self.birth_time)
        else:
            self.birth_hash = self._generate_hash(seed, self.birth_time)
        
        self.topology = topology
        self.stability_guard = None
        if enable_stability_guard:
            self.enable_stability_guard()

        # Inicializar matrices
        self._initialize_weights()
        
        # Estado del reservoir
        self.state = np.zeros(n_reservoir)
        self._inference_mode: bool = False
        
        # Matriz de salida (la única que se entrena)
        self.W_out: Optional[np.ndarray] = None

    def _generate_hash(self, seed: int, timestamp: int) -> str:
        """Genera hash de nacimiento estandarizado (compatible con C/JS)."""
        state = seed ^ timestamp
        # LCG constants from C implementation (mixed/simplified)
        # Using a simple Python implementation to mimic the C logic 
        # C: state = (state * 1103515245 + 12345) & 0x7fffffff
        
        bytes_list = []
        curr = state & 0xFFFFFFFF
        for _ in range(16):
            curr = (curr * 1103515245 + 12345) & 0x7fffffff
            bytes_list.append(curr & 0xFF)
            
        return ''.join(f'{b:02x}' for b in bytes_list)
        
    def _initialize_weights(self):
        """Inicializa las matrices de pesos aleatorios u ortogonales."""
        # Matriz de entrada: conexiones aleatorias input -> reservoir
        self.W_in = self.rng.uniform(-1, 1, (self.n_reservoir, self.n_inputs))
        
        # Matriz del reservoir: conexiones recurrentes
        if getattr(self, 'topology', 'random') == 'orthogonal':
            if _UTILS_AVAILABLE:
                from utils.matrix_init import create_orthogonal_reservoir
                self.W_reservoir = create_orthogonal_reservoir(
                    size=self.n_reservoir,
                    spectral_radius=self.spectral_radius,
                    rng=self.rng
                )
            else:
                H = self.rng.standard_normal((self.n_reservoir, self.n_reservoir))
                Q, _ = np.linalg.qr(H)
                self.W_reservoir = self.spectral_radius * Q
        else:
            # Aplicamos escasez (sparsity) para eficiencia
            W = self.rng.uniform(-1, 1, (self.n_reservoir, self.n_reservoir))
            mask = self.rng.random((self.n_reservoir, self.n_reservoir)) > self.sparsity
            W *= mask
            
            # Escalar al radio espectral deseado para estabilidad
            if _UTILS_AVAILABLE:
                current_radius = compute_spectral_radius(W, method='auto', rng=self.rng)
            else:
                eigenvalues = np.abs(np.linalg.eigvals(W))
                current_radius = eigenvalues.max() if len(eigenvalues) > 0 else 0.0

            if current_radius > 0:
                W *= self.spectral_radius / current_radius
            
            self.W_reservoir = W
        
    def _update_state(self, input_vector: np.ndarray, training: Optional[bool] = None) -> np.ndarray:
        """
        Actualiza el estado del reservoir dado un input.
        
        Ecuación: state(t+1) = (1-α)*state(t) + α*tanh(W_in*input + W_reservoir*state(t) + noise)
        
        Donde α = leak_rate (1.0 = sin leak, <1 = memoria adicional).
        En modo inferencia (`training=False` o dentro de `predict()`), el dropout y el
        ruido de regularización se omiten para obtener predicciones deterministas.
        
        Args:
            input_vector: Vector de entrada
            training: Si True aplica regularización; si None usa `not self._inference_mode`
            
        Returns:
            Nuevo estado del reservoir
        """
        is_training = (not getattr(self, '_inference_mode', False)) if training is None else training
        # Proyección del input
        input_contribution = np.dot(self.W_in, input_vector)
        
        # Recurrencia del reservoir
        reservoir_contribution = np.dot(self.W_reservoir, self.state)
        
        # Ruido de regularización (solo en entrenamiento)
        if is_training and self.noise > 0.0:
            noise_contribution = self.noise * self.rng.standard_normal(self.n_reservoir)
            pre_activation = input_contribution + reservoir_contribution + noise_contribution
        else:
            pre_activation = input_contribution + reservoir_contribution
        
        # Nuevo estado con no-linealidad tanh
        new_state = np.tanh(pre_activation)
        
        # Leaky integration: mezcla estado anterior con nuevo
        if self.leak_rate < 1.0:
            self.state = (1 - self.leak_rate) * self.state + self.leak_rate * new_state
        else:
            self.state = new_state
            
        # Aplicar dropout modulado circadianamente solo durante entrenamiento
        if is_training and self.dropout > 0:
            current_dropout = self.dropout
            if self.circadian_clock and _check_circadian():
                c_state = self.circadian_clock.state()
                current_dropout = self.dropout * (1.0 - c_state.energy)
                
            if 0 < current_dropout < 1.0:
                mask = self.rng.random(self.n_reservoir) >= current_dropout
                self.state = (self.state * mask) / (1.0 - current_dropout)
        
        # Aplicar guardián de estabilidad en tiempo real con Jacobiano exacto si está activo
        if self.stability_guard is not None:
            is_stable, _ = self.stability_guard.check_state(
                self.state,
                W=self.W_reservoir,
                tanh_activation=new_state,
                leak_rate=self.leak_rate
            )
            if not is_stable:
                self.state = self.stability_guard.stabilize_state(self.state)
                
        # Verificar estabilidad numérica (opcional)
        if _UTILS_AVAILABLE:
            try:
                check_numerical_stability(self.state, "reservoir")
            except RuntimeError:
                raise
        
        return self.state

    def compute_effective_spectral_radius(self) -> float:
        """
        Retorna el radio espectral efectivo de la leaky-ESN:
            rho_eff = rho((1 - alpha) * I + alpha * W_reservoir)
        """
        if _UTILS_AVAILABLE:
            return compute_effective_spectral_radius(
                self.W_reservoir, leak_rate=self.leak_rate, method='auto', rng=self.rng
            )
        W_eff = (1.0 - self.leak_rate) * np.eye(self.n_reservoir) + self.leak_rate * self.W_reservoir
        return float(np.max(np.abs(np.linalg.eigvals(W_eff))))

    def compute_lyapunov_exponent(
        self,
        inputs: np.ndarray,
        washout: int = 100,
        n_exponents: int = 1
    ) -> np.ndarray:
        """
        Calcula el Exponente Máximo de Lyapunov (o espectro) mediante el método
        ortonormal QR de Benettin sobre el Jacobiano exacto del reservoir.
        """
        try:
            from esn.stability_guard import compute_lyapunov_spectrum
        except ImportError:
            from .stability_guard import compute_lyapunov_spectrum
        return compute_lyapunov_spectrum(
            self.W_in,
            self.W_reservoir,
            inputs,
            leak_rate=self.leak_rate,
            n_exponents=n_exponents,
            washout=washout,
            rng=self.rng
        )

    def enable_stability_guard(
        self,
        spectral_radius_max: Optional[float] = None,
        saturation_threshold: float = 0.995,
        max_saturation_ratio: float = 0.80,
        damping_factor: float = 0.90
    ) -> 'EchoStateNetwork':
        """
        Activa el guardián de estabilidad en tiempo real para el reservoir.
        """
        try:
            from esn.stability_guard import StabilityGuard
        except ImportError:
            from .stability_guard import StabilityGuard
            
        max_rho = spectral_radius_max if spectral_radius_max is not None else min(1.2, self.spectral_radius * 1.1)
        self.stability_guard = StabilityGuard(
            spectral_radius_target=self.spectral_radius,
            spectral_radius_max=max_rho,
            saturation_threshold=saturation_threshold,
            max_saturation_ratio=max_saturation_ratio,
            damping_factor=damping_factor
        )
        return self
    
    def fit(
        self,
        inputs: np.ndarray,
        outputs: np.ndarray,
        washout: int = 100,
        regularization: Optional[float] = 1e-6
    ) -> 'EchoStateNetwork':
        """
        Entrena SOLO la capa de salida mediante regresión lineal.
        
        El reservoir NUNCA se modifica. Esto es "La Nada es Todo":
        el reservoir aleatorio ya contiene toda la representación necesaria,
        solo necesitamos aprender a leerla.
        
        Si se proporciona circadian_clock, modula parámetros durante el entrenamiento:
        - Noise según fase circadiana (más ruido en DAWN/REM para exploración)
        - Logging de performance por fase
        
        Args:
            inputs: Secuencia de entrada (T, n_inputs)
            outputs: Secuencia objetivo (T, n_outputs)
            washout: Pasos iniciales a descartar (para que el estado converja)
            
        Returns:
            self (para encadenamiento)
        """
        # Validar y normalizar datos
        if _UTILS_AVAILABLE:
            inputs, outputs = validate_training_data(
                inputs, outputs, self.n_inputs, self.n_outputs, washout
            )
        else:
            # Fallback: asegurar dimensiones correctas
            if inputs.ndim == 1:
                inputs = inputs.reshape(-1, 1)
            if outputs.ndim == 1:
                outputs = outputs.reshape(-1, 1)
        
        T = inputs.shape[0]
            
        # Recolectar estados del reservoir
        states = np.zeros((T, self.n_reservoir))
        
        # Reset estado inicial
        self.state = np.zeros(self.n_reservoir)
        
        # Inicializar tracking circadian si está disponible
        phase_performance = {}
        base_noise = self.noise
        base_learning_rate = getattr(self, 'base_learning_rate', 0.01)
        
        # Pasar todos los inputs por el reservoir
        for t in range(T):
            # Modulación circadiana si disponible
            if self.circadian_clock and _check_circadian():
                circadian_state = self.circadian_clock.tick()
                
                # Ajustar noise según fase (más ruido en DAWN/REM)
                self.noise = base_noise * circadian_state.noise_mod
                
                # Ajustar learning rate según fase
                self.learning_rate = base_learning_rate * circadian_state.learning_rate_mod
                
                # Trackear performance por fase
                phase = circadian_state.phase.value
                if phase not in phase_performance:
                    phase_performance[phase] = {'count': 0, 'states': []}
                phase_performance[phase]['count'] += 1
                phase_performance[phase]['states'].append(np.copy(self.state))
            
            states[t] = self._update_state(inputs[t])
            
        # Logging de performance circadian
        if self.circadian_clock and phase_performance:
            logger.info("ESN Training - Performance por fase circadiana:")
            for phase, data in phase_performance.items():
                state_variance = np.var(np.array(data['states']))
                logger.info(f"  {phase}: {data['count']} steps, state variance: {state_variance:.6f}")
        
        # Reset noise y learning rate a valor base
        self.noise = base_noise
        self.learning_rate = base_learning_rate
            
        # Descartar período de "calentamiento" (washout)
        states_train = states[washout:]
        outputs_train = outputs[washout:]
        
        # Regresión Ridge optimizada (Cholesky SPD + opción GCV automática si regularization is None)
        if _UTILS_AVAILABLE:
            if regularization is None:
                best_lam, _ = select_optimal_ridge_lambda(states_train, outputs_train)
                reg_val = best_lam
            else:
                reg_val = float(regularization)
            self.W_out = ridge_regression(states_train, outputs_train, regularization=reg_val)
        else:
            # Fallback: método original
            reg = 1e-6 if regularization is None else float(regularization)
            A = states_train.T @ states_train + reg * np.eye(self.n_reservoir)
            B = states_train.T @ outputs_train
            self.W_out = np.linalg.solve(A, B)
        
        return self
    
    def predict(self, inputs: np.ndarray, reset_state: bool = False) -> np.ndarray:
        """
        Genera predicciones para una secuencia de entrada.
        
        Args:
            inputs: Secuencia de entrada (T, n_inputs)
            reset_state: Si resetear el estado antes de predecir
            
        Returns:
            Predicciones (T, n_outputs)
        """
        if self.W_out is None:
            raise ValueError("El modelo debe ser entrenado primero con fit()")
            
        T = inputs.shape[0]
        
        if inputs.ndim == 1:
            inputs = inputs.reshape(-1, 1)
            
        if reset_state:
            self.state = np.zeros(self.n_reservoir)
            
        predictions = np.zeros((T, self.n_outputs))
        prev_mode = getattr(self, '_inference_mode', False)
        self._inference_mode = True
        try:
            for t in range(T):
                state = self._update_state(inputs[t])
                predictions[t] = np.dot(state, self.W_out)
        finally:
            self._inference_mode = prev_mode
            
        return predictions
    
    def predict_generative(self, n_steps: int, initial_input: np.ndarray) -> np.ndarray:
        """
        Genera predicciones de forma autónoma (sin entrada externa).
        
        La salida en t se convierte en entrada en t+1.
        Esto demuestra que el modelo ha "aprendido" la dinámica del sistema.
        
        Args:
            n_steps: Número de pasos a generar
            initial_input: Input inicial para comenzar
            
        Returns:
            Secuencia generada (n_steps, n_outputs)
        """
        if self.W_out is None:
            raise ValueError("El modelo debe ser entrenado primero con fit()")
            
        predictions = np.zeros((n_steps, self.n_outputs))
        current_input = initial_input.reshape(1, -1) if initial_input.ndim == 1 else initial_input
        prev_mode = getattr(self, '_inference_mode', False)
        self._inference_mode = True
        try:
            for t in range(n_steps):
                state = self._update_state(current_input.flatten())
                output = np.dot(state, self.W_out)
                predictions[t] = output
                current_input = output  # Realimentación
        finally:
            self._inference_mode = prev_mode
            
        return predictions
    
    def get_memory_footprint(self) -> dict:
        """
        Calcula el uso de memoria del modelo.
        
        Returns:
            Diccionario con estadísticas de memoria
        """
        W_in_bytes = self.W_in.nbytes
        W_reservoir_bytes = self.W_reservoir.nbytes
        W_out_bytes = self.W_out.nbytes if self.W_out is not None else 0
        state_bytes = self.state.nbytes
        
        total = W_in_bytes + W_reservoir_bytes + W_out_bytes + state_bytes
        
        return {
            'W_in': W_in_bytes,
            'W_reservoir': W_reservoir_bytes,
            'W_out': W_out_bytes,
            'state': state_bytes,
            'total_bytes': total,
            'total_kb': total / 1024,
            'total_mb': total / (1024 * 1024)
        }
    
    def reset(self):
        """Resetea el estado del reservoir a ceros."""
        self.state = np.zeros(self.n_reservoir)

def generate_mackey_glass(n_samples: int = 2000, tau: int = 17, delta_t: float = 1.0) -> np.ndarray:
    """
    Genera la serie temporal Mackey-Glass.
    
    Esta es una serie caótica clásica usada para evaluar modelos de predicción.
    Es determinista pero altamente no-lineal.
    
    Args:
        n_samples: Número de muestras a generar
        tau: Parámetro de retardo (17 produce caos)
        delta_t: Paso temporal
        
    Returns:
        Serie temporal Mackey-Glass
    """
    # Inicialización
    history_len = tau
    x_history = np.ones(history_len) * 1.2
    x_t = 1.2
    
    series = np.zeros(n_samples)
    
    for t in range(n_samples):
        # Ecuación de Mackey-Glass
        x_tau = x_history[0]
        dx = delta_t * (0.2 * x_tau / (1.0 + x_tau**10) - 0.1 * x_t)
        x_t = x_t + dx
        
        # Actualizar historia
        x_history = np.roll(x_history, -1)
        x_history[-1] = x_t
        
        series[t] = x_t
        
    return series

if __name__ == "__main__":
    # Ejemplo básico de uso
    print("=== Proyecto Eón - ESN Demo ===\n")
    
    # Generar datos
    print("Generando serie Mackey-Glass...")
    data = generate_mackey_glass(2000)
    
    # Preparar datos de entrenamiento (predecir el siguiente valor)
    X = data[:-1].reshape(-1, 1)
    y = data[1:].reshape(-1, 1)
    
    # División train/test
    train_size = 1500
    X_train, X_test = X[:train_size], X[train_size:]
    y_train, y_test = y[:train_size], y[train_size:]
    
    # Crear y entrenar ESN
    print("Creando ESN con reservoir de 100 neuronas...")
    esn = EchoStateNetwork(
        n_inputs=1,
        n_reservoir=100,
        n_outputs=1,
        spectral_radius=0.9,
        sparsity=0.9,
        random_state=42
    )
    
    print("Entrenando (solo la capa de salida)...")
    esn.fit(X_train, y_train, washout=100)
    
    # Evaluar
    esn.reset()
    predictions = esn.predict(X_test)
    mse = np.mean((predictions - y_test)**2)
    
    print(f"\nResultados:")
    print(f"  MSE en test: {mse:.6f}")
    print(f"  RMSE en test: {np.sqrt(mse):.6f}")
    
    # Memoria
    memory = esn.get_memory_footprint()
    print(f"\nUso de memoria:")
    print(f"  Total: {memory['total_kb']:.2f} KB")
    
    print("\n✓ Demo completada. Ejecute demo_prediction.py para visualización.")
