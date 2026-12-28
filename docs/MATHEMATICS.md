# Eón: Fundamentos Matemáticos

**Versión:** 2.5.0  
**Fecha:** 2026-12-27  
**Autor:** Proyecto Eón — SenseLab

---

## 1. Echo State Network (ESN) — Ecuaciones Fundamentales

### 1.1 Definición del Sistema

Una Echo State Network es un sistema dinámico discreto definido por tres matrices:

- **W_in** ∈ ℝ^{N×K} — Matriz de entrada (aleatoria, fija)
- **W** ∈ ℝ^{N×N} — Matriz del reservoir (aleatoria, fija, dispersa)
- **W_out** ∈ ℝ^{L×(N+K+1)} — Matriz de salida (única capa entrenada)

Donde:
- K = dimensión de entrada
- N = tamaño del reservoir (neuronas)
- L = dimensión de salida

### 1.2 Ecuación de Estado (Update)

El estado interno del reservoir en el tiempo *t* se actualiza como:

```
x(t) = (1 − α) · x(t−1) + α · tanh(W_in · u(t) + W · x(t−1))
```

Donde:
- **x(t)** ∈ ℝ^N — Vector de estado del reservoir en tiempo *t*
- **u(t)** ∈ ℝ^K — Vector de entrada en tiempo *t*
- **α** ∈ (0, 1] — Leak rate (tasa de fuga / integración)
- **tanh(·)** — Función de activación (tangente hiperbólica)

**Nota sobre α (leak rate):**
- α = 1.0 → Sin memoria de estados anteriores (ESN clásica)
- α → 0 → Alta inercia, memoria larga, respuesta lenta
- Valor típico en Eón: α = 0.3

### 1.3 Ecuación de Lectura (Readout)

La salida se calcula como:

```
y(t) = W_out · z(t)
```

Donde el vector extendido z(t) se define como:

```
z(t) = [1; u(t); x(t)] ∈ ℝ^{1+K+N}
```

El "1" es el término de bias, permitiendo que W_out aprenda un offset constante.

### 1.4 Washout (Descarte de Transitorios)

Los primeros T_w pasos temporales se descartan antes del entrenamiento para permitir que el reservoir alcance su régimen dinámico estable:

```
T_w ∈ [50, 300]  (típico para Eón)
```

Justificación: El reservoir necesita tiempo para que su estado x(t) refleje adecuadamente la historia temporal de la entrada.

---

## 2. Echo State Property (ESP) — Condición de Estabilidad

### 2.1 Definición

Una ESN satisface la Echo State Property si y solo si el efecto de cualquier estado inicial x(0) se desvanece asintóticamente:

```
∀ x(0), x'(0) :  lim_{t→∞} ||x(t) − x'(t)|| = 0
```

dado la misma secuencia de entrada u(1), u(2), ..., u(t).

### 2.2 Condición Necesaria: Radio Espectral

El **radio espectral** ρ(W) se define como:

```
ρ(W) = max{ |λ| : λ ∈ eigenvalores(W) }
```

**Condición suficiente (Jaeger, 2001):**

```
ρ(W) < 1
```

En Eón, se normaliza la matriz W del reservoir:

```
W ← (ρ_target / ρ(W)) · W
```

Donde ρ_target ∈ (0, 1) es el radio espectral objetivo (típico: 0.9).

### 2.3 Cálculo Eficiente del Radio Espectral — Iteración de Arnoldi, Cota de Gershgorin y ESP Leaky

Para matrices reales **no simétricas** (como el reservorio $W$ de una ESN), los eigenvalores dominantes forman frecuentemente un par complejo conjugado $\lambda_{1,2} = r e^{\pm i\theta}$. En ese caso, el método clásico de *Power Iteration* real oscila indefinidamente sin converger a $r$.

Eón reemplaza Power Iteration simple por una estrategia espectral rigurosa en tres niveles (`utils/matrix_init.py`):

1. **Cota superior garantizada $O(N^2)$ (Gershgorin / Schur):**
   $$\rho(W) \le \min\!\left(\|W\|_1,\; \|W\|_\infty,\; \|W\|_F\right)$$
   Permite certificar o descartar candidatos en tiempo cuadrático sin iteraciones.
2. **Proyección de Arnoldi en Subespacio de Krylov $O(m \cdot N^2)$:**
   Construye una base ortonormal $Q_m$ con doble ortogonalización Gram-Schmidt modificada (DGKS) y proyecta a una matriz de Hessenberg superior $H_m \in \mathbb{R}^{m \times m}$ ($m \ll N$). Los valores de Ritz $\max|\operatorname{eig}(H_m)|$ capturan con precisión espectral pares complejos conjugados y matrices fuertemente no normales. Para $N < 100$ se emplea LAPACK exacto; en C y JavaScript embebidos se usa el estimador geométrico de Gelfand $\exp\!\left(\frac{1}{K}\sum_{k=1}^K \ln\|W v_k\|_2\right)$.
3. **Radio Espectral Efectivo para Leaky-Integrator ESN (Jaeger et al., 2007):**
   Cuando $\alpha \in (0, 1)$, la matriz linealizada efectiva alrededor del origen es:
   $$\widetilde{W} = (1 - \alpha) I + \alpha W \implies \text{ESP requiere } \rho(\widetilde{W}) < 1$$
   Evaluado analíticamente vía `compute_effective_spectral_radius(W, leak_rate)`.

### 2.4 Dispersión (Sparsity) del Reservoir

La matriz W del reservoir tiene una densidad de conexión p ∈ [0.1, 0.25]:

```
P(W_ij ≠ 0) = p
```

