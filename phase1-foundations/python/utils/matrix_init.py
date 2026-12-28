"""
Proyecto Eón - Inicialización de Matrices y Utilidades
======================================================

Funciones compartidas para evitar código duplicado en el motor ESN.

(c) 2024 SenseLab - Build with Sense
"""

import numpy as np
from typing import Optional, Tuple


def generate_birth_hash(seed: int, timestamp: int) -> str:
    """
    Genera hash de nacimiento estandarizado (compatible con C/JS).
    
    Usa el mismo algoritmo LCG que la implementación en C para garantizar
    que la misma semilla produzca el mismo hash en todas las plataformas.
    
    Args:
        seed: Semilla del generador aleatorio
        timestamp: Timestamp del nacimiento
        
    Returns:
        Hash hexadecimal de 32 caracteres
    """
    state = seed ^ timestamp
    bytes_list = []
    curr = state & 0xFFFFFFFF
    
    for _ in range(16):
        # LCG constants from C implementation
        curr = (curr * 1103515245 + 12345) & 0x7fffffff
        bytes_list.append(curr & 0xFF)
    
    return ''.join(f'{b:02x}' for b in bytes_list)


def spectral_radius_upper_bound(W: np.ndarray) -> float:
    """
    Cota superior garantizada O(n²) del radio espectral:
        rho(W) <= min(||W||_1, ||W||_inf, ||W||_F)
    Basada en el teorema de discos de Gershgorin y la desigualdad de Schur.
    """
    if W.size == 0:
        return 0.0
    abs_W = np.abs(W)
    inf_norm = float(np.max(np.sum(abs_W, axis=1)))
    one_norm = float(np.max(np.sum(abs_W, axis=0)))
    frob_norm = float(np.linalg.norm(W, ord='fro'))
    return min(inf_norm, one_norm, frob_norm)


def _arnoldi_spectral_radius(
    W: np.ndarray,
    krylov_dim: int = 24,
    tol: float = 1e-6,
    max_restarts: int = 4,
    rng: Optional[np.random.Generator] = None
) -> float:
    """
    Calcula el radio espectral de matrices no simétricas mediante iteración
    de Arnoldi en subespacio de Krylov con reinicios explícitos O(m * n²).

    A diferencia del Power Iteration real clásico —que oscila indefinidamente
    cuando los eigenvalores dominantes forman un par complejo conjugado
    lambda = r * exp(+-i*theta) o cuando W es fuertemente no normal— la
    proyección a la matriz de Hessenberg superior H_m captura con precisión
    espectral pares complejos conjugados y bloques no normales.
    """
    n = W.shape[0]
    m = min(n, max(4, krylov_dim))

    if rng is None:
        rng = np.random.default_rng(42)

    q = rng.standard_normal(n)
    q_norm = float(np.linalg.norm(q))
    if q_norm < 1e-14:
        return 0.0
    q /= q_norm

    prev_rho = 0.0
    best_rho = 0.0

    for _ in range(max_restarts):
        Q = np.zeros((n, m + 1), dtype=np.float64)
        H = np.zeros((m + 1, m), dtype=np.float64)
        Q[:, 0] = q

        k_eff = m
        for j in range(m):
            w = W @ Q[:, j]
            # Ortogonalización Gram-Schmidt modificada con doble paso (DGKS)
            for _reorth in range(2):
                h_proj = Q[:, :j + 1].T @ w
                w = w - Q[:, :j + 1] @ h_proj
                H[:j + 1, j] += h_proj

            h_next = float(np.linalg.norm(w))
            H[j + 1, j] = h_next
            if h_next < 1e-13:
                k_eff = j + 1
                break
            Q[:, j + 1] = w / h_next

        H_sub = H[:k_eff, :k_eff]
        ritz_vals, ritz_vecs = np.linalg.eig(H_sub)
        if len(ritz_vals) == 0:
            return 0.0

        idx = int(np.argmax(np.abs(ritz_vals)))
        best_rho = float(np.abs(ritz_vals[idx]))

        # Convergencia: subespacio invariante exacto o cambio relativo < tol
        if k_eff < m or abs(best_rho - prev_rho) <= tol * max(1.0, best_rho):
            return best_rho

        # Reinicio desde la parte real del vector de Ritz dominante
        v_ritz = Q[:, :k_eff] @ np.real(ritz_vecs[:, idx])
        v_norm = float(np.linalg.norm(v_ritz))
        if v_norm < 1e-13:
            v_ritz = Q[:, :k_eff] @ np.imag(ritz_vecs[:, idx])
            v_norm = float(np.linalg.norm(v_ritz))
        if v_norm < 1e-13:
            return best_rho
        q = v_ritz / v_norm
        prev_rho = best_rho

    return best_rho


