# AGENTS.md — Reglas y Estándares de Ingeniería para Agentes IA en Proyecto Eón

Este documento establece las reglas estrictas, invariantes matemáticos, convenciones de arquitectura y flujos de verificación que cualquier agente de IA o colaborador debe cumplir al trabajar en **Proyecto Eón (A.E.O.N. — Arquitectura Emergente y Optimización Neuromórfica)**.

---

## 1. Principios Fundamentales e Inviolables

1. **Zero Placeholders (Código Real de Producción):**
   - Está estrictamente prohibido dejar `TODO`, `FIXME`, funciones vacías, parámetros silenciados con `_ = param` sin implementar, respuestas simuladas o atajos de prueba en código de producción.
   - Los datos sintéticos o mocks únicamente están permitidos dentro de directorios `tests/` o scripts explícitos `simulate_*.py`.
2. **Inmutabilidad de `GENESIS.json`:**
   - **NUNCA modifiques `GENESIS.json`.** Es el certificado de nacimiento inmutable del proyecto y su integridad se verifica mediante SHA-256 en `phase2-core/libAeon/CMakeLists.txt`.
3. **Rigor Matemático Primero:**
   - Toda optimización o cambio en el núcleo (Python, C, JavaScript, Arduino/ESP32) debe preservar o mejorar las garantías numéricas formales (ESP, SPD, monotonía, conservación del cero, estabilidad en punto fijo).
   - Nunca introducir heurísticas ad-hoc si existe una formulación cerrada o numéricamente estable con igual o menor complejidad asintótica.
4. **Compatibilidad Retroactiva y Aliases de Ingeniería:**
   - El proyecto contiene terminología histórica/filosófica (ej. `TzimtzumESN`, `AlchemicalPipeline`, `EgregorProcessor`, `sacred_seed`).
   - **Siempre** conservar las clases, enums y métodos públicos existentes (y sus tests), exponiendo además aliases técnicos estándar de ingeniería (`DynamicPruningESN`, `DataConditioningPipeline`, `SwarmCoherenceMonitor`, `optimal_seed`) cuando corresponda.
5. **Licenciamiento Dual:**
   - Respetar el licenciamiento dual AGPLv3 (`LICENSE`) / Comercial (`COMMERCIAL_TERMS.md`). No incorporar dependencias con licencias incompatibles ni atribución de copyright incorrecta (organización: **SenseLab**).

---

## 2. Mapa de Arquitectura del Repositorio

| Ruta | Lenguaje / Stack | Responsabilidad |
|---|---|---|
| `phase1-foundations/python/` | Python 3.10+, NumPy, SciPy | Núcleo ESN (`esn/`, `bit_exact_simulator.py`, `event_gate.py`), compilador AOT `eon2c` (`compiler/`), álgebra lineal (`utils/`), U-D RLS (`learning/`), plasticidad (`plasticity/`), cuantización (`quantization/`), minado espectral, Kalman/RTS y anomalías (`core/`). Paquete editable `eon-py`. |
| `phase2-core/libAeon/` | ANSI C99 (`-Wall -Wextra -O2`) | Motor ESN ultraligero (~1.3 KB SRAM) en **Q8.8**, **BFP Q1.14** (`libAeon_bfp.c`, hook CMSIS-DSP + Event Gate) y `float32`. Incluye Cholesky *in-place*, Padé [5/4] `tanh`, NLMS online, **U-D RLS C99 con olvido direccional** (`libAeon_rls_ud.c`) y guardián de estabilidad. |
| `phase3-integration/` | JavaScript (UMD navegador + Node) | Motor `AeonCore` puro JS (`aeon.js`) con Cholesky `Float64`, Padé [5/4], Xorshift32 y NLMS online. |
| `phase4-hardware/` | C++ (Arduino / ESP32 / LoRa) | Librería `Aeon` (Q8.8 estados, Q0.7 pesos de reservorio, Q1.6 `W_out`, Cholesky *in-place*) y extensión `AeonESP32` (entropía hardware, afinidad por dominio, sync 1-bit). |
| `phase5-applications/` | C99 + Python | Aplicaciones IoT de referencia: `bio-monitor` (ECG/RR), `voice-command` (KWS 4 bandas) y `temperature_predictor.py`. |
| `phase6-collective/` | Python + C99 + MQTT/WS | Mente colectiva, `egregore.py`, `protocol_1bit.py` (cabecera 14 B MSB-first + **Delta-RLE**), `mesh_consensus.py` (FedAvg P2P), `crypto_auth.py` (Ed25519/OTA), `lora_adr.py` (Semtech AN1200.22), `quantum_sync.py` y `src/quantization.c`. Paquete editable `eon-collective`. |
| `phase7-language/` | Python + NumPy | `TinyLMv2` (vocabulario en Trie, Gematria O(1)) y `TinyAttention` single-head causal. Paquete editable `eon-language`. |
| `web/` | Flask + D3.js + Canvas + `aeon.js` | Servidor API REST (`server.py`), aprendizaje continuo (`learning.py`), Dashboard v2 y frontend estático (`web/static/`). Paquete editable `eon-web`. |
| `docs/`, `paper/`, `phase8-paper/` | Markdown + LaTeX | Documentación matemática formal (`MATHEMATICS.md`), benchmarks, roadmap y papers académicos compilados. |