Para N = 50, p = 0.2:
- Conexiones totales posibles: 50² = 2500
- Conexiones activas: 2500 × 0.2 = 500
- Ceros: 2000 (80% disperso)

**Beneficio computacional:** La multiplicación W·x se reduce de O(N²) a O(p·N²).

---

## 3. Entrenamiento: Regresión Ridge

### 3.1 Formulación

El entrenamiento de W_out se reduce a resolver:

```
W_out = Y · Z^T · (Z · Z^T + λ · I)^{-1}
```

Donde:
- **Z** = [z(T_w+1), z(T_w+2), ..., z(T)] ∈ ℝ^{(1+K+N)×T_train} — estados recolectados
- **Y** = [y_target(T_w+1), ..., y_target(T)] ∈ ℝ^{L×T_train} — salidas objetivo
- **λ** — Parámetro de regularización ridge (típico: 1e-6)
- **I** — Matriz identidad

### 3.2 Solución Optimizada por Factorización de Cholesky (L · L^T)

La matriz normal $A = Z · Z^T + \lambda · I \in \mathbb{R}^{M \times M}$ (donde $M = 1 + K + N$) es simétrica y **estrictamente definida positiva (SPD)**:
$$\forall v \neq 0, \quad v^T A v = \|Z^T v\|_2^2 + \lambda \|v\|_2^2 \ge \lambda \|v\|_2^2 > 0 \quad (\text{para } \lambda > 0)$$

Dado que $A$ es SPD, la solución no requiere inversión explícita ni descomposición general LU con pivoteo parcial ($O(\frac{2}{3} M^3)$ operaciones). Eón implementa la **descomposición de Cholesky**:
$$A = L \cdot L^T$$
donde $L$ es una matriz triangular inferior con elementos diagonales positivos:
$$L_{j,j} = \sqrt{A_{j,j} - \sum_{k=0}^{j-1} L_{j,k}^2}, \qquad L_{i,j} = \frac{1}{L_{j,j}} \left( A_{i,j} - \sum_{k=0}^{j-1} L_{i,k} L_{j,k} \right) \quad (i > j)$$

El sistema lineal $A \cdot W_{out}^T = Z \cdot Y^T$ se resuelve en dos pasos triangulares:
1. **Sustitución progresiva (Forward solve):** $L \cdot U = Z \cdot Y^T \quad \implies O(M^2 L_{out})$
2. **Sustitución regresiva (Back solve):** $L^T \cdot W_{out}^T = U \quad \implies O(M^2 L_{out})$

**Comparativa de Complejidad y Estabilidad:**
| Algoritmo | Flops ($M^3$) | Estabilidad Numérica | Pivoteo |
|-----------|---------------|----------------------|---------|
| Inversión Gauss-Jordan | $M^3$ | Pobre (división por pivotes pequeños) | Requerido |
| Factorización LU ($PA = LU$) | $\frac{2}{3} M^3$ | Moderada | Requerido |
| **Factorización de Cholesky ($LL^T$)** | $\mathbf{\frac{1}{3} M^3}$ | **Incondicionalmente Estable** | **No requerido** |

*Implementación:* En C embebido (`libAeon.c`), JavaScript (`aeon.js`) y Arduino (`Aeon.cpp`), la descomposición de Cholesky **in-place** sobrescribe el triángulo inferior de $A = S^T S + \lambda I$ con $L$, reduciendo a la mitad la memoria de pila SRAM y el tiempo de entrenamiento en ~60%. En Python (`utils.matrix_init.ridge_regression`), se invoca LAPACK `DPOSV` (`scipy.linalg.solve(..., assume_a='pos')`) con respaldo Cholesky adaptativo y fallback SVD mínimo-norma.

### 3.3 Regularización Ridge ($\lambda$) y Selección Automática GCV-SVD

La regularización evita overfitting y garantiza el condicionamiento estricto de la matriz:

```
MSE(λ) = ||Y − W_out · Z||² + λ · ||W_out||²
```

- $\lambda = 0$: Sin regularización $\implies$ riesgo de matriz mal condicionada o singular
- $\lambda \to \infty$: Regularización excesiva ($W_{out} \to 0$)
- $\lambda = 10^{-6}$: Valor por defecto en Eón (número de condición $\kappa(A) \le 1 + \sigma_{\max}^2 / \lambda$)
- **Selección automática (`regularization=None`):** Mediante **Generalized Cross-Validation (Golub, Heath & Wahba, 1979)** sobre una única SVD delgada $S = U \Sigma V^T$ (`select_optimal_ridge_lambda`):
  $$\operatorname{GCV}(\lambda) = \frac{\frac{1}{T}\|(I - H_\lambda) Y\|_F^2}{\left(1 - \frac{1}{T}\operatorname{tr}(H_\lambda)\right)^2}, \qquad \operatorname{tr}(H_\lambda) = \sum_{i=1}^M \frac{\sigma_i^2}{\sigma_i^2 + \lambda}$$
  Evalúa una malla logarítmica completa de candidatos $\lambda$ en $O(K M)$ sin re-entrenar el sistema.

---

## 4. Aprendizaje y Adaptación Online en Edge

### 4.1 Regla Delta LMS Normalizada (NLMS) para Microcontroladores

Para microcontroladores de memoria ultrarreducida (ej. Cortex-M0/M4 con < 8 KB RAM), mantener la matriz de covarianza $P \in \mathbb{R}^{N \times N}$ del algoritmo RLS ($O(N^2)$ memoria y operaciones) resulta prohibitivo.