def compute_spectral_radius(
    W: np.ndarray,
    method: str = 'auto',
    max_iter: int = 100,
    tol: float = 1e-6,
    rng: Optional[np.random.Generator] = None
) -> float:
    """
    Calcula el radio espectral (máximo eigenvalor absoluto) de una matriz.

    Métodos soportados:
    - 'exact': descomposición espectral completa LAPACK O(n³).
    - 'arnoldi': proyección de Krylov-Hessenberg O(m·n²), exacta para
      eigenvalores dominantes complejos conjugados y matrices no normales.
    - 'power': alias retrocompatible que usa Arnoldi en matrices no simétricas
      (evitando oscilaciones en pares complejos) o power iteration en simétricas.
    - 'auto': exacto para n < 50, Arnoldi para n >= 50.

    Args:
        W: Matriz cuadrada
        method: 'exact', 'arnoldi', 'power', o 'auto'
        max_iter: Presupuesto de iteraciones / dimensión máxima de Krylov
        tol: Tolerancia de convergencia
        rng: Generador aleatorio para vector inicial

    Returns:
        Radio espectral estimado
    """
    W = np.asarray(W, dtype=np.float64)
    n = W.shape[0]
    if n == 0:
        return 0.0

    # Atajo O(n²): matriz nula
    if spectral_radius_upper_bound(W) < 1e-14:
        return 0.0

    if method == 'auto':
        method = 'exact' if n < 100 else 'arnoldi'

    if method == 'exact':
        eigenvalues = np.abs(np.linalg.eigvals(W))
        return float(eigenvalues.max()) if len(eigenvalues) > 0 else 0.0

    if method in ('arnoldi', 'power'):
        krylov_dim = min(n, max(12, min(24, max_iter)))
        max_restarts = 2 if n >= 80 else 3
        return _arnoldi_spectral_radius(
            W, krylov_dim=krylov_dim, tol=tol, max_restarts=max_restarts, rng=rng
        )

    raise ValueError(f"Método de radio espectral no soportado: {method}")


def compute_effective_spectral_radius(
    W: np.ndarray,
    leak_rate: float = 1.0,
    method: str = 'auto',
    rng: Optional[np.random.Generator] = None
) -> float:
    """
    Calcula el radio espectral efectivo de una Leaky-Integrator ESN (Jaeger et al., 2007):
        W_eff = (1 - alpha) * I + alpha * W
        rho_eff = rho(W_eff)

    La Echo State Property (ESP) para neuronas con tasa de fuga alpha in (0, 1]
    requiere rho(W_eff) < 1, no solamente rho(W) < 1.
    """
    if not (0.0 < leak_rate <= 1.0):
        raise ValueError(f"leak_rate debe estar en (0, 1], recibido: {leak_rate}")
    if leak_rate == 1.0:
        return compute_spectral_radius(W, method=method, rng=rng)
    n = W.shape[0]
    W_eff = (1.0 - leak_rate) * np.eye(n, dtype=np.float64) + leak_rate * W
    return compute_spectral_radius(W_eff, method=method, rng=rng)