---

## 3. Invariantes Matemáticos Obligatorios del Núcleo

Cualquier cambio en el núcleo debe respetar y verificar mediante pruebas los siguientes invariantes:

### 3.1 Estabilidad Espectral y Propiedad de Estado de Eco (ESP)
- **Ecuación de estado leaky-ESN:**
  $$x(t) = (1 - \alpha)\,x(t-1) + \alpha\,\tanh(W_{\text{in}} u(t) + W x(t-1) + \varepsilon_t)$$
- **Radio espectral no simétrico:** Para matrices reales no simétricas con eigenvalores dominantes complejos conjugados $\lambda = r e^{\pm i\theta}$, **NO usar Power Iteration real simple** ($\|W v_k\|_2$ oscila y no converge). Usar **iteración de Arnoldi en subespacio de Krylov** (`compute_spectral_radius(..., method='arnoldi')` en `utils/matrix_init.py`), descomposición exacta LAPACK para $N < 100$, o el estimador geométrico de Gelfand $\exp(\frac{1}{K}\sum \ln\|W v_k\|_2)$ en C/JS embebido.
- **ESP efectiva en neuronas leaky:** Verificar $\rho_{\text{eff}} = \rho((1 - \alpha)I + \alpha W) < 1$ (`compute_effective_spectral_radius`).
- **Exponente Máximo de Lyapunov (MLE):** Calcular mediante **propagación en espacio tangente de Benettin / QR** sobre el Jacobiano exacto $J(t) = (1-\alpha)I + \alpha \operatorname{diag}(1 - \tanh^2(a(t))) W$ (`StabilityGuard.update_jacobian_lyapunov` y `compute_lyapunov_spectrum`). Nunca usar sumas telescópicas $\frac{1}{T}\sum \ln(\delta_t / \delta_{t-1}) \to 0$.

### 3.2 Entrenamiento Batch y Online
- **Ridge Regression SPD:** Resolver $(S^T S + \lambda I) W_{\text{out}}^T = S^T Y$ exclusivamente mediante **Factorización de Cholesky ($A = L L^T$, $O(M^3 / 3)$)** — nunca mediante inversión explícita Gauss-Jordan. En C, JS y Arduino usar Cholesky *in-place* en el triángulo inferior para reducir a la mitad el uso de pila SRAM.
- **Selección automática de $\lambda$:** Cuando `regularization=None` en `EchoStateNetwork.fit()`, utilizar **Generalized Cross-Validation (GCV)** en una única SVD (`select_optimal_ridge_lambda`).
- **RLS Online Estable:** En Python, usar **Factorización U-D de Bierman-Thornton** (`UDFactorizedRLS`, integrada por defecto en `StreamingESN`) con acotamiento anti-windup $[d_{\min}, d_{\max}]$ para garantizar $P = U D U^T \succ 0$ indefinidamente.
- **Microcontroladores (< 8 KB RAM):** Usar **Normalized LMS (NLMS)** $O(M)$ (`aeon_online_train_step` / `onlineTrainStep`) con regularizador $\epsilon \ge 10^{-4}$ y redondeo simétrico al escribir en punto fijo.
- **Evaluación de MSE con Washout:** Al calcular el MSE post-entrenamiento tras un `reset()`, iterar **siempre** desde $t = 0$ hasta $T - 1$ actualizando el reservorio, y acumular el error únicamente para $t \ge T_{\text{washout}}$.

### 3.3 Aritmética de Punto Fijo y Activación en C / Embebido
- **Activación $\tanh(x)$:** Usar la **aproximación racional Padé [5/4]** (fracción continua de Lambert):
  $$\tanh(x) \approx x \cdot \frac{945 + 105x^2 + x^4}{945 + 420x^2 + 15x^4}, \quad |x| < 3.5$$
  con saturación suave $\pm 1$ para $|x| \ge 3.5$ e intermedios `int64_t` en punto fijo Q8.8 (monótona, acotada en $[-1, 1]$, error $\le 0.5\text{ ULP}$). **Prohibido** evaluar series de Taylor truncadas fuera de su radio de convergencia $\pi/2 \approx 1.57$.