Eón implementa la regla adaptativa **Normalized Least-Mean-Squares (NLMS)** en `aeon_online_train_step`:
$$W_{out}(t+1) = W_{out}(t) + \eta \cdot \frac{e(t) \cdot x(t)^T}{\|x(t)\|_2^2 + \epsilon}$$
Donde:
- $e(t) = y_{target}(t) - \hat{y}(t) = y_{target}(t) - W_{out}(t) x(t)$ es el error instantáneo de predicción.
- $\|x(t)\|_2^2 = \sum_{i=1}^N x_i(t)^2$ es la potencia instantánea del estado del reservoir.
- $\epsilon = 10^{-6}$ evita división por cero.
- $\eta \in (0, 1]$ es la tasa de aprendizaje adaptativa.

**Ventajas Técnicas en Edge:**
- **Memoria RAM:** $O(1)$ adicional (no almacena histórico ni matriz de covarianza).
- **Complejidad:** $2N$ operaciones MAC por paso ($O(N)$ vs $O(N^2)$ de RLS).
- **Invarianza de escala:** La normalización por $\|x(t)\|^2$ garantiza estabilidad ante picos de señal o ráfagas sensoriales.

### 4.2 Recursive Least Squares con Factorización U-D (Bierman-Thornton) y Anti-Windup

Para nodos Edge con mayor capacidad donde se requiere la tasa óptima de convergencia de RLS, Eón utiliza la **Factorización U-D** (`UDFactorizedRLS`, integrada por defecto en `StreamingESN`):
$$P(t) = U(t) \cdot D(t) \cdot U(t)^T$$
donde $U$ es triangular superior unitaria ($U_{ii} = 1$) y $D$ es diagonal con elementos estrictamente acotados $D_j \in [d_{\min}, d_{\max}]$ ($d_{\min} > 0$).
- **Garantía SPD:** $P(t)$ se mantiene matemáticamente definida positiva de por vida ($P \succ 0$), eliminando la divergencia por acumulación de errores de redondeo.
- **Protección Anti-Windup:** El techo $d_{\max}$ evita la explosión exponencial $D_j \propto \beta^{-t}$ durante períodos prolongados de baja excitación en sensores inactivos.
- Factor de olvido exponencial $\beta \in (0, 1]$ para seguimiento de sensores con deriva térmica.

### 4.5 Exponente Máximo y Espectro de Lyapunov (Benettin QR en Espacio Tangente)

Para monitorear la transición al caos en tiempo real (`esn/stability_guard.py`), Eón propaga una base tangente ortonormal $Q(t) \in \mathbb{R}^{N \times k}$ por el **Jacobiano exacto** de la Leaky-ESN:
$$J(t) = (1 - \alpha) I + \alpha \cdot \operatorname{diag}\!\left(1 - \tanh^2(a(t))\right) W$$
$$Q(t) R(t) = \operatorname{QR}\!\left(J(t) Q(t-1)\right), \qquad \lambda_i = \lim_{T\to\infty}\frac{1}{T}\sum_{t=1}^T \ln |R_{ii}(t)|$$
- $\lambda_{\max} < 0$: régimen subcrítico estable (ESP verificada).
- $\lambda_{\max} \approx 0$: borde del caos (máxima capacidad computacional).
- $\lambda_{\max} > 0$: régimen caótico inestable (pérdida de ESP).

### 4.3 Filtro de Resonancia Crítica en Dos Etapas (Power Iteration Filter)

Para el minado determinista de semillas óptimas (`UniversalMiner`), una matriz aleatoria dispersa $W \sim \mathcal{N}(0, 1)$ con densidad $p$ y tamaño $N$ tiene un radio espectral esperado por la Ley Circular de Girko:
$$\mathbb{E}[\rho(W)] \approx \sqrt{N \cdot p}$$

Para $N=50, p=0.1$, $\mathbb{E}[\rho] \approx 2.24$. Encontrar semillas con criticidad natural $\rho \in [0.90, 1.10]$ requiere evaluar miles de candidatos.
Eón implementa un **filtro en dos etapas**:
1. **Etapa 1 (Pre-filtro rápido, $O(k \cdot N^2)$):** Ejecuta $k=8$ iteraciones de potencia para aproximar el radio espectral mediante el cociente de Rayleigh $\|W v\|_2$. Si $|\rho_{fast} - 1.0| > \delta_{tol}$, la semilla se descarta en microsegundos.
2. **Etapa 2 (Validación exacta, $O(N^3)$):** Solo los candidatos pre-seleccionados pasan a la descomposición completa de eigenvalores LAPACK.
- **Aceleración:** Reduce el tiempo de búsqueda de semillas de 15 minutos a menos de 3 segundos (>98% de reducción de cómputo).

### 4.4 Reservorios Ortogonales vía Transformada de Cayley

Para tareas que requieren capacidad de memoria máxima sin desvanecimiento de gradientes, Eón genera matrices de reservoir estrictamente ortogonales ($W W^T = \rho^2 I$) mediante la **Transformada de Cayley**:
$$W = \rho \cdot (I - A)(I + A)^{-1}$$
donde $A = -A^T$ es una matriz antisimétrica aleatoria ($A_{ij} = -A_{ji}, A_{ii} = 0$).
- **Propiedad Espectral:** Todos los eigenvalores de $W$ se encuentran exactamente sobre la circunferencia de radio $\rho$ ($|\lambda_i| = \rho, \forall i$), eliminando modos decaídos o explosivos y maximizando la memoria de eco.

---

## 5. Aritmética de Punto Fijo Q8.8

### 5.1 Representación

Los valores se representan como enteros de 16 bits con signo (int16_t):

```
Valor real v ↔ Entero q = round(v × 2⁸)
```