def create_reservoir_matrix(
    size: int,
    spectral_radius: float,
    sparsity: float,
    rng: np.random.Generator,
    method: str = 'auto'
) -> np.ndarray:
    """
    Crea una matriz de reservoir con radio espectral especificado.
    
    Esta función centraliza la lógica de creación de matrices que estaba
    duplicada en esn.py, recursive_esn.py y hebbian.py.
    
    Args:
        size: Tamaño de la matriz (size x size)
        spectral_radius: Radio espectral deseado (típicamente 0.9-0.99)
        sparsity: Proporción de conexiones cero (0.9 = 90% ceros)
        rng: Generador aleatorio NumPy
        method: Método para calcular spectral radius ('exact', 'power', 'auto')
        
    Returns:
        Matriz de reservoir normalizada
    """
    # Generar matriz aleatoria
    W = rng.uniform(-1, 1, (size, size))
    
    # Aplicar sparsity (máscara de conexiones)
    mask = rng.random((size, size)) > sparsity
    W *= mask
    
    # Calcular y normalizar spectral radius
    current_radius = compute_spectral_radius(W, method=method, rng=rng)
    
    if current_radius > 0:
        W *= spectral_radius / current_radius
    
    return W


def create_orthogonal_reservoir(
    size: int,
    spectral_radius: float = 0.9,
    rng: Optional[np.random.Generator] = None,
    method: str = 'cayley'
) -> np.ndarray:
    """
    Crea una matriz de reservoir ortogonal escalada al radio espectral deseado.
    
    Usa la transformada de Cayley sobre una matriz antisimétrica A = -A^T:
        W_orth = (I - A) @ (I + A)^{-1}
    Donde W_orth es estrictamente ortogonal (W_orth @ W_orth.T = I) y todos sus
    autovalores se sitúan exactamente sobre el círculo unitario (|λ_i| = 1).
    
    Al escalar W = spectral_radius * W_orth, absolutamente todos los modos
    dinámicos decaen uniformemente como rho^t, eliminando modos resonantes espurios
    y maximizando la capacidad de memoria lineal (MC).
    
    Args:
        size: Dimensión de la matriz cuadrada (size x size)
        spectral_radius: Radio espectral objetivo (rho)
        rng: Generador aleatorio NumPy
        method: 'cayley' (transformada analítica de Cayley) o 'qr' (vía descomposición QR)
        
    Returns:
        Matriz ortogonal escalada (size x size)
    """
    if rng is None:
        rng = np.random.default_rng()
        
    if method == 'qr':
        H = rng.standard_normal((size, size))
        Q, R = np.linalg.qr(H)
        d = np.diagonal(R)
        ph = d / np.abs(d)
        W_orth = Q * ph
    else:
        # Método Cayley (determinista, analítico y simétrico)
        M = rng.standard_normal((size, size))
        A = 0.5 * (M - M.T)  # Matriz antisimétrica pura: A^T = -A
        I = np.eye(size)
        # W_orth = (I - A)(I + A)^(-1)
        W_orth = np.linalg.solve(I + A, I - A)
        
    return spectral_radius * W_orth


def validate_esn_parameters(
    n_inputs: int,
    n_reservoir: int,
    n_outputs: int,
    spectral_radius: float,
    sparsity: float,
    noise: float
) -> None:
    """
    Valida parámetros de ESN y lanza excepciones con mensajes claros.
    
    Args:
        n_inputs: Número de entradas
        n_reservoir: Número de neuronas en el reservoir
        n_outputs: Número de salidas
        spectral_radius: Radio espectral
        sparsity: Escasez de conexiones
        noise: Nivel de ruido
        
    Raises:
        ValueError: Si algún parámetro es inválido
    """
    if n_inputs < 1:
        raise ValueError(f"n_inputs debe ser >= 1, recibido: {n_inputs}")
    
    if n_reservoir < 1:
        raise ValueError(f"n_reservoir debe ser >= 1, recibido: {n_reservoir}")
    
    if n_outputs < 1:
        raise ValueError(f"n_outputs debe ser >= 1, recibido: {n_outputs}")
    
    if not 0 < spectral_radius <= 2.0:
        raise ValueError(
            f"spectral_radius debe estar en (0, 2.0], recibido: {spectral_radius}. "
            "Valores típicos: 0.9-0.99"
        )
    
    if not 0 <= sparsity < 1:
        raise ValueError(
            f"sparsity debe estar en [0, 1), recibido: {sparsity}. "
            "Valor típico: 0.9 (90% de conexiones son cero)"
        )
    
    if noise < 0:
        raise ValueError(f"noise debe ser >= 0, recibido: {noise}")


