"""
Proyecto Eón - Optimizador de Capacidad de Memoria y Sintonización Analítica
===========================================================================

Herramientas analíticas para medir y maximizar la Memory Capacity (MC) de Jaeger
y auto-sintonizar hiperparámetros (alpha, rho, s_in) según las propiedades
espectrales de las señales temporales del edge.

Fundamentos Matemáticos:
- Capacidad de memoria lineal: MC = sum_{k=1}^infty r^2(u(t-k), y_k(t)) <= N
- Acoplamiento de constante de fuga con autocorrelacion: alpha_opt = 1 - exp(-dt / tau_corr)

(c) 2024-2026 SenseLab - Build with Sense
"""

import numpy as np
from typing import Dict, Tuple, Optional, Any

try:
    from utils.matrix_init import ridge_regression
except ImportError:
    def ridge_regression(X: np.ndarray, Y: np.ndarray, regularization: float = 1e-6) -> np.ndarray:
        XtX = X.T @ X + regularization * np.eye(X.shape[1])
        XtY = X.T @ Y
        return np.linalg.solve(XtX, XtY)


def compute_memory_capacity(
    esn: Any,
    n_steps: int = 1500,
    max_delay: int = 50,
    washout: int = 200,
    ridge_lambda: float = 1e-6,
    rng: Optional[np.random.Generator] = None,
    train_ratio: float = 0.7
) -> Tuple[float, np.ndarray]:
    """
    Calcula la Capacidad de Memoria (Memory Capacity - MC) insesgada de Jaeger (2002).
    
    Evalúa qué tan bien el reservoir puede reconstruir entradas pasadas u(t-k)
    mediante regresión lineal sobre los estados del reservoir, usando:
    1. Una única factorización de Cholesky simultánea para todos los retardos k = 1..K
       (20-50x más rápido que resolver K sistemas por separado).
    2. Evaluación fuera de muestra (train/test split temporal) para eliminar el sesgo
       positivo de sobreajuste in-sample (N+1)/T por retardo, respetando rigurosamente
       la cota teórica de Jaeger MC <= N.
    
    Teorema de Jaeger: Para cualquier reservoir con N neuronas, MC <= N.
    
    Args:
        esn: Instancia de EchoStateNetwork (debe implementar _update_state o update)
        n_steps: Pasos de tiempo para la evaluación (típico 1000 - 3000)
        max_delay: Máximo retardo k a evaluar (típico <= N)
        washout: Pasos transitorios a descartar
        ridge_lambda: Parámetro de regularización ridge
        rng: Generador de números aleatorios
        train_ratio: Fracción de pasos válidos usada para ajustar readouts (resto: test)
        
    Returns:
        Tuple (total_mc, mc_per_delay_array)
    """
    if rng is None:
        rng = np.random.default_rng(42)
        
    # 1. Generar señal aleatoria i.i.d. uniforme en [-1, 1]
    u = rng.uniform(-1.0, 1.0, size=(n_steps, 1))
    
    # 2. Recolectar estados del reservoir (restaurando estado previo al terminar)
    prev_state = esn.state.copy() if hasattr(esn, 'state') else None
    if hasattr(esn, 'state'):
        esn.state = np.zeros(esn.n_reservoir)

    states = np.empty((n_steps, esn.n_reservoir), dtype=np.float64)
    x = np.zeros(esn.n_reservoir, dtype=np.float64)

    for t in range(n_steps):
        input_t = u[t]
        if hasattr(esn, '_update_state'):
            states[t] = esn._update_state(input_t)
        elif hasattr(esn, 'update'):
            esn.update(float(input_t[0]))
            states[t] = esn.state
        else:
            u_val = input_t[0]
            W_in = getattr(esn, 'W_in')
            W_res = getattr(esn, 'W_reservoir', getattr(esn, 'W', None))
            pre = W_in @ np.array([u_val]) + W_res @ x
            leak = getattr(esn, 'leak_rate', 1.0)
            x = (1.0 - leak) * x + leak * np.tanh(pre)
            states[t] = x

    if prev_state is not None:
        esn.state = prev_state

    # Descartar washout y considerar el retardo máximo
    valid_start = max(washout, max_delay)
    X = states[valid_start:]
    N_valid = len(X)
    if N_valid < 4:
        return 0.0, np.zeros(max_delay)

    # Construir matriz extendida [1; x(t)] y matriz de todos los retardos simultáneamente
    X_ext = np.hstack([np.ones((N_valid, 1)), X])
    Y_delays = np.empty((N_valid, max_delay), dtype=np.float64)
    u_flat = u.ravel()
    for k in range(1, max_delay + 1):
        Y_delays[:, k - 1] = u_flat[valid_start - k : n_steps - k]

    # División temporal train / test para evaluación insesgada out-of-sample
    split = int(N_valid * np.clip(train_ratio, 0.5, 0.9))
    if N_valid - split < 20:
        # Si la ventana es muy corta, evaluar sobre todo el conjunto
        X_tr, Y_tr = X_ext, Y_delays
        X_te, Y_te = X_ext, Y_delays
    else:
        X_tr, Y_tr = X_ext[:split], Y_delays[:split]
        X_te, Y_te = X_ext[split:], Y_delays[split:]

    # 3. Una sola factorización Cholesky para TODOS los K retardos a la vez
    W_all = ridge_regression(X_tr, Y_tr, regularization=ridge_lambda)  # (N+1, max_delay)
    Y_pred = X_te @ W_all  # (T_eval, max_delay)

    # 4. Coeficiente de determinación r² vectorizado por retardo
    t_centered = Y_te - np.mean(Y_te, axis=0, keepdims=True)
    p_centered = Y_pred - np.mean(Y_pred, axis=0, keepdims=True)
    num = np.sum(t_centered * p_centered, axis=0) ** 2
    denom = np.sum(t_centered ** 2, axis=0) * np.sum(p_centered ** 2, axis=0)

    mc_profile = np.zeros(max_delay, dtype=np.float64)
    valid_mask = denom > 1e-18
    mc_profile[valid_mask] = np.clip(num[valid_mask] / denom[valid_mask], 0.0, 1.0)

    # Corrección de piso de ruido estadístico (Dambre et al., 2012) en evaluación out-of-sample:
    # r² esperado por puro azar en T_eval muestras independientes es ~ 1 / T_eval
    noise_floor = 1.0 / max(1, len(Y_te))
    mc_profile = np.where(mc_profile > 3.0 * noise_floor, mc_profile, 0.0)

    total_mc = float(min(np.sum(mc_profile), float(esn.n_reservoir)))
    return total_mc, mc_profile