| Propiedad | Valor |
|-----------|-------|
| Bits totales | 16 (1 signo + 7 entero + 8 fracción) |
| Rango | [-128.0, +127.99609375] |
| Resolución | 1/256 ≈ 0.00390625 |
| Cero | 0x0000 |
| Uno | 0x0100 (256) |
| Menos uno | 0xFF00 (-256) |

### 5.2 Operaciones Aritméticas

**Suma/Resta:** Directa en int16_t.
```c
int16_t sum = a + b;  // Overflow check requerido
```

**Multiplicación y Acumulación MAC sin Sesgo (Q16.16 → Q8.8):**
Para evitar el sesgo sistemático de $-0.5\text{ ULP}$ por MAC y la acumulación $N$-veces de error de truncamiento al desplazar dentro del bucle interno, `libAeon.c` acumula todo el producto punto en `int64_t` (Q16.16) y realiza un **único redondeo simétrico al entero más cercano** al final:
```c
static inline aeon_state_t q88_round_shift(int64_t acc) {
    if (acc >= 0) return (aeon_state_t)((acc + 128) >> 8);
    return (aeon_state_t)(-(((-acc) + 128) >> 8));
}
```
- Reduce la varianza del error de cuantización de cada producto punto en un factor **$N$ ($32\times$)**.
- Elimina por completo el sesgo DC y evita el desplazamiento a la derecha de enteros negativos (*implementation-defined* en C99).

### 5.3 Activación $\tanh$ en Punto Fijo — Aproximante Racional Padé [5/4]

Las series de Taylor truncadas de $\tanh(x)$ tienen radio de convergencia $\pi/2 \approx 1.57$ y pierden monotonía o exceden $1.0$ fuera de ese intervalo. Eón emplea el **aproximante racional Padé [5/4]** (fracción continua de Lambert) en `libAeon.c`, `aeon.js` y `Aeon.cpp`:
$$\tanh(x) \approx R_{5,4}(x) = x \cdot \frac{945 + 105 x^2 + x^4}{945 + 420 x^2 + 15 x^4}, \qquad |x| < 3.5$$
con saturación suave $\pm 1$ para $|x| \ge 3.5$.

**Propiedades demostradas:**
- Coincide con la serie de Maclaurin hasta $O(x^{11})$.
- Estrictamente monótona, impar y acotada en $[-1, 1]$ en todo $\mathbb{R}$ sin discontinuidades de salto.
- En Q8.8 con intermedios `int64_t` libres de overflow: error máximo verificado $\max|\hat{\tanh}(x) - \tanh(x)| = \mathbf{0.002225}$ ($\mathbf{0.57\text{ ULP}}$).

### 5.4 Error de Cuantización Q8.8 vs Float32 (`libAeon`, $N=32$)

| Métrica | Float32 (`libAeon`) | Q8.8 (v2.5 Padé + Q16.16) | Mejora vs Q8.8 legacy |
|---------|---------------------|---------------------------|-----------------------|
| MSE (predicción senoidal, seed 3) | 0.003804 | **0.003529** | **3.38× menor MSE** (antes 0.011926) |
| Error máx. $\tanh$ | 0.001822 | **0.002225** | **140× más preciso** (antes salto 0.31) |
| Memoria por peso | 4 bytes | **2 bytes** | 2× ahorro (4× vs float64) |
| Huella total `aeon_core_t` | ~1.4 KB | **1,328 bytes (1.30 KB)** | Constante |

---

## 6. Cuantización de Pesos

### 6.1 Cuantización Simétrica con Preservación Exacta del Cero y Recorte ACIQ

La cuantización asimétrica desplaza el cero ($0 \mapsto \pm\Delta/2$), convirtiendo matrices de reservorio 90% dispersas en densas ruidosas y destruyendo el radio espectral. Eón implementa **cuantización simétrica con cero exacto** (`quantization/quantizer.py`):
$$q_k(w) = \operatorname{clip}\!\left(\operatorname{round}\!\left(\frac{w}{\Delta^*}\right),\; -q_{\max},\; q_{\max}\right), \qquad q_{\max} = 2^{k-1} - 1, \qquad q_k(0) = 0$$
donde, para $k \le 4$ bits, el paso $\Delta^* = c^* / q_{\max}$ selecciona el umbral de recorte óptimo en sentido MSE (**ACIQ**, Banner et al. 2019) para impedir que outliers en $W_{out}$ aplasten los demás pesos a cero. Tras cuantizar $W_{\text{reservoir}}$, la escala se recalibra para conservar $\rho(\hat{W}) = \rho(W)$.

En cuantización adaptativa (`quantization/adaptive_quantizer.py`), cada nivel de bits $b \in \{8, 4, 2, 1\}$ comparte **una única escala simétrica por grupo** (16 bytes de metadatos por matriz en lugar de escalas por peso).

### 6.2 Cuantización 1-Bit con Escala Óptima $L_1$ (Protocolo de Sincronización)

La escala óptima en sentido de mínimo error cuadrático $\|w - \alpha \operatorname{sign}(w)\|_2^2$ sobre pesos no nulos $S = \{i : w_i \ne 0\}$ es cerrada (XNOR-Net / TWN):
$$\alpha^* = \arg\min_\alpha \|w - \alpha \operatorname{sign}(w)\|_2^2 = \frac{1}{|S|}\sum_{i \in S} |w_i|$$
Implementada tanto en Python (`quantizer.py`) como en C (`compute_optimal_1bit_scale` en `phase6-collective/src/quantization.c`) con empaquetamiento **MSB-first** alineado bit a bit con `protocol_1bit.py`.