def validate_training_data(
    inputs: np.ndarray,
    outputs: np.ndarray,
    n_inputs: int,
    n_outputs: int,
    washout: int
) -> tuple:
    """
    Valida y normaliza datos de entrenamiento.
    
    Args:
        inputs: Array de entradas
        outputs: Array de salidas objetivo
        n_inputs: Número de entradas esperadas
        n_outputs: Número de salidas esperadas
        washout: Período de washout
        
    Returns:
        Tupla (inputs_normalized, outputs_normalized)
        
    Raises:
        ValueError: Si las dimensiones no coinciden
    """
    # Normalizar dimensiones
    if inputs.ndim == 1:
        inputs = inputs.reshape(-1, 1)
    if outputs.ndim == 1:
        outputs = outputs.reshape(-1, 1)
    
    # Validar dimensiones de entrada
    if inputs.shape[1] != n_inputs:
        raise ValueError(
            f"Dimensión de entrada incorrecta: esperado {n_inputs}, "
            f"recibido {inputs.shape[1]}"
        )
    
    # Validar dimensiones de salida
    if outputs.shape[1] != n_outputs:
        raise ValueError(
            f"Dimensión de salida incorrecta: esperado {n_outputs}, "
            f"recibido {outputs.shape[1]}"
        )
    
    # Validar número de muestras
    if inputs.shape[0] != outputs.shape[0]:
        raise ValueError(
            f"inputs y outputs deben tener mismo número de muestras: "
            f"{inputs.shape[0]} vs {outputs.shape[0]}"
        )
    
    # Validar washout
    if washout >= inputs.shape[0]:
        raise ValueError(
            f"washout ({washout}) debe ser menor que número de muestras ({inputs.shape[0]})"
        )
    
    return inputs, outputs


def check_numerical_stability(state: np.ndarray, context: str = "reservoir") -> None:
    """
    Verifica estabilidad numérica del estado y advierte sobre problemas.
    
    Args:
        state: Estado del reservoir
        context: Contexto para mensajes de error
        
    Raises:
        RuntimeError: Si hay NaN o Inf
    """
    import warnings
    
    if np.any(np.isnan(state)):
        raise RuntimeError(
            f"Estado del {context} contiene NaN. "
            "Considera reducir spectral_radius o aumentar regularización."
        )
    
    if np.any(np.isinf(state)):
        raise RuntimeError(
            f"Estado del {context} contiene Inf. "
            "Revisa los valores de entrada."
        )
    
    # Advertir si estado está saturado (>90% en valores extremos de tanh)
    saturation = np.mean(np.abs(state) > 0.99)
    if saturation > 0.9:
        warnings.warn(
            f"Estado del {context} saturado ({saturation:.1%}). "
            "Considera reducir spectral_radius.",
            RuntimeWarning
        )