def analyze_signal_autocorrelation(signal: np.ndarray, max_lags: int = 50) -> Dict[str, Any]:
    """
    Analiza la autocorrelación temporal y el contenido frecuencial de una señal
    mediante el teorema de Wiener-Khinchin vía FFT O(N log N).
    
    Args:
        signal: Array 1D con la serie temporal del sensor
        max_lags: Lags temporales a evaluar
        
    Returns:
        Diccionario con métricas: tau_corr, acf, dominant_period, variance
    """
    sig = np.asarray(signal, dtype=np.float64).ravel()
    N = len(sig)
    if N < 10:
        raise ValueError("Señal demasiado corta para análisis de autocorrelación.")
        
    sig_centered = sig - np.mean(sig)
    var = float(np.var(sig_centered))
    
    if var < 1e-12:
        return {
            "tau_corr": 1.0,
            "acf": np.ones(max_lags),
            "dominant_period": 1.0,
            "variance": 0.0
        }
        
    # Autocorrelación exacta sin sesgo de envoltura circular vía FFT zero-padded O(N log N)
    max_l = min(max_lags, N // 2)
    n_fft = 1 << int(np.ceil(np.log2(2 * N)))
    fft_padded = np.fft.rfft(sig_centered, n=n_fft)
    acov = np.fft.irfft(fft_padded * np.conj(fft_padded), n=n_fft)[:max_l]
    norm_counts = np.arange(N, N - max_l, -1, dtype=np.float64)
    acf = (acov / norm_counts) / var
    acf[0] = 1.0
            
    # Estimar tiempo de correlación tau_corr (cruce de 1/e con interpolación lineal sub-muestra)
    threshold = 1.0 / np.e
    tau_corr = float(max_l)
    for lag in range(1, max_l):
        if acf[lag] < threshold:
            prev_val = acf[lag - 1]
            curr_val = acf[lag]
            denom = prev_val - curr_val
            frac = (prev_val - threshold) / denom if abs(denom) > 1e-12 else 0.0
            tau_corr = float((lag - 1) + np.clip(frac, 0.0, 1.0))
            break
        
    # Periodo dominante vía FFT de la señal centrada
    fft_vals = np.abs(np.fft.rfft(sig_centered))
    freqs = np.fft.rfftfreq(N)
    if len(fft_vals) > 1:
        dom_idx = 1 + int(np.argmax(fft_vals[1:]))
        dom_freq = freqs[dom_idx]
        dom_period = 1.0 / dom_freq if dom_freq > 0 else float(N)
    else:
        dom_period = float(N)
        
    return {
        "tau_corr": tau_corr,
        "acf": acf,
        "dominant_period": float(dom_period),
        "variance": var
    }


def auto_tune_esn_parameters(
    signal: np.ndarray,
    n_reservoir: int = 50,
    dt: float = 1.0
) -> Dict[str, Any]:
    """
    Sintoniza analíticamente los hiperparámetros óptimos para un ESN
    en función de la dinámica temporal del sensor.
    
    Args:
        signal: Muestra representativa de la serie temporal (sensor)
        n_reservoir: Número de neuronas planificadas en el microcontrolador
        dt: Intervalo de muestreo temporal
        
    Returns:
        Diccionario con configuración recomendada para despliegue edge:
        (leak_rate, spectral_radius, input_scale, washout, recommended_reservoir)
    """
    analysis = analyze_signal_autocorrelation(signal)
    tau_corr = analysis["tau_corr"]
    
    # 1. Leak rate acoplado a la inercia temporal
    # Senales rápidas (tau_corr pequeño) -> alpha alto (cercano a 1)
    # Senales lentas (tau_corr grande) -> alpha bajo (cercano a 0)
    leak_rate = float(np.clip(1.0 - np.exp(-dt / max(1.0, tau_corr)), 0.05, 1.0))
    
    # 2. Spectral radius: Para retención de memoria larga conviene rho proximo a 0.95-0.99
    # Para señales de alta frecuencia o impulsivas conviene rho mas bajo (0.7-0.85)
    if tau_corr > 10:
        spectral_radius = 0.95
    elif tau_corr > 3:
        spectral_radius = 0.90
    else:
        spectral_radius = 0.75
        
    # 3. Escalamiento de entrada según desviación estándar de la señal
    std_sig = np.sqrt(analysis["variance"])
    if std_sig > 1e-6:
        # Se busca que el argumento de tanh opere mayoritariamente en la zona casi lineal [-1, 1]
        input_scale = float(np.clip(0.5 / std_sig, 0.01, 2.0))
    else:
        input_scale = 1.0
        
    # 4. Washout proporcional al tiempo de memoria
    washout = int(min(150, max(30, int(tau_corr * 4))))
    
    return {
        "leak_rate": round(leak_rate, 4),
        "spectral_radius": spectral_radius,
        "input_scale": round(input_scale, 4),
        "washout": washout,
        "n_reservoir": n_reservoir,
        "signal_tau_corr": tau_corr,
        "signal_dominant_period": analysis["dominant_period"]
    }