### 6.3 Retención de Precisión por Nivel (Mackey-Glass, $N=100$, v2.5)

| Esquema | MSE (v2.5) | MSE Legacy | Compresión | Mejora |
|---------|------------|------------|------------|--------|
| Float64 (base) | 0.000362 | 0.000369 | 1.00× | Inferencia determinista |
| **8-bit simétrico** | **0.000376** | 0.000543 | **8.07×** | **96.1% retención** (antes 52.9%) |
| **4-bit simétrico (ACIQ + ESP)** | **0.001687** | 0.691686 | **16.12×** | **410× menor MSE** |
| **2-bit simétrico (ACIQ + ESP)** | **0.475786** | — | **32.16×** | Cero exacto preservado |
| **1-bit ($L_1$ óptimo)** | **0.512459** | 1.215819 | **64.02×** | **2.37× menor MSE** |
| **Adaptativa (escalas por tier)** | **0.276063** | — | **16.68×** | Overhead real incluido |

---

## 7. Plasticidad Hebbiana

### 7.1 Regla de Hebb (1949)

"Neuronas que disparan juntas, se conectan juntas":

```
ΔW_ij = η · x_i(t) · x_j(t)
```

Donde:
- η — Tasa de aprendizaje (típico: 1e-4 a 1e-3)
- x_i, x_j — Activaciones pre y post-sinápticas

### 7.2 Anti-Hebbian

Decorrelación de activaciones (especialización):

```
ΔW_ij = −η · x_i(t) · x_j(t)
```

**Resultado en Eón:** Anti-Hebbian logra **6× mejor MSE** que ESN estándar en adaptación continua, porque decorrelaciona las neuronas del reservoir, mejorando la diversidad de representaciones.

### 7.3 STDP con Trazas de Elegibilidad Exponenciales (Bi & Poo, 1998)

Para implementar el núcleo temporal de Bi & Poo en $O(N^2)$ sin buffer histórico, `HebbianESN` mantiene trazas exponenciales pre y post-sinápticas:
$$e^+(t) = e^{-1/\tau_+} e^+(t-1) + s_{\text{pre}}(t), \qquad e^-(t) = e^{-1/\tau_-} e^-(t-1) + s_{\text{post}}(t)$$
$$\Delta W = \eta \left( A_+ \, s_{\text{post}}(t)\, e^+(t)^T - A_- \, e^-(t)\, s_{\text{pre}}(t)^T \right)$$

### 7.3.1 Plasticidad Intrínseca (Intrinsic Plasticity — Schrauwen et al., 2008)

Para maximizar la entropía informacional de cada neurona del reservorio sin alterar la matriz recurrente $W$ ni comprometer $\rho(W)$, `HebbianESN(..., plasticity_type='intrinsic')` adapta la ganancia $a_i$ y sesgo $b_i$ en $y_i = \tanh(a_i \cdot \text{pre}_i + b_i)$ minimizando la divergencia de Kullback-Leibler $D_{\text{KL}}(p(y_i) \,\|\, \mathcal{N}(\mu, \sigma^2))$:
$$\Delta b_i = -\eta_{\text{IP}} \left( -\frac{\mu}{\sigma^2} + \frac{y_i}{\sigma^2}\left(2\sigma^2 + 1 - y_i^2 + \mu y_i\right) \right), \qquad \Delta a_i = \frac{\eta_{\text{IP}}}{a_i} + \Delta b_i \cdot \text{pre}_i$$
En Mackey-Glass ($N=100$), Intrinsic Plasticity reduce el MSE de `0.000344` a **`0.000181`** (**1.9× mejora**).

### 7.4 Regla Normalizada de Oja (1982)

La regla de Hebb clásica $\Delta W = \eta y x^T$ produce divergencia monótona de los pesos hacia el infinito, desestabilizando el radio espectral y requiriendo renormalizaciones matriciales $O(N^2)$ a cada paso.

Eón incorpora la **Regla de Oja**:
$$\Delta w_{ij} = \eta \cdot \left( y_i \cdot x_j - y_i^2 \cdot w_{ij} \right)$$
En notación matricial compacta:
$$\Delta W = \eta \cdot \left( y \cdot x^T - \text{diag}(y^2) \cdot W \right)$$
Donde:
- $y = x_{post}$ (activación post-sináptica).
- $x = x_{pre}$ (activación pre-sináptica).
- El término disipativo $-y_i^2 w_{ij}$ equilibra el crecimiento hebbiano y restringe asintóticamente el vector de pesos a la esfera unitaria ($\|w_i\|_2 \to 1$).
- **Propiedad Matemática:** Oja demostró que esta regla converge asintóticamente a la extracción del primer componente principal (PCA no lineal local) sin requerir renormalización espectral en cada paso temporal.

### 7.5 Embeddings Numéricos en Edge mediante Raíz Digital Cerrada $O(1)$

Para el procesamiento de lenguaje y series temporales simbólicas en microcontroladores (`phase7-language`), almacenar tablas densas de embeddings (ej. 50,000 tokens $\times$ 128 floats $\times$ 4 bytes $\approx 25.6\text{ MB}$) es inviable en chips con $\le 256\text{ KB}$ Flash.

Eón utiliza proyecciones hash deterministas con **raíz digital modular en forma cerrada**:
$$dr(n) = 1 + ((n - 1) \pmod 9) \quad \forall n \in \mathbb{Z}^+$$
con $dr(0) = 9$.