def ridge_regression(
    states: np.ndarray,
    targets: np.ndarray,
    regularization: float = 1e-6
) -> np.ndarray:
    """
    Calcula W_out usando Ridge Regression regularizada mediante descomposición de Cholesky.
    
    A = S^T @ S + λI es simétrica estrictamente definida positiva (SPD).
    La descomposición de Cholesky (A = L @ L^T):
    - Requiere solo O(n³/3) operaciones (la mitad de operaciones que LU y un tercio de Gauss-Jordan).
    - Es numéricamente incondicionalmente estable sin necesidad de pivoteo parcial.
    - Garantiza preservar el carácter definido positivo.
    
    Args:
        states: Estados del reservoir (T x n_features)
        targets: Objetivos (T x n_outputs)
        regularization: Factor de regularización Tikhonov (λ > 0)
        
    Returns:
        Matriz de pesos de salida W_out (n_features x n_outputs)
    """
    n_features = states.shape[1]
    reg = max(float(regularization), 0.0)
    
    # A = S^T @ S + λI
    A = states.T @ states + reg * np.eye(n_features, dtype=np.float64)
    
    # B = S^T @ Y
    B = states.T @ targets
    
    # Solver Cholesky para sistemas Simétricos Positivos Definidos (DPOSV en LAPACK)
    try:
        from scipy.linalg import solve
        return solve(A, B, assume_a='pos')
    except (ImportError, ValueError, np.linalg.LinAlgError):
        pass

    # Fallback Cholesky puro en NumPy con jitter adaptativo si está mal condicionado
    jitter = max(reg, 1e-12)
    for _ in range(4):
        try:
            L = np.linalg.cholesky(A)
            Z = np.linalg.solve(L, B)
            return np.linalg.solve(L.T, Z)
        except np.linalg.LinAlgError:
            A = A + jitter * np.eye(n_features, dtype=np.float64)
            jitter *= 10.0

    # Último recurso SVD mínimo-norma (nunca falla ante rango deficiente)
    W, _, _, _ = np.linalg.lstsq(states, targets, rcond=None)
    return W


def select_optimal_ridge_lambda(
    states: np.ndarray,
    targets: np.ndarray,
    candidates: Optional[np.ndarray] = None
) -> Tuple[float, float]:
    """
    Selecciona analíticamente la regularización Tikhonov óptima lambda* mediante
    Generalized Cross-Validation (Golub, Heath & Wahba, 1979) usando una única SVD.

    Fórmula exacta (sin re-entrenar por candidato):
        GCV(lambda) = (1 / T) * ||(I - H_lambda) Y||_F^2 / (1 - tr(H_lambda) / T)^2

    donde H_lambda = U diag(sigma_i^2 / (sigma_i^2 + lambda)) U^T y
        ||(I - H_lambda) Y||_F^2 = ||Y_perp||_F^2 + sum_i (lambda / (sigma_i^2 + lambda))^2 ||u_i^T Y||_2^2

    Complejidad: Una única SVD delgada O(T * M^2) + O(K * M) para K candidatos.

    Args:
        states: Matriz de estados del reservoir (T, M)
        targets: Matriz de objetivos (T, L)
        candidates: Array 1D de valores candidatos de lambda (default: malla log 1e-9..1e1)

    Returns:
        Tuple (best_lambda, best_gcv_score)
    """
    S = np.asarray(states, dtype=np.float64)
    Y = np.asarray(targets, dtype=np.float64)
    if Y.ndim == 1:
        Y = Y.reshape(-1, 1)

    T = S.shape[0]
    if candidates is None:
        candidates = np.logspace(-9, 1, 21)

    U, s, _ = np.linalg.svd(S, full_matrices=False)
    s2 = s ** 2
    UtY = U.T @ Y
    proj_sq = np.sum(UtY ** 2, axis=1)  # ||u_i^T Y||_2^2
    total_y_sq = float(np.sum(Y ** 2))
    perp_sq = max(0.0, total_y_sq - float(np.sum(proj_sq)))

    best_lam = float(candidates[0])
    best_gcv = float('inf')

    for lam in candidates:
        lam_f = float(lam)
        shrink = lam_f / (s2 + lam_f)
        rss = perp_sq + float(np.sum((shrink ** 2) * proj_sq))
        df = float(np.sum(s2 / (s2 + lam_f)))
        denom = max(1e-12, 1.0 - df / float(T))
        gcv = (rss / float(T)) / (denom ** 2)
        if gcv < best_gcv:
            best_gcv = gcv
            best_lam = lam_f

    return best_lam, best_gcv