- **Acumulación MAC sin sesgo:** En Q8.8 (`AEON_SCALE = 256`), acumular todo el producto punto en `int64_t` / `int32_t` (Q16.16) y aplicar **un único desplazamiento final con redondeo simétrico** (`q88_round_shift`), evitando truncar dentro del bucle interno y evitando `>>` sobre enteros negativos.
- **Coherencia de escala en Arduino (`Aeon.cpp`):** `_state` es Q8.8 (`>> 8`), `_W_in`/`_sparse_weight` son Q0.7 (`>> 7`) y `_W_out` es Q1.6 (`>> 6`). Nunca mezclar desplazamientos entre capas.

### 3.4 Plasticidad, Cuantización, Anomalías y Filtrado
- **Inferencia determinista:** En `EchoStateNetwork.predict()` y `predict_generative()` (modo `_inference_mode=True`), desactivar ruido de regularización, dropout y mutación sináptica Hebbiana.
- **STDP:** Implementar con trazas de elegibilidad exponenciales (Bi & Poo, 1998) usando estados distintos $x(t-2), x(t-1), x(t)$ — nunca comparar un estado consigo mismo.
- **Plasticidad intrínseca (IP):** Minimización online de $D_{\text{KL}}(p(x_i) \| \mathcal{N}(\mu, \sigma^2))$ (Schrauwen et al., 2008) sin alterar `W_reservoir`.
- **Cuantización:** Preservar exactamente el cero (`0.0 -> 0`) mediante cuantización simétrica para no densificar matrices dispersas; usar búsqueda MSE-óptima de umbral de recorte (ACIQ) en $\le 4$ bits, escala óptima $L_1$ sobre pesos no nulos en 1-bit ($\alpha^* = \frac{1}{|S|}\sum_{i\in S}|w_i|$) y recalibración espectral post-cuantización. En `AdaptiveQuantizer`, usar **escalas compartidas por nivel de bits** (nunca una escala `float32` distinta por cada peso).
- **Detección de Anomalías:** Mantener el estado continuo del ESN entre muestras (prohibido llamar `esn.reset()` en cada `detect()`), comparar $u(t)$ contra $\hat{u}(t \mid t-1)$ y **excluir anomalías confirmadas** de la actualización del baseline para evitar *anomaly poisoning*.
- **Filtrado Kalman (`alchemy.py`):** Usar actualización de covarianza en **forma de Joseph** $P = (1-K)^2 P_{\text{pred}} + K^2 R$, inicialización sin sesgo DC ($x_0 = y_0$) y suavizador retrospectivo **Rauch-Tung-Striebel (RTS)** de fase cero en modo batch.
- **Protocolo 1-Bit (Python ↔ C):** Cabecera canónica de **14 bytes Big-Endian**: `b"EON"` (3 B) + `type` (1 B) + `seed` (`uint32`, 4 B) + `count` (`uint16`, 2 B) + `scale` (`float32`, 4 B), seguido de payload empaquetado **MSB-first** (`quantize_1bit_msb` en C, `_pack_signs` en `protocol_1bit.py`).

---

## 4. Convenciones de Código y Portabilidad

### Python
- **RNG moderno:** Usar exclusivamente `np.random.default_rng(seed)` (o `core.xorshift.Xorshift32` para paridad bit a bit con C/JS). Prohibido introducir nuevos `np.random.seed()` o `np.random.RandomState`.
- **Imports limpios:** No añadir `sys.path.insert()` en módulos fuente. El repositorio provee 4 paquetes instalables en modo editable (`pip install -e phase1-foundations/python`, `phase6-collective`, `phase7-language`, `web`).
- **Excepciones específicas:** Prohibido capturar `except Exception:` de forma genérica en lógica de negocio o solvers; capturar explícitamente `(ValueError, KeyError, np.linalg.LinAlgError, OSError, ...)`.
- **Logging:** Usar `logging.getLogger(__name__)` en módulos de producción; reservar `print()` únicamente para scripts CLI, benchmarks y bloques `if __name__ == "__main__":`.
- **Type hints:** Anotar firmas públicas con `typing` (`Optional`, `Tuple`, `Dict`, `List`, `np.ndarray`).

### C / C++ (`phase2-core`, `phase4-hardware`, `phase5-applications`, `phase6-collective/src`)
- Compilar siempre limpio con **`-Wall -Wextra -O2 -std=gnu99`** (o `-std=c99` / `g++ -Wall -Wextra -O2`) sin warnings.
- Validar todos los punteros contra `NULL` y verificar retornos de `malloc`/`fopen`/`fread`.
- Respetar el layout ABI de `aeon_core_t` cuando existan archivos binarios serializados (`aeon_save`/`aeon_load`); extender funcionalidad con nuevas funciones antes que romper el struct sin incrementar `AEON_VERSION_MAJOR`.
- No redefinir macros de `libAeon.h` como `AEON_SCALE` en archivos de prueba o aplicaciones.