**Ventajas Técnicas:**
- **Tiempo de Ejecución:** $O(1)$ operaciones aritméticas simples de ALU (elimina bucles de conversión a cadenas `str()` y suma de dígitos decimales).
- **Consumo de Memoria:** $0\text{ bytes}$ de almacenamiento de tablas densas en Flash/RAM.
- Proyecta cualquier token arbitrario a una distribución acotada de armónicos sinusoidales de fase $\phi = \frac{dr(n)}{9} \cdot \pi$.

### 7.6 Estabilidad Espectral y Renormalización Periódica

Cuando se emplean reglas Hebbianas estándar, para mantener la Echo State Property sin degradar el rendimiento con cálculo continuo de eigenvalores:
$$\text{Si } t \equiv 0 \pmod{10} \implies \text{verificar } \rho(W)$$
$$\text{Si } \rho(W) > 1.1 \cdot \rho_{target} \implies W \leftarrow \left( \frac{\rho_{target}}{\rho(W)} \right) \cdot W$$

---

## 8. Protocolo 1-Bit — Análisis de Compresión

### 8.1 Estructura del Paquete

```
┌──────────────────────────────────────────────────┐
│ Header (14 bytes)                                │
├──────┬──────┬──────┬────────────┬───────────────┤
│ EON  │ Type │ Ver  │ Timestamp  │ Node ID       │
│ 3B   │ 1B   │ 1B   │ 4B         │ 4B            │
├──────┴──────┴──────┴────────────┴───────────────┤
│ Payload (⌈N/8⌉ bytes)                           │
│ Bit[i] = { 1 si W_out[i] ≥ 0                   │
│           { 0 si W_out[i] < 0                   │
└──────────────────────────────────────────────────┘
```

### 8.2 Cálculo de Compresión

Para N = 50 neuronas:

| Formato | Tamaño |
|---------|--------|
| JSON (float, ascii) | ~175 bytes |
| Binary (float32) | 14 + 50×4 = 214 bytes |
| Binary (float16) | 14 + 50×2 = 114 bytes |
| Binary (int8) | 14 + 50×1 = 64 bytes |
| **1-Bit** | **14 + ⌈50/8⌉ = 14 + 7 = 21 bytes** |

**Ratios de compresión:**
- vs JSON: 175/21 = **8.3×**
- vs float32: 214/21 = **10.2×**
- vs int8: 64/21 = **3.0×**

### 8.3 Tiempo de Aire LoRa

Para LoRa con SF10, BW=125kHz, CR=4/5:

```
T_air = T_preamble + T_payload

T_preamble = (n_preamble + 4.25) × T_symbol
T_symbol = 2^SF / BW = 2^10 / 125000 = 8.192 ms

Payload symbols:
  n_payload = 8 + max(ceil((8·PL − 4·SF + 28 + 16 − 20·H) / (4·(SF−2·DE))) × (CR+4), 0)
```

Para 21 bytes (1-Bit): T_air ≈ **51 ms**
Para 175 bytes (JSON): T_air ≈ **132 ms**

**Ahorro de tiempo de aire:** 2.6×

### 8.4 Energía por Transmisión

```
E_tx = P_tx × T_air
```

Con P_tx = 85 mW (LoRa @ 17dBm):

| Formato | T_air | E_tx |
|---------|-------|------|
| 1-Bit (21B) | 51 ms | 4.3 mJ |
| JSON (175B) | 132 ms | 11.2 mJ |

**Ahorro energético:** 2.6×

---

## 9. Análisis de Complejidad Computacional

### 9.1 Complejidad por Operación

| Operación | Complejidad | Para N=50 |
|-----------|-------------|-----------|
| Update (x(t)) | O(N² + N·K) | ~2,550 MACs |
| Readout (y(t)) | O(L·(N+K+1)) | ~52 MACs |
| Train (batch ridge) | O(N³ + T·N²) | ~125,000 + T·2,500 |
| Train (online, 1 paso) | O(N²) | ~2,500 MACs |
| Quantize (1-bit) | O(N) | ~50 ops |
| Hebbian update | O(N²) | ~2,500 MACs |

> **MAC** = Multiply-Accumulate (operación fundamental en procesamiento de señales)

### 9.2 Comparativa de Complejidad

| Modelo | Inferencia | Entrenamiento |
|--------|------------|---------------|
| **Eón (ESN-50)** | **O(N²) = 2,550** | **O(N²) = 2,500** |
| MLP (50-50-1) | O(N²) = 2,550 | O(T·N²) (backprop) |
| LSTM (50 units) | O(4·N²) = 10,000 | O(T·4·N²·depth) |
| CNN (3×3, 16 filtros) | O(C·F²·H·W) | O(T·C·F²·H·W·depth) |

**Ventaja clave:** Eón tiene la misma complejidad de inferencia que un MLP, pero con **memoria temporal inherente** y **entrenamiento O(N²)** en lugar de backpropagation.

---

## 10. Análisis Energético Teórico (Unidades Físicas Verificadas)

### 10.1 Energía por Inferencia (ARM Cortex-M4F @ 80 MHz)

Modelo: 1 MAC ≈ 1 ciclo (SIMD/DSP) a ~2 ciclos (escalar C) a $f_{\text{clock}} = 80\,\text{MHz}$ ($12.5\,\text{ns/ciclo}$).
Potencia CPU activa: $P_{\text{cpu}} = 50\,\text{mW} = 50 \times 10^{-3}\,\text{W}$ (@ 3.3 V, ~15 mA).

$$E_{\text{inference}} = P_{\text{cpu}} \times T_{\text{inference}}, \qquad T_{\text{inference}} = \frac{N_{\text{ciclos}}}{f_{\text{clock}}}$$

- **ESN-50 denso** ($2{,}602\text{ MACs}$, 1 ciclo/MAC):
  $$T_{\text{inference}} = \frac{2{,}602}{80 \times 10^6} = 32.5\,\mu\text{s} \implies E_{\text{inference}} = 50\,\text{mW} \times 32.5\,\mu\text{s} = \mathbf{1.625\,\mu\text{J}}\;(= 0.001625\,\text{mJ})$$
- **`libAeon` Q8.8 disperso ($N=32$, $\text{nnz}=230$, medido en `benchmark_energy.c`):**
  $294\text{ MACs} + \text{Padé [5/4]}\;(\approx 972\text{ ciclos escalares}) \implies T = \mathbf{12.15\,\mu\text{s}}, \; E = \mathbf{0.6075\,\mu\text{J}}$.

### 10.2 Energía por Ciclo Completo (Update + Predict + Learn, $N=50$ @ 80 MHz, 50 mW)

| Fase | MACs | Tiempo ($\mu$s) | Energía ($\mu$J) | Energía (mJ) |
|------|------|-----------------|------------------|--------------|
| Update ($x(t)$) | 2,550 | 31.9 | **1.595** | 0.00160 |
| Readout ($y(t)$) | 52 | 0.65 | **0.0325** | 0.000033 |
| Online NLMS ($O(N)$) | 100 | 1.25 | **0.0625** | 0.000063 |
| Online RLS ($O(N^2)$) | 2,500 | 31.3 | **1.563** | 0.00156 |
| **Total (solo inferencia)** | **2,602** | **32.5** | **1.628** | **0.00163** |
| **Total (inferencia + NLMS)** | **2,702** | **33.8** | **1.690** | **0.00169** |
| **Total (inferencia + RLS)** | **5,102** | **63.8** | **3.190** | **0.00319** |

### 10.3 Estimación de Vida de Batería

Suponiendo ciclo de trabajo: 1 inferencia/segundo, deep sleep entre ciclos.

| Batería | Capacidad | E_sleep/s | Vida estimada |
|---------|-----------|-----------|---------------|
| CR2032 | 225 mAh × 3V = 2,430 J | 0.037 mW | ~760 días |
| 2×AA | 2,500 mAh × 3V = 27,000 J | 0.037 mW | ~23 años* |
| LiPo 500mAh | 500 mAh × 3.7V = 6,660 J | 0.037 mW | ~5.7 años* |

*Asumiendo deep sleep dominante y auto-descarga despreciable (teórico).

> **Nota:** La vida real depende del ciclo de radio (LoRa TX/RX) que domina el consumo. Con 1 TX/minuto vía LoRa (~4.3 mJ/TX): CR2032 ≈ **6.5 días** con radio activa.

---

## 11. Métricas de Error y Rendimiento

### 11.1 MSE (Mean Squared Error)

```
MSE = (1/T) · Σ_{t=1}^{T} (y(t) − ŷ(t))²
```

### 11.2 NMSE (Normalized MSE)

```
NMSE = MSE / Var(y)
```

Permite comparar rendimiento entre señales de diferente escala.

### 11.3 Capacidad de Memoria (Memory Capacity Insesgada — Jaeger, 2002)

Mide cuántos pasos temporales pasados puede recordar el reservoir:

$$MC = \sum_{k=1}^{K} r^2\!\left(y_k^{\text{test}},\, u(t-k)\right) \le N$$

En `esn/memory_tuner.py`, `compute_memory_capacity()` resuelve simultáneamente todos los retardos $k=1\dots K$ mediante **una única factorización Cholesky**, evalúa $r^2$ **fuera de muestra (train/test split)** para eliminar el sesgo positivo in-sample $(N+1)/T$ y aplica el piso de significancia estadística de Dambre et al. (2012) ($r^2 > 3 / T_{\text{eval}}$). La autocorrelación $R_{uu}(\tau)$ se calcula en $O(N \log N)$ vía teorema de Wiener-Khinchin (FFT con *zero-padding*) e interpolación sub-muestra del cruce $1/e$.

### 11.5 Filtrado Kalman Joseph y Suavizador Retrospectivo RTS (`core/alchemy.py`)

Para eliminar la pérdida de positividad de la covarianza y el retardo de fase en preprocesamiento de sensores:
- **Actualización de Joseph:** $P_t = (1 - K_t)^2 P_{t|t-1} + K_t^2 R > 0$.
- **Suavizador Rauch-Tung-Striebel (RTS, pase retrospectivo):**
  $$C_t = \frac{P_{t|t}}{P_{t+1|t}}, \qquad \hat{x}_{t|T} = \hat{x}_{t|t} + C_t \left(\hat{x}_{t+1|T} - \hat{x}_{t|t}\right)$$
  Proporciona la estimación MMSE de fase cero sobre bloques de sensor.

### 11.6 Block Floating Point Q1.14 y `tanh` con Reducción de Rango (`libAeon_bfp.c`, `eon2c.py`)

Dado que las activaciones del reservorio satisfacen $x_i(t) \in [-1, 1]$, representar estados en **Q1.14** ($S = 2^{14} = 16{,}384$, resolución $1\text{ LSB} = 6.10 \times 10^{-5}$) multiplica por **64×** la resolución de Q8.8 conservando 16 bits por parámetro. Cada matriz de pesos comparte un exponente de bloque entero $e \in [-12, 12]$ tal que $W \approx 2^e \cdot W_q / 2^{14}$, evitando saturación de $W_{\text{out}}$.