### JavaScript (`phase3-integration/aeon.js` y `web/static/js/aeon.js`)
- Mantener paridad matemática entre `phase3-integration/aeon.js` (módulo standalone/NPM) y `web/static/js/aeon.js` (interfaz web): ambos deben usar Cholesky *in-place* en `Float64` y calibración espectral real.
- Mantener compatibilidad dual navegador (`window.AeonCore`) y Node.js (`module.exports`).

---

## 5. Flujo Obligatorio de Verificación Antes de Finalizar

Antes de dar por concluida cualquier tarea, ejecutar las suites aplicables al área modificada:

```bash
# 1. Suite Python completa (Fases 1, 6, 7 y Web)
pytest -q phase1-foundations/python/tests phase6-collective/tests phase7-language/tests web/tests

# 2. Tests matemáticos y co-simulación bit-exacta 0-LSB (rápido, <3s)
pytest -q phase1-foundations/python/tests/test_mathematical_upgrades.py phase1-foundations/python/tests/test_eon2c_and_bit_exact.py phase6-collective/tests/test_edge_mesh_roadmap.py

# 3. Núcleo C: Makefile (test_core + test_roadmap_c) + Q8.8 + Float32
cd phase2-core && make test
gcc -Wall -Wextra -O2 -std=gnu99 -DAEON_USE_FIXED_POINT=1 libAeon/test_aeon.c libAeon/libAeon.c -lm -o /tmp/test_aeon_q88 && /tmp/test_aeon_q88
gcc -Wall -Wextra -O2 -std=gnu99 -DAEON_USE_FIXED_POINT=0 libAeon/test_aeon.c libAeon/libAeon.c -lm -o /tmp/test_aeon_f32 && /tmp/test_aeon_f32
gcc -Wall -Wextra -O2 -std=c99 -DAEON_USE_FIXED_POINT=0 tests/test_roadmap_c.c libAeon/libAeon.c libAeon/libAeon_rls_ud.c libAeon/libAeon_bfp.c -lm -o /tmp/test_roadmap_f32 && /tmp/test_roadmap_f32
rm -f /tmp/test_aeon_q88 /tmp/test_aeon_f32 /tmp/test_roadmap_f32

# 4. Build CMake + Verificación SHA-256 de GENESIS.json + CTest
mkdir -p /tmp/aeon_build && cd /tmp/aeon_build && cmake "$OLDPWD/libAeon" && make && ctest --output-on-failure && rm -rf /tmp/aeon_build

# 5. Motor JavaScript (Node.js)
cd phase3-integration && npm test

# 6. Aplicaciones C IoT y Protocolo 1-Bit C
gcc -Wall -Wextra -O2 -std=gnu99 phase5-applications/bio-monitor/bio_monitor.c phase2-core/libAeon/libAeon.c -lm -o phase5-applications/bio-monitor/bio_monitor
gcc -Wall -Wextra -O2 -std=gnu99 -DAEON_INPUT_SIZE=4 phase5-applications/voice-command/voice_kws.c phase2-core/libAeon/libAeon.c -lm -o phase5-applications/voice-command/voice_kws
gcc -Wall -Wextra -O2 -std=gnu99 phase6-collective/src/mock_mqtt.c phase6-collective/src/quantization.c -lm -o phase6-collective/src/mock_mqtt && ./phase6-collective/src/mock_mqtt
```

---

## 6. Reglas de Documentación y Unidades Científicas

1. **Consistencia de unidades físicas:** Verificar siempre órdenes de magnitud en cálculos de potencia y energía. Recordatorio explícito:
   $$E = P \times t \implies 50\,\text{mW} \times 32.5\,\mu\text{s} = 1.625\,\mu\text{J} = 0.001625\,\text{mJ}$$
   Nunca confundir $\text{mJ}$ con $\mu\text{J}$ (factor $1000\times$).
2. **Sincronización de documentos:** Cualquier mejora matemática o nueva métrica verificada debe reflejarse de forma consistente en:
   - `docs/MATHEMATICS.md` (ecuaciones formales y análisis de error)
   - `docs/benchmarks.md` (resultados reproducibles con fecha y versión)
   - `docs/ROADMAP.md` (estado de ítems completados)
   - `CHANGELOG.md` y `README.md` (conteo exacto de tests y resumen técnico)
3. **No dejar artefactos temporales en git:** Eliminar binarios temporales en `/tmp`, cachés o logs generados durante pruebas antes de finalizar.

---

*Proyecto Eón — SenseLab — Build with Sense*