Para evaluar $\tanh(x)$ en Q1.14 sin desbordamiento en `int64_t` ni llamadas a `math.h`:
1. Reducir repetidamente por mitades $z = x / 2^k$ ($k \le 2$) hasta $|z| \le 1.5$.
2. Evaluar Padé [5/4] en $z$ (error $< 2 \times 10^{-7} \approx 0.003\text{ LSB}$).
3. Reconstruir exactamente $k$ veces mediante la identidad hiperbólica de ángulo doble:
   $$\tanh(2z) = \frac{2\tanh(z)}{1 + \tanh^2(z)}$$
Resultado verificado sobre todo $\mathbb{R}$: monotonía estricta, imparidad exacta $\tanh(-x) = -\tanh(x)$ y error máximo absoluto **$4.3 \times 10^{-5} < 0.71\text{ LSB}$**.

### 11.7 U-D RLS en C99 con Olvido Direccional (`libAeon_rls_ud.c`)

En señales de bajo rango (ej. sinusoides puras en un reservorio de dimensión $N$), el olvido exponencial uniforme $\beta < 1$ infla exponencialmente los autovalores de $P = U D U^T$ en el espacio nulo (*covariance windup*). El olvido direccional modula el factor por modo según la información instantánea $I_j = f_j v_j = f_j^2 D_j \ge 0$:
$$\beta_{\text{eff}, j} = 1 - (1 - \beta)\frac{I_j}{I_j + \varepsilon} \in [\beta, 1], \qquad D_j^{\text{new}} = \operatorname{clip}\!\left(\frac{D_j \alpha_{j-1}}{\alpha_j \beta_{\text{eff}, j}},\; d_{\min},\; d_{\max}\right)$$
Garantiza $P \succ 0$ indefinidamente, cero *windup* en modos no excitados ($I_j = 0 \implies \beta_{\text{eff}, j} = 1$) y adaptación rápida ante deriva de concepto en modos activos.

### 11.8 Consenso Descentralizado Metropolis-Hastings 1-Bit y Delta-RLE (`mesh_consensus.py`, `protocol_1bit.py`)

Sobre un grafo mesh conexo $G = (V, E)$ sin servidor central, los pesos de mezcla de Metropolis-Hastings:
$$a_{ij} = \frac{1}{1 + \max(\deg(i), \deg(j))} \quad (i,j)\in E, \qquad a_{ii} = 1 - \sum_{j \in \mathcal{N}_i} a_{ij}$$
forman una matriz simétrica doblemente estocástica ($A = A^T$, $A\mathbf{1} = \mathbf{1}$, $\lambda_2(A) < 1$). Combinados con cuantización 1-bit óptima $L_1$ ($\alpha_i^* = \frac{1}{N}\|z_i\|_1$), Error-Feedback (EF21) y compresión diferencial XOR + LEB128 (`Delta-RLE`), el consenso converge hacia la media global mientras reduce el tráfico de radio a $O(k)$ bytes cuando $k \ll N$ signos cambian entre rondas.

### 11.9 Invariante de Co-Simulación Bit-Exacta (`BitExactESNSimulator` ↔ `eon2c`)

Tanto el simulador Python como el código C99 generado por `eon2c` aplican las mismas operaciones enteras (`int16_t` / `int32_t` / `int64_t`), el mismo redondeo simétrico (`round_shift`) y el mismo orden CSR de acumulación, garantizando formalmente:
$$\max_{t,\,o} \left| y_{q}^{\text{Python}}(t, o) - y_{q}^{\text{C99}}(t, o) \right| = 0\text{ LSB}$$

### 11.4 Kernel Quality (Separabilidad)

Mide la capacidad del reservoir para separar entradas distintas:

```
KQ = rank(Z) / min(T, N+K+1)
```

Valores cercanos a 1.0 indican que el reservoir genera estados suficientemente diversos.

---

## 12. Resumen de Constantes y Valores Típicos

| Parámetro | Símbolo | Valor típico | Rango |
|-----------|---------|--------------|-------|
| Neuronas del reservoir | N | 50 | [10, 200] |
| Leak rate | α | 0.3 | (0, 1] |
| Radio espectral | ρ | 0.9 | (0, 1) |
| Dispersión | p | 0.2 | [0.05, 0.3] |
| Regularización ridge | λ | 1e-6 | [1e-8, 1e-2] |
| Washout | T_w | 100 | [50, 300] |
| Learning rate (Hebbian) | η | 1e-4 | [1e-5, 1e-3] |
| Cuantización (producción) | k | 8 bits | {1, 4, 8, 16, 64} |
| Escala de entrada | s_in | 0.1 | [0.01, 1.0] |

---

## Referencias

1. Jaeger, H. (2001). "The echo state approach to analysing and training recurrent neural networks." GMD Report 148.
2. Lukoševičius, M. & Jaeger, H. (2009). "Reservoir computing approaches to recurrent neural network training." Computer Science Review, 3(3), 127-149.
3. Yildiz, I. B., Jaeger, H., & Kiebel, S. J. (2012). "Re-visiting the echo state property." Neural Networks, 35, 1-9.
4. Bi, G. & Poo, M. (1998). "Synaptic modifications in cultured hippocampal neurons." Journal of Neuroscience, 18(24), 10464-10472.
5. Verstraeten, D., et al. (2007). "An experimental unification of reservoir computing methods." Neural Networks, 20(3), 391-403.
6. Semtech. (2019). "LoRa and LoRaWAN: A Technical Overview." AN1200.22.

---

> **Implementación y Extensiones Futuras:** Para el plan de desarrollo de estabilidad numérica (Lyapunov, RLS U-D, reservoirs ortogonales y CMSIS-DSP), consultar el [Roadmap de Ingeniería y Fundamentos Matemáticos](ROADMAP.md).

---

*Proyecto Eón — SenseLab — Build with Sense*  
*© 2024-2026*
