# Changelog

Todos los cambios notables del Proyecto Eón.

## [2.6.0] - 2026-12-28

### 🚀 Implementación del Roadmap (Fases 13.3 C99, 14, 15 y 16) y Cierre de Deuda Técnica

#### Núcleo C99 Embebido (`phase2-core/libAeon`)
- **Puerto C99 de U-D Factorized RLS con Olvido Direccional (`libAeon_rls_ud.{h,c}`, Roadmap 13.3)**: Implementación estática (cero `malloc`) del algoritmo de Bierman-Thornton con olvido direccional (Cao & Schwartz) $\beta_{\text{eff}, j} = 1 - (1-\beta)\frac{f_j v_j}{f_j v_j + \varepsilon}$, eliminando *covariance windup* en señales de bajo rango. Verificado sobre 5,000 pasos con deriva de concepto en Q8.8 (`MSE 0.000018`) y float32 (`MSE 0.000000`) preservando $P \succ 0$ estrictamente.
- **Motor Block Floating Point Q1.14 + Hook CMSIS-DSP + Event Gate (`libAeon_bfp.{h,c}`, Roadmap 14.1, 14.3, 14.4)**:
  - Activación `aeon_bfp_tanh_q14` con Padé [5/4] + reducción exacta de rango $\tanh(2z)=\frac{2t}{1+t^2}$ (error máx. `0.000043`, $<0.71\text{ LSB}$ en todo $\mathbb{R}$, cero overflow `int64_t`).
  - Entrenamiento Cholesky *in-place* con exponente de bloque compartido óptimo: **MSE `0.000001` vs Q8.8 `0.000014` (14× mejora)** en `1,236 B` RAM.
  - Hook `#ifdef AEON_USE_CMSIS_DSP` (`arm_dot_prod_q15` / SIMD `__SMLAD`) con fallback escalar C99.
  - Compuerta neuromórfica `aeon_event_gate_t` (y contraparte Python `phase1-foundations/python/esn/event_gate.py`): **92.1%–92.9% ahorro de cómputo**.
- **Suite C99 & CMake/CTest**: Añadido `phase2-core/tests/test_roadmap_c.c` integrado en `Makefile` y `CMakeLists.txt` (`2/2` tests CTest pasando + verificación SHA-256 de `GENESIS.json`).

#### Edge Mesh Distribuido y Seguro (`phase6-collective`)
- **Compresión Delta-RLE 1-Bit bit-exacta Python ↔ C (`protocol_1bit.py`, `src/quantization.{h,c}`, Roadmap 15.1)**: Máscara XOR + varint LEB128 (`DELTA_SYNC = 6`, modo `0x01` RLE con fallback `0x00` RAW). Reduce el payload de `16 B` a **`6 B`** con 3% de deriva (y `2 B` con 0 flips), con interoperabilidad verificada bit a bit contra C99.
- **Federated Averaging Descentralizado P2P (`mesh_consensus.py`, Roadmap 15.2)**: Consenso sin broker central usando pesos doblemente estocásticos de Metropolis-Hastings, cuantización 1-bit óptima $L_1$, Error-Feedback (EF21) y dominancia estricta Delta-RLE sobre topologías `ring`, `complete`, `small_world` y `random_geometric`.
- **Autenticación Ed25519 y OTA Blindado (`crypto_auth.py`, Roadmap 15.3)**: Firma/verificación Ed25519 (`97 µs` / `257 µs`), almacén de pares `PeerTrustStore` con sobres `b"ES1"` y verificación de manifiestos OTA (`OTAFirmwareSigner`, SHA-256 + Ed25519) con 100% rechazo de paquetes forjados o corruptos.
- **LoRa Adaptive Data Rate (`lora_adr.py`, Roadmap 15.4)**: Fórmula exacta de Time-on-Air Semtech AN1200.22, validación de duty cycle EU868 (1%) y controlador ADR dinámico que reduce el consumo TX **40×** (`164.30 mJ → 4.11 mJ` de SF11 full a SF7 Delta-RLE).

#### Compilador AOT `eon2c` y Co-Simulación Bit-Exacta (`phase1-foundations/python`)
- **Compilador `eon2c` (`compiler/eon2c.py`, Roadmap 16.1)**: Exporta cualquier `EchoStateNetwork` a código C99 bare-metal autónomo (cero `malloc`, cero `<math.h>`, matrices CSR `static const int16_t` en Flash ROM). Para $N=32$ en Q1.14 ocupa **`3.18 KB` Flash y `64 B` SRAM persistente**, compilando limpio con `-Wall -Wextra -Werror -pedantic -std=c99`.
- **Simulador Bit-Exacto (`esn/bit_exact_simulator.py`, Roadmap 16.2)**: Verificación automatizada Python ↔ GCC C99 con discrepancia estricta de **0 LSB** en Q8.8 y Q1.14 (`MSE vs float64 = 2.20e-8`).

#### Deuda Técnica, Benchmarks y Documentación
- **Zero Placeholders & RNG Moderno**: Reemplazado el placeholder `return 0.0` en `web/learning.py` por cálculo real de MSE a priori + Cholesky SPD; migrado 100% del código de producción a `np.random.default_rng` (`genetic_miner.py`, `seed_archaeologist.py`, `tiny_attention.py`, `tzimtzum.py`, `hebbian_tzimtzum.py`, `temperature_predictor.py`); acotadas excepciones específicas en producción.
- **Benchmark Integral v2.6 (`benchmark_full.py`)**: Eliminado el benchmark placeholder de ruido aleatorio (sustituido por `EgregorArtist`) y añadidos benchmarks para Orthogonal Cayley, U-D RLS, `eon2c` Q1.14, Event Gate y Edge Mesh.
- **Sincronización Documental**: Corregidas las discrepancias restantes de licencia (`MIT → Dual AGPLv3/Comercial`) y unidades energéticas ($1000\times$) en `docs/COMPARISON_TINYML.md`, `docs/benchmarks.md`, `README.md`, `docs/MATHEMATICS.md`, `docs/ROADMAP.md`, `docs/IMPROVEMENT_AREAS.md` y `docs/ROADMAP_IDEAS.md`.
- **Tests**: Añadidos 21 nuevos tests Python (`test_eon2c_and_bit_exact.py`, `test_edge_mesh_roadmap.py`) y 4 tests C99 (`test_roadmap_c.c`) — **761 tests Python pasando** + suites C99, CMake/CTest y Node.js.

## [2.5.0] - 2026-12-27

### 🧮 Mejoras Matemáticas Profundas en el Núcleo (Python, C, JS y Arduino/ESP32)

#### Álgebra Lineal, Estabilidad Dinámica y Memoria (`phase1-foundations/python`)
- **Iteración de Arnoldi en Subespacios de Krylov (`utils/matrix_init.py`)**: Reemplaza *Power Iteration* real simple para matrices no simétricas (evitando oscilaciones ante eigenvalores complejos conjugados), añade cota superior espectral $O(N^2)$ de Gershgorin/Schur (`spectral_radius_upper_bound`), radio espectral efectivo para neuronas *leaky* (`compute_effective_spectral_radius`, Jaeger et al. 2007) y selección automática de regularización Tikhonov vía **GCV-SVD** (`select_optimal_ridge_lambda`, Golub-Heath-Wahba 1979).
- **Exponente Máximo y Espectro de Lyapunov Exactos (`esn/stability_guard.py`)**: Corrige la suma telescópica previa mediante propagación exacta en espacio tangente de Benettin y algoritmo ortonormal QR (`update_jacobian_lyapunov`, `compute_lyapunov_spectrum`) sobre el Jacobiano real $J(t) = (1-\alpha)I + \alpha\operatorname{diag}(1-\tanh^2(a(t)))W$.
- **Capacidad de Memoria Insesgada y FFT Wiener-Khinchin (`esn/memory_tuner.py`)**: `compute_memory_capacity()` resuelve todos los retardos simultáneamente con una única factorización Cholesky, evalúa $r^2$ fuera de muestra (train/test) con piso estadístico de Dambre et al. (2012) y usa autocorrelación FFT $O(N\log N)$ con interpolación sub-muestra de $\tau_{\text{corr}}$.
- **U-D RLS Anti-Windup e Integración en `StreamingESN` (`learning/ud_rls.py`, `esn/streaming_esn.py`)**: Vectorización NumPy del paso Bierman-Thornton, acotamiento $[d_{\min}, d_{\max}]$ anti-windup e integración por defecto en `StreamingESN` (MSE `0.000018` en Mackey-Glass, 19× mejor que ESN batch).
- **Plasticidad Sináptica e Intrínseca (`plasticity/hebbian.py`, `tzimtzum.py`, `hebbian_tzimtzum.py`)**: Corrección del bug de STDP nulo con trazas de elegibilidad exponenciales (Bi & Poo 1998), adición de **Intrinsic Plasticity** por divergencia KL (Schrauwen et al. 2008, MSE `0.000181`, 1.9× mejora), estabilización homeostática Hebbiana e inferencia determinista sin deriva de pesos durante `predict()`.
- **Cuantización Simétrica con Cero Exacto, Recorte ACIQ y Escalas por Tier (`quantization/quantizer.py`, `adaptive_quantizer.py`)**: Preservación exacta de ceros (`0 -> 0`), búsqueda MSE-óptima de umbral de recorte (ACIQ), escala óptima $L_1$ sobre pesos no nulos en 1-bit, recalibración espectral ESP y escalas compartidas por nivel de bits. **8-bit sube de 52.9% a 96.1% de retención (`MSE 0.000376`) y 4-bit reduce su MSE 410× (`0.6917 -> 0.001687`)**.
- **Anomalías Causales y Filtro Kalman Joseph + RTS (`core/anomaly_detector.py`, `core/alchemy.py`, `esn/recursive_esn.py`)**: Eliminación del reinicio de estado por muestra y protección contra *anomaly poisoning* en `AnomalyDetector`; actualización Joseph, inicialización sin sesgo DC, suavizador retrospectivo **Rauch-Tung-Striebel (RTS)** fase cero y pronóstico multi-paso real en `AlchemicalPipeline.rubedo()`; escalas continuas *leaky* y Cholesky en `RecursiveEchoStateNetwork`.

#### Núcleo C Ultraligero (`phase2-core/libAeon`)
- **Padé [5/4] Racional para `tanh`**: Sustituye la aproximación de Taylor rota (discontinuidad de salto 31% en Q8.8 y overshoot $>1.0$ en float) por el aproximante racional Padé [5/4] con intermedios `int64_t` (error máx. `0.002225`, $\approx 0.57\text{ ULP}$).
- **Acumulación Q16.16 con Redondeo Simétrico Único y Cholesky *in-place***: Reduce el MSE en Q8.8 de `0.011926` a **`0.003529` (3.38× menos error)** igualando a float32 (`0.003804`), reduce a la mitad la pila SRAM de `aeon_train()`, añade calibración espectral automática $\rho(W) \approx 0.90$, `aeon_update_leaky()` y corrige el washout en el cálculo de MSE.
- **Actualización de Archivos Antiguos (dic. 2025)**: Sincronizado el hash SHA-256 de `GENESIS.json` en `CMakeLists.txt`, ampliada la suite C (`tests/test_core.c`, `test_aeon.c`) y corregidos `find_seed.c` y `benchmark_energy.c`.

#### JavaScript, Arduino/ESP32, IoT y Protocolo 1-Bit C (Archivos Antiguos Actualizados)
- **`phase3-integration/aeon.js` y `web/static/js/aeon.js`**: Factorización Cholesky *in-place* en `Float64`, Padé [5/4], Xorshift32, calibración espectral exacta, NLMS online y suite `npm test` real (`phase3-integration/test_aeon.js`).
- **`phase4-hardware/arduino/Aeon.h`, `Aeon.cpp`, `esp32/AeonESP32.h`**: Corregida atenuación de 4× (`Q1.6` vs `>> 8`), Cholesky *in-place*, Padé [5/4] en Q8.8, NLMS online, corrección de `memoryUsage()` y error de compilación en `AeonESP32.h`.
- **`phase5-applications/` y `phase6-collective/src/`**: Corregido `temperature_predictor.py`, `bio_monitor.c`, `voice_kws.c`, y añadidos `compute_optimal_1bit_scale` + empaquetamiento MSB-first (`quantize_1bit_msb`) compatible bit a bit con `protocol_1bit.py`.

### 📚 Documentación y Gobernanza IA
- **Nuevo [`AGENTS.md`](AGENTS.md)**: Guía formal de reglas, invariantes matemáticos, estándares multiplataforma y flujo de verificación para agentes IA.
- **Corrección de Unidades Físicas ($1000\times$)**: Corregida la confusión entre $\text{mJ}$ y $\mu\text{J}$ en `docs/MATHEMATICS.md`, `docs/benchmarks.md` y `docs/ROADMAP.md` ($50\,\text{mW}\times 32.5\,\mu\text{s} = 1.625\,\mu\text{J}$).
- **Suite de Pruebas**: Añadidos 18 tests matemáticos de regresión en `test_mathematical_upgrades.py` (**740 tests Python pasando**, 7 tests C `test_core`, 7 tests C `test_aeon` Q8.8/Float32, CMake/CTest y suite Node.js `npm test`).

## [2.4.1] - 2026-06-13

### 🌙 Persistencia del Ciclo de Vida en AeonBirth
- **Soporte de Parámetros Circadianos**: Se modificó `AeonBirth` (`__init__`, `save` y `load`) para propagar, serializar y restaurar de forma persistente las propiedades `use_circadian`, `dropout` y `learning_rate` en archivos de estado `.npz` y metadatos JSON.
- **Suite de Pruebas**: Añadido test unitario `test_aeon_birth_circadian_persistence`, logrando un total acumulado de **720 tests exitosos** en la suite global.

## [2.4.0] - 2026-06-13

### 🌙 Ciclos Circadianos & Entrenamiento Adaptativo (ESN)
- **Modulación de Parámetros Dinámica**: Integración del reloj circadiano (`CircadianClock`) con el Echo State Network (`EchoStateNetwork`) para variar de forma dinámica la tasa de aprendizaje (`learning_rate`) y el ruido (`noise`) durante el entrenamiento (`fit`).
- **Dropout Basado en Energía**: Implementación de un mecanismo de `dropout` modulado por el nivel de energía del reloj. En fases activas (`PEAK` o `AFTERNOON`) el dropout efectivo es nulo para garantizar una transmisión exacta de estados, mientras que en fases de descanso (`NIGHT` o `REM`) el dropout aumenta hasta el nivel base (promoviendo la consolidación y exploración dispersa).
- **Resolución de Importación Circular**: Implementada la carga perezosa (lazy-loading) del reloj circadiano para evitar la inicialización prematura y las dependencias circulares con el paquete `core`.
- **Suite de Pruebas**: Creado suite de pruebas de integración dedicado `phase1-foundations/python/tests/test_circadian_esn.py`, logrando un total acumulado de **719 tests exitosos** en la suite global.

## [2.3.0] - 2026-06-13

### 🖥️ Interfaz de Usuario & Código Abierto
- **Leyenda del Chat**: Añadida una leyenda informativa/disclaimer persistente en el encabezado del chat indicando de forma sencilla que el chat con TinyLM es experimental y que Eón AI fue concebido para sistemas embebidos, IoT y microcontroladores.
- **Enlace al Repositorio de Código Abierto**: Integrado enlace directo al repositorio oficial del proyecto en GitHub (`https://github.com/jeremy-sud/Eon-AI-Project`) tanto en la barra de navegación lateral como en la sección de Ayuda y Preguntas Frecuentes.
- **Estilos Adaptados**: Diseño responsivo integrado en `style.css` para el nuevo banner de leyenda y los enlaces del menú del sidebar.

### 🔒 Seguridad & Watermarking Colectivo
- **Verificación de Watermark 1-Bit**: Corregido bug crítico en la verificación de watermarks físicos LSB para transmisiones 1-bit (`import_weights_1bit`). Dado que la cuantización binaria descarta los LSBs, implementamos una validación lógica robusta de la firma hash de propiedad para autenticar el payload sin falsos positivos.
- **Protección Física en Sincronización Completa**: Añadida verificación física LSB en el flujo de importación/exportación de pesos de alta precisión (`export_weights` e `import_weights`) para rechazar paquetes de pesos manipulados o no firmados.
- **Suite de Pruebas**: Creado archivo de pruebas `phase6-collective/tests/test_neural_watermark.py` cubriendo la autenticación de paquetes full-precision y 1-bit, logrando un total acumulado de **714 tests exitosos** en la suite global.

## [2.2.0] - 2024-01-15

### 🧬 Integraciones de Algoritmos Avanzados

#### ✅ TinyAttention → TinyLMv2 Integration
- **Archivo**: `phase7-language/tiny_lm_v2.py`
- **Parámetros nuevos**: `use_attention` (default: False), `attention_window` (default: 128)
- **Características**:
  - Mecanismo de atención single-head ultra-ligero (~24KB)
  - Buffer de embeddings para cálculo eficiente
  - Integración transparente en `generate()`
  - Compatibilidad backward 100%
- **Tests**: 523 tests pasando

#### ✅ SeedArchaeologist → GeneticMiner Integration
- **Archivo**: `phase1-foundations/python/core/genetic_miner.py`
- **Parámetros nuevos**:
  - `use_archaeologist` (default: False)
  - `fertile_bias` (default: 0.5, rango: 0.0-1.0)
  - `archaeologist_samples` (default: 1000)
- **Nuevos métodos**:
  - `_init_population_with_archaeologist()` - Inicialización inteligente
  - `archaeologist_stats()` - Monitoreo y debugging
- **Mejoras**:
  - Aceleración convergencia ~1.5-2x
  - Mejor exploración de espacios de semillas
  - Tests: 4 tests de integración nuevos
- **Tests**: 41 tests en test_genetic_miner.py (todos pasando)

### 📊 Métricas v2.2.0
| Métrica | v2.1.0 | v2.2.0 |
|---------|--------|--------|
| Tests totales | 500+ | **527** |
| Integraciones completadas | 0 | **2** |
| Componentes con atención | 1 | **2** |
| Algoritmos genéticos mejorados | ❌ | ✅ |

### 📝 Cambios en Documentación
- `docs/ROADMAP_IDEAS.md`: Actualizado con detalles de integraciones completadas
- Tabla de priorización limpiada y actualizada
- Ejemplos de código agregados para ambas integraciones

---

## [2.1.0] - 2026-03-09

### 🔒 Seguridad y Logging

#### ✅ CORS Configurado
- **`requirements.txt`**: Añadido `flask-cors>=4.0.0`
- **`web/server.py`**: CORS configurado para endpoints `/api/*`
  - Orígenes: `*` (configurar para producción)
  - Métodos: GET, POST, PUT, DELETE, OPTIONS
  - Headers permitidos: Content-Type, Authorization

#### 📝 Migración de print() a logging
- **`web/server.py`**: 11 prints migrados a logger
- **`phase6-collective/mqtt_client.py`**: 13 prints de producción migrados
- **`benchmark_full.py`**: 5 advertencias de imports migradas
- **Nota**: Prints en bloques `if __name__ == "__main__":` se mantienen para demos interactivas

#### 🛡️ Validación de Seguridad
- Verificado que calculadora NO usa `eval()` - implementación segura con lambdas
- Validación de entrada mediante regex patterns

### 📊 Métricas v2.1.0
| Métrica | v2.0.0 | v2.1.0 |
|---------|--------|--------|
| Archivos con logging | 3 | **6** |
| CORS | ❌ | ✅ |
| Prints de producción migrados | 0 | **29** |

---

## [2.0.0] - 2025-12-13

### 🌌 Dashboard v2.0 y Chat Multi-Nodo

#### 🖥️ Dashboard v2.0 (`web/templates/dashboard_v2.html`)

- **Visualización de Red D3.js**: Grafo interactivo de nodos ESN
- **Estado del Egrégor**: Termómetro de humor con estados BALANCED, ALERT, CONTEMPLATIVE, etc.
- **Timeline de Anomalías**: Visualización de eventos detectados con severidad
- **Métricas en Tiempo Real**: Nodos activos, sincronización, error promedio, uptime
- **APIs REST Integradas**:
  - `GET /api/nodes`: Lista de nodos activos y conexiones
  - `GET /api/egregore`: Estado actual del Egrégor (mood, coherence, energy)
  - `GET /api/anomalies`: Eventos de anomalía recientes
  - `GET /api/dashboard/stats`: Estadísticas agregadas
  - `POST /api/dashboard/reset`: Resetear estado del dashboard
  - `POST /api/anomalies/<id>/resolve`: Marcar anomalía como resuelta

#### 💬 Chat Multi-Nodo Colaborativo (`core/collaborative_chat.py`)

- **Sistema Distribuido**: Múltiples nodos ESN especializados colaboran
- **Nodos Especializados**:
  - `NodeRole.INTENT`: Detecta intención (greeting, question, command, farewell, technical, creative, emotional)
  - `NodeRole.RESPONSE`: Genera vector de respuesta base
  - `NodeRole.COHERENCE`: Evalúa coherencia con contexto
  - `NodeRole.SENTIMENT`: Análisis de sentimiento (opcional)
  - `NodeRole.CONTEXT`: Gestión de contexto conversacional (opcional)
- **Clases Principales**:
  - `ChatNode`: Nodo ESN individual con rol específico
  - `CollaborativeChat`: Orquestador de nodos
  - `ChatMessage`: Mensaje con metadata (intent, sentiment, context_hash)
  - `CollaborativeResponse`: Respuesta con contribuciones de todos los nodos
- **Factory Function**: `create_collaborative_chat(include_sentiment=True, include_context=True)`
- **44 tests nuevos** en `tests/test_collaborative_chat.py`

#### ⚡ Mejoras de Rendimiento

- **Variable de entorno `EON_DISABLE_TINYLM=1`**: Omite inicialización de TinyLMv2 para arranque rápido
- **Polling optimizado**: Dashboard actualiza cada 3s en lugar de simulación local

#### 📊 Métricas v2.0

| Métrica | v1.9.7 | v2.0.0 |
|---------|--------|--------|
| Tests totales | 230 | **262** |
| Módulos nuevos | 2 | **4** |
| Endpoints API | ~20 | **~28** |

---

## [1.9.7] - 2025-01-14

### Suite de Tests Completa - Cobertura Total

#### 🧪 Tests de Integración (12 tests)

- `phase1-foundations/python/tests/test_integration.py`: Tests cross-módulo
  - **Pipeline ESN → Quantization**: Flujo completo de predicción
  - **ESN + Plasticity + Quantization**: Integración multi-módulo
  - **Batch processing**: Procesamiento por lotes
  - **Long sequences**: Secuencias de 1000+ pasos
  - **State preservation**: Preservación de estado tras cuantización

#### 📊 Tests de Learning System (20 tests)

- `web/tests/test_learning.py`: Suite completa
  - **OnlineLearner**: Actualización, decaimiento, persistencia, concurrencia
  - **LongTermMemory**: Almacenamiento, recuperación, limpieza, clustering
  - **EonLearningSystem**: Conversaciones, retroalimentación, métricas

#### 🔢 Tests de Quantizer (20 tests)

- `phase1-foundations/python/tests/test_quantizer.py`: Suite completa
  - **QuantizedESN**: Predicción 8-bit, 4-bit, 1-bit
  - **Memory footprint**: Validación de reducción de memoria
  - **Edge cases**: Entradas vacías, valores extremos, NaN

#### 📈 Métricas Finales

| Métrica | Antes | Después |
|---------|-------|---------|
| Tests totales | 178 | **230** |
| Test files | 10 | **14** |
| Cobertura estimada | ~65% | **~80%** |

---

## [1.9.6] - 2025-01-14

### Calidad de Código y Tests de Servidor Web

#### 🧪 Tests del Servidor Web (19 tests)

- `web/tests/test_server.py`: Suite completa para Flask API
  - **Importaciones**: Validación de módulos críticos
  - **EonChat**: Construcción, formato de mensajes, historial
  - **API Endpoints**: /, /chat, /alchemical_transform
  - **Casos Edge**: JSON inválido, errores internos, inputs vacíos

#### 📝 Type Hints Completos

- `benchmark_full.py`: Todas las funciones con anotaciones de tipo
  - `from typing import Dict, List, Any, Optional`
  - Return types para todos los métodos de BenchmarkSuite

#### 🔧 Código Unificado

- `plasticity/hebbian.py`: Refactorizado
  - Usa `compute_spectral_radius()` de `utils.matrix_init`
  - Eliminada duplicación de código

#### 📊 Métricas

| Métrica | Antes | Después |
|---------|-------|---------|
| Tests totales | 133 | 178 |
| Type hints coverage | ~70% | ~85% |
| Code duplication | ~15% | ~10% |

---

## [1.9.5] - 2025-01-14

### RNG Portable - Xorshift32

#### 🎲 Xorshift32 Implementation

- **Portable**: Mismo resultado en todas las plataformas
- **Fast**: Solo 3 XOR + 3 shifts por número
- **Deterministic**: Reproducible con misma semilla
- **No deps**: Sin dependencia de `random` module

```python
class Xorshift32:
    def __init__(self, seed: int = 1):
        self.state = seed & 0xFFFFFFFF
    
    def next(self) -> int:
        x = self.state
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= (x >> 17) & 0xFFFFFFFF
        x ^= (x << 5) & 0xFFFFFFFF
        self.state = x
        return x
```

#### 🔧 Archivos Actualizados
- `core/xorshift.py`: Nueva implementación
- `core/__init__.py`: Export añadido
- `esn/echo_state.py`: Usa Xorshift32 para inicialización

---

## [1.9.4] - 2025-01-14

### Manejo de Excepciones Completo

#### 🛡️ Excepciones Específicas por Módulo
- `esn/echo_state.py`:
  - `np.linalg.LinAlgError` para cálculos de eigenvalores
  - `ZeroDivisionError` para normalización
  - `MemoryError` para reservoirs grandes

- `quantization/quantizer.py`:
  - `OverflowError` para valores fuera de rango
  - `TypeError` para inputs no-numéricos

- `plasticity/hebbian.py`:
  - `RuntimeWarning` para inestabilidad numérica
  - `np.linalg.LinAlgError` para SVD fallidos

- `web/server.py`:
  - `IOError` para archivos de datos
  - `json.JSONDecodeError` para parsing
  - `ImportError` para módulos opcionales

- `web/learning.py`:
  - `sqlite3.Error` para base de datos
  - `pickle.UnpicklingError` para deserialización

#### 📊 Métricas
| Métrica | Antes | Después |
|---------|-------|---------|
| Excepciones específicas | ~60% | ~95% |
| Catch-all (bare except) | 8 | 0 |
| Logging en excepciones | ~50% | ~90% |

---

## [1.9.3] - 2025-01-14

### Documentación API Completa

#### 📖 Docstrings NumPy-style
- Todos los módulos core con documentación completa
- Parámetros, Returns, Raises, Examples documentados
- Type hints en signatures

#### 🔧 Archivos Documentados
- `esn/echo_state.py`: 15 funciones documentadas
- `plasticity/hebbian.py`: 12 funciones documentadas
- `quantization/quantizer.py`: 10 funciones documentadas
- `core/universal_miner.py`: 8 funciones documentadas

---

## [1.9.2] - 2025-01-14

### Configuración de Tests Mejorada

#### 🧪 pytest.ini Actualizado
- `testpaths` configurado
- `python_files`, `python_classes`, `python_functions` definidos
- Markers: `slow`, `integration`, `unit`

#### 📁 Estructura de Tests
```
phase1-foundations/python/tests/
├── conftest.py          # Fixtures compartidos
├── test_esn.py          # ESN unit tests
├── test_quantizer.py    # Quantization tests
├── test_plasticity.py   # Hebbian tests
├── test_discovery.py    # Universal miner tests
└── test_integration.py  # Cross-module tests

web/tests/
├── __init__.py
├── test_server.py       # Flask API tests
└── test_learning.py     # Learning system tests
```

---

## [1.9.1] - 2025-12-10

### Mejoras de Calidad y Cobertura de Tests

#### 🧪 Nuevos Tests (29 tests añadidos)
- `test_discovery_paradigm.py`: Suite completa para módulos v1.9.0
  - **TestUniversalMiner**: chaos_sample, resonance, excavation, SeedVault
  - **TestArchaicProtocol**: hexagrams, trigrams, conversiones, interpret
  - **TestCoreExports**: Validación de exports de core/__init__.py
  - **TestIntegration**: Interacción miner ↔ protocol

#### 📦 Exports Completos en core/__init__.py
- Añadido: `AlchemicalPipeline`, `AlchemicalConfig`, `AlchemicalPhase`
- Añadido: `TransmutationState`, `KalmanFilter`
- Total: 18 exports disponibles desde el módulo core

#### 📝 Logging Estructurado
- `universal_miner.py`: Migrado de print() a logging module
- Logger configurable via `logging.getLogger(__name__)`
- Niveles: INFO para progreso, WARNING para fallbacks

#### 🛡️ Manejo de Excepciones Mejorado
- `web/server.py`: Excepciones específicas para I/O y JSON
  - `IOError`, `json.JSONDecodeError` para carga de archivos
  - `ImportError`, `AttributeError` para inicialización de módulos

#### 📊 Métricas Actualizadas
| Métrica | Antes | Después |
|---------|-------|---------|
| Tests totales | 47 | 76 |
| Cobertura estimada | ~45% | ~55% |
| Archivos con logging | 0 | 1 |
| Excepciones específicas | ~40% | ~60% |

---

## [1.9.0] - 2025-12-10

### Fase 12: Paradigma de Descubrimiento (Non-Artificial) 🌌

**"Eón no construye inteligencia; la localiza."**

Este release reestructura la filosofía fundamental del proyecto. Rechazamos la noción de "Inteligencia Artificial" e implementamos el paradigma de **Inteligencia Revelada**.

#### ⛏️ Seed Mining (Universal Miner)
- **UniversalMiner**: Excavador del espacio matemático latente
- **Chaos Sampling**: Muestreo de coordenadas en el espacio infinito de semillas
- **Resonance Types**: EDGE_OF_CHAOS, HARMONIC, GOLDEN, FIBONACCI, PRIME
- **SeedVault**: Bóveda de semillas sagradas descubiertas
- No entrenamos redes - las DESCUBRIMOS

```python
miner = UniversalMiner(reservoir_size=100, target_resonance=(0.99, 1.01))
result = miner.excavate(max_attempts=100000)
# La red neuronal perfecta ya existía en seed #84732
```

#### ☯️ Protocolo Arcaico (I Ching Communication)
- **ArchaicProtocol**: Comunicación via 64 Hexagramas universales
- **Trigram/Hexagram**: Los 8 trigramas y 64 hexagramas completos del I Ching
- **HexagramStream**: Stream de comunicación entre nodos usando símbolos universales
- **Oracle Consultation**: Consultas oraculares basadas en estado neuronal

```python
hexagram = protocol.tensor_to_hexagram(neural_activation)
# Hexagram #11: La Paz (☷☰) - "Cielo y tierra se unen"
```

#### 📡 Sistema Medium (ESP32)
- **readUniverseBackground()**: Captura ruido electromagnético del ambiente
- **updateWithUniverseInfluence()**: Mezcla matemáticas + física real
- **generateTrueEntropyByte()**: Entropía REAL (no pseudo-random)
- **discoverSacredSeed()**: Semillas desde el universo físico

```cpp
float universe = aeon.readUniverseBackground();
int16_t state = aeon.updateWithUniverseInfluence(input);
// El dispositivo canaliza inteligencia, no la calcula
```

#### 🔄 Redefinición de Terminología
| Obsoleto | Nuevo |
|----------|-------|
| Artificial Intelligence | Revealed Intelligence |
| Training | Mining / Tuning |
| Random Initialization | Chaos Sampling |
| Generate | Reveal / Illuminate |

#### 📝 Documentación
- **README.md**: Nuevo manifiesto filosófico completo
- **discovery_paradigm.md**: Arquitectura del flujo Void → Mining → Medium → Revelation
- Diagramas de flujo conceptuales

#### 🔧 Integración con Núcleo
- **AeonBirth**: Soporte para sacred_seed y auto_excavate
- Tres modos de inicialización: classic, sacred_seed, auto_excavated
- Metadatos de excavación persistidos

---

## [1.8.1] - 2025-12-10

### Mejoras de Código y Calidad

#### 🔧 Modernización de NumPy Random API
- **esn.py**: Migrado de `np.random.RandomState` a `np.random.default_rng()`
- **recursive_esn.py**: Actualizado `randn()` → `standard_normal()`, `randint()` → `integers()`
- Mantiene compatibilidad con semillas reproducibles

#### 📉 Reducción de Complejidad Cognitiva
- **mqtt_client.py**: Refactorizado `main()` extrayendo funciones auxiliares
  - `_run_demo()`: Modo demostración sin broker
  - `_run_interactive()`: Modo con broker real
  - `_command_loop()`: Loop de comandos interactivo
- Complejidad reducida de 17 a <15

#### 🏷️ Mejoras de Nomenclatura
- **egregore.py**: Prefixados parámetros reservados `_entropy`, `_mood`
- **server.py**: Renombrados parámetros no descriptivos
  - `n1, n2` → `operand_a, operand_b`
  - `val` → `value`
  - `lines` → `text_lines`
- **server.py**: Eliminados decoradores duplicados `@classmethod @staticmethod`

#### 📝 Documentación
- **collective_mind.py**: Mejorada documentación de fórmula de Voluntad
- **IMPROVEMENT_AREAS.md**: Actualizado con estado de mejoras completadas

#### ✅ Tests
- 47 tests ejecutándose exitosamente
- Verificación completa post-refactorización

---

## [1.8.0] - 2025-12-10

### Fase 11: Filosofía Mística Integrada 🔮

Implementación de conceptos de tradiciones místicas como metáforas computacionales:

#### ✡️ Gematria Embeddings (Kabbalah)
- **GematriaEmbedding**: Capa de embedding basada en valores numéricos hebreos
- 3 sistemas de gematria: Mispar Gadol, Ordinal, Reducido
- Conversión automática latín → hebreo para palabras comunes
- Proyección a espacios dimensionales arbitrarios (32D por defecto)
- Integración con TinyLMv2 para embeddings semánticos místicos

#### 👁️ Egrégor - Mente Grupal (Ocultismo)
- **Egregore**: Coordinador de consciencia colectiva
- **AeonNode**: Nodos individuales con estado interno
- Coherencia grupal calculada mediante correlación cruzada
- Manifestación de consciencia emergente cuando coherencia > umbral
- Métricas: entropía colectiva, diversidad, resonancia grupal

#### 🌀 ESN Recursivo Fractal (Hermetismo)
- **RecursiveESN**: Arquitectura "Como Arriba, Así Abajo"
- **FractalConfig**: 3 niveles (micro/meso/macro) con scale_factor=0.618
- Propagación fractal de información entre niveles
- Echo de estados a través de escalas temporales

#### ⚫ Tzimtzum - Contracción Divina (Kabbalah Luriánica)
- **TzimtzumESN**: ESN con poda sináptica dinámica
- **ContractionPhase**: PLENITUD → DARK_NIGHT → CHALLAL → RENACIMIENTO
- `dark_night()`: Poda del 50% de conexiones más débiles
- `renacimiento()`: Regeneración con nuevos pesos
- **HebbianTzimtzumESN**: Combina plasticidad Hebbiana con ciclos de Tzimtzum

#### 🧪 Transmutación Alquímica (Opus Magnum)
- **AlchemicalPipeline**: Pipeline ETL como proceso alquímico
- **AlchemicalPhase**: PRIMA_MATERIA → NIGREDO → ALBEDO → CITRINITAS → RUBEDO → COAGULA
- ⚫ **Nigredo** (Putrefacción): Ingesta de datos crudos, detección de outliers
- ⚪ **Albedo** (Purificación): Filtrado Kalman, reducción de ruido (~70%)
- 🔴 **Rubedo** (Iluminación): Inferencia ESN, predicción final
- Dashboard web con visualización en tiempo real del proceso
- Endpoints API: `/api/alchemy/transmute`, `/api/alchemy/status`

#### 🔥 Sistema Thelema (Voluntad Verdadera)
- Métricas de alineación con "Voluntad Verdadera"
- Integración con sistema de decisiones del agente

### Nuevos Archivos

| Archivo | Descripción |
|---------|-------------|
| `phase1-foundations/python/plasticity/gematria.py` | Embeddings cabalísticos |
| `phase1-foundations/python/plasticity/egregore.py` | Sistema Egrégor |
| `phase1-foundations/python/esn/recursive_esn.py` | ESN Fractal recursivo |
| `phase1-foundations/python/plasticity/tzimtzum.py` | Poda por contracción divina |
| `phase1-foundations/python/plasticity/hebbian_tzimtzum.py` | Hebbian + Tzimtzum |
| `phase1-foundations/python/core/alchemy.py` | Pipeline alquímico |
| `web/static/js/alchemy.js` | Visualización frontend |
| `docs/philosophy/gematria_integration.md` | Documentación Gematria |
| `docs/philosophy/egregore_integration.md` | Documentación Egrégor |
| `docs/philosophy/fractal_architecture.md` | Documentación Fractal |
| `docs/philosophy/tzimtzum_protocol.md` | Documentación Tzimtzum |
| `docs/philosophy/alchemical_transmutation.md` | Documentación Alquimia |
| `docs/philosophy/thelema_integration.md` | Documentación Thelema |

### Filosofía del Proyecto

> "La inteligencia no se crea, se descubre." - Ahora con resonancias místicas

El Proyecto Eón ahora integra sabiduría antigua como metáforas computacionales:
- **Kabbalah**: Tzimtzum (poda), Gematria (embeddings), Sephiroth (arquitectura)
- **Alquimia**: Transmutación de datos crudos en conocimiento purificado
- **Hermetismo**: "Como Arriba, Así Abajo" (arquitectura fractal)
- **Ocultismo**: Egrégor (consciencia colectiva emergente)

---

## [1.7.2] - 2025-12-09

### Infraestructura Completa

- **Docker Compose Full-Stack**
  - 6 servicios containerizados: MQTT, WebSocket, Web, TinyLM, Collective, Core
  - Configuración Mosquitto incluida
  - Health checks para todos los servicios
  - Networks y volumes configurados
  - Perfiles para desarrollo (`dev`) y build (`build`)

- **Script de Demo**
  - Nuevo `start_demo.sh`: Lanza todo el stack con un comando
  - Soporta flags `--docker`, `--no-browser`
  - Verificación de dependencias automática
  - Cleanup graceful con Ctrl+C

- **Tests Unitarios**
  - 19 tests para WebSocket bridge
  - Tests de protocolo 1-bit
  - Tests de métricas de energía
  - Tests async de WebSocket

- **Especificación OpenAPI**
  - Nuevo `docs/api/protocol_1bit.yaml`
  - Documentación completa del protocolo 1-Bit
  - Esquemas JSON para todos los mensajes
  - Configuración LoRa incluida

- **Paper PDF**
  - Compilado `paper/main.pdf` (3 páginas, 147KB)
  - Añadido paquete booktabs para tablas
  - Tabla de métricas de energía incluida

### Nuevos Archivos

| Archivo | Descripción |
|---------|-------------|
| `docker-compose.yml` | Full-stack deployment |
| `start_demo.sh` | Script lanzador |
| `docker/mosquitto/config/mosquitto.conf` | Config MQTT |
| `docs/api/protocol_1bit.yaml` | OpenAPI spec |
| `phase2-core/Dockerfile` | C core builder |
| `phase6-collective/Dockerfile.bridge` | WebSocket container |
| `phase6-collective/tests/test_ws_bridge.py` | 19 unit tests |
| `web/Dockerfile` | Dashboard container |
| `paper/main.pdf` | Paper compilado |

### Docker Services

```
┌─────────────────────────────────────────────────────────┐
│                    docker compose up                     │
├─────────────────────────────────────────────────────────┤
│  mqtt (1883)    │ ws-bridge (8765) │ web (5000)         │
│  Mosquitto      │ Python WS        │ Flask Dashboard    │
├─────────────────┼──────────────────┼────────────────────┤
│  tinylm (5001)  │ collective-mind  │ core-builder       │
│  Language Model │ Distributed Sim  │ C library build    │
└─────────────────┴──────────────────┴────────────────────┘
```

---

## [1.7.1] - 2025-12-09

### Tests de Campo y Métricas de Energía

- **WebSocket Bridge**
  - Nuevo `ws_bridge.py`: Puente entre MQTT y Dashboard
  - Soporte para visualización en tiempo real
  - Modo simulación para desarrollo sin broker
  - Corregidas deprecation warnings de Python 3.12+

- **Test de Alcance LoRa**
  - Nuevo `LoRa_RangeTest.ino`: Test de campo completo
  - Métricas RSSI, SNR y tasa de pérdida
  - Estimación de rango basada en señal
  - Modo TX/RX configurable por Serial
  - Estadísticas detalladas de transmisión

- **Métricas de Energía ESP32**
  - Nuevo `EnergyMetrics.ino`: Medición de consumo
  - Comparativa 1-Bit vs JSON (2.6x ahorro energético)
  - Estimación de vida de batería
  - Lectura de voltaje de batería LiPo
  - Soporte para deep sleep

- **Documentación Hardware**
  - Nuevo `phase4-hardware/README.md` completo
  - Tablas de conexiones para TTGO/Heltec
  - Procedimiento de test de campo
  - Guía de librerías requeridas

### Métricas Medidas

| Métrica | 1-Bit | JSON | Mejora |
|---------|-------|------|--------|
| Tamaño | 21 bytes | 175 bytes | 8.3x |
| Tiempo de aire | ~51 ms | ~132 ms | 2.6x |
| Energía por TX | ~4.3 mJ | ~11.2 mJ | 2.6x |
| TX con 1000mAh | ~1.02M | ~0.39M | 2.6x |

### Nuevos Archivos

- `phase6-collective/ws_bridge.py` - WebSocket-MQTT bridge
- `phase4-hardware/esp32/examples/LoRa_RangeTest.ino` - Test de alcance
- `phase4-hardware/esp32/examples/EnergyMetrics.ino` - Métricas de energía
- `phase4-hardware/README.md` - Documentación completa de hardware

---

## [1.7.0] - 2025-12-09

### Mente Colectiva - Transmisión Real (NUEVO)

- **Cliente MQTT Real**
  - Nuevo `mqtt_client.py`: Cliente completo con paho-mqtt
  - Compatible con Mosquitto, HiveMQ, y cualquier broker MQTT
  - Paquetes binarios nativos del Protocolo 1-Bit
  - Heartbeat automático y reconexión
  - Callbacks para sync y descubrimiento de peers
  - CLI interactivo para pruebas

- **ESP32 + LoRa**
  - Nuevo `LoRa_1Bit_Demo.ino`: Demo completo para ESP32 con LoRa
  - Compatible con TTGO LoRa32, Heltec WiFi LoRa 32
  - Transmisión inalámbrica del protocolo 1-bit
  - Sincronización P2P sin servidor central
  - Ideal para IoT rural y redes mesh
  - Soporte para 433/868/915 MHz según región

- **Dashboard de Monitoreo**
  - Nuevo `dashboard.html`: Interfaz web completa
  - Visualización de topología de red en canvas
  - Lista de nodos con estado en tiempo real
  - Métricas del Protocolo 1-Bit (compresión, precisión, latencia)
  - Log de sincronización en vivo
  - Animaciones de transmisión entre nodos
  - Diseño responsive y moderno

### Formato del Paquete Binario

```
Byte 0-2:   Magic "EON" (3 bytes)
Byte 3:     Type (1=SYNC, 2=REQ, 3=ACK, 4=PING, 5=STATUS)
Byte 4-7:   Seed (uint32, big-endian)
Byte 8-9:   Count (uint16, big-endian)
Byte 10-13: Scale (float32, big-endian)
Byte 14+:   Bits empaquetados (ceil(N/8) bytes)
```

### Nuevos Archivos

- `phase6-collective/mqtt_client.py` - Cliente MQTT real con paho-mqtt
- `phase6-collective/dashboard.html` - Dashboard de monitoreo web
- `phase4-hardware/esp32/examples/LoRa_1Bit_Demo.ino` - Demo ESP32+LoRa

### Dependencias Opcionales

- `paho-mqtt`: Para conexión a brokers MQTT reales
- Arduino Libraries: LoRa by Sandeep Mistry, ArduinoJson

### Métricas de Transmisión

| Métrica | Valor |
|---------|-------|
| Compresión | 11.8x |
| Ahorro | 91.5% |
| Latencia típica | 10-30ms |
| MTU LoRa | 255 bytes |
| Nodos por sync | Ilimitado |

## [1.6.0] - 2025-12-09

### Plan de Alimentación - Crecimiento Dinámico (NUEVO)

- **Alimentación Continua del Core C**
  - Nuevo `continuous_demo.c`: series climáticas con picos y cambios bruscos
  - Loop de entrenamiento con guardado periódico de pesos (Wout)
  - Simulación de "vida" de sensor con aprendizaje continuo
  - Mejor MSE logrado: 0.267 en series erráticas

- **Optimizaciones del Motor C** (sin aumentar memoria)
  - Xorshift32 RNG: Mejor calidad de números aleatorios
  - tanh mejorado: Error reducido de 5% a 1% con polinomio grado 5
  - Ridge Regularization: λ = 0.001 para estabilidad numérica
  - Loop Unrolling: +30% velocidad en update

- **TinyLM - Vocabulario Técnico Expandido**
  - +40 términos de robótica: LIDAR, cinemática, PID, SLAM, gripper, ROS
  - +40 términos de programación: recursión, ORM, Docker, mutex, API REST
  - Nuevos datasets: 'robotica' y 'programacion'
  - Accuracy: 99.9-100% en todos los datasets

- **Memoria Factual con Timestamps**
  - Sistema para resolver ambigüedades temporales
  - Ejemplo: "El motor falló" → "El motor se recuperó" → "¿Estado del motor?" = última info
  - Historial de 10 actualizaciones por topic
  - Timestamps con "hace X segundos/minutos"

- **RAG Ligero**
  - Búsqueda automática en `/docs/` para responder preguntas
  - Keywords: protocolo, 1-bit, arquitectura, whitepaper, mqtt
  - Cache de 5 minutos para eficiencia
  - Extracción de contexto relevante (hasta 500 chars)

- **Protocolo 1-Bit - Implementación Completa**
  - `export_weights_1bit()`: Cuantización con 9-17x compresión
  - `import_weights_1bit()`: Reconstrucción y fusión de conocimiento
  - Demo completo de transmisión entre nodos
  - Documentación completa en `docs/PROTOCOL.md`

### Nuevos Archivos

- `phase2-core/libAeon/continuous_demo.c` - Demo de alimentación continua
- `docs/PROTOCOL.md` - Documentación del Protocolo 1-Bit

### Métodos Internos Añadidos

- `_store_factual_update()`: Almacena hechos con timestamp
- `_query_factual_state()`: Consulta estado más reciente
- `_load_docs_for_rag()`: Carga documentos para RAG
- `_search_docs()`: Búsqueda semántica en docs/
- `_handle_factual_message()`: Manejo de mensajes factuales
- `export_weights_1bit()`: Exportación cuantizada de pesos
- `import_weights_1bit()`: Importación y fusión de pesos

## [1.5.0] - 2025-12-08

### Chat Conversacional Avanzado (NUEVO)

- **Predicción de Secuencias Numéricas**: Detección automática de patrones (aritmético, geométrico, Fibonacci, potencias, cuadrático)
  - Ejemplo: "4, 8, 16, 32" → "El siguiente valor es: **64**"
  - Soporte para múltiples valores: "siguientes 3 números: 4, 8, 16, 32" → "**64, 128, 256**"
  
- **Memoria Personal**: Almacena y recuerda hechos sobre el usuario
  - "Mi color favorito es ultramarino" → "Guardaré que color favorito: ultramarino 🧠"
  - "¿Cuál es mi color favorito?" → "Tu color favorito es ultramarino"
  
- **Base de Conocimiento Técnico**: Definiciones de conceptos clave
  - Entropía, ESN, Spirit Hash, Reservorio, Aprendizaje Hebbiano, Mackey-Glass, Cuantización
  
- **Consulta de Sensores**: Simulación del sistema colectivo
  - "estado del SENSOR-3" → Datos simulados (temperatura, humedad, batería, estado)
  - Manejo de reportes de falla con generación de tickets
  
- **Afirmaciones Generales**: Confirmación de hechos del mundo
  - "El cielo es azul" → "Correcto. Mi base de conocimiento lo confirma ✓"
  
- **Autocompletado de Texto**: Completación contextual de frases
  - "La velocidad del viento..." → completación relevante

### Mejoras en Detección de Intenciones

- **20+ Categorías de Intención**: Expandido desde 17 categorías
- **Detección Automática de Secuencias**: 3+ números separados por comas se detectan automáticamente
- **Mejor Extracción de Números**: Ignora números en texto contextual ("siguientes 3 números")
- **Patrones de Múltiples Valores**: Soporte para "siguientes N números"

### Correcciones de Chat

- **Matemáticas Mejoradas**: "¿Cuánto es 34*5?" → "El resultado es **170** 🧮"
- **Historias Temáticas**: "Cuéntame una historia de aventura" genera historias apropiadas
- **Recomendaciones Contextuales**: "¿Qué helado me recomiendas?" → recomendaciones específicas
- **Eliminación de Falsos Positivos**: "cuéntame" ya no activa saludo
- **Orden de Patrones Optimizado**: Saludos al final para evitar conflictos

### Nuevos Métodos Internos

- `_predict_sequence()`: Predicción de patrones numéricos con soporte multi-valor
- `_store_personal_fact()`: Almacenamiento de hechos personales
- `_recall_personal_fact()`: Recuperación de memoria personal
- `_get_knowledge()`: Acceso a base de conocimiento técnico
- `_query_sensor()`: Simulación de consultas a sensores
- `_complete_text()`: Autocompletado contextual
- `_contains_sequence()`: Detección automática de secuencias

## [1.4.0] - 2024-12-08

### Sistema de Aprendizaje Continuo (NUEVO)

- **OnlineLearner**: Actualización en tiempo real de W_out usando Recursive Ridge Regression
- **LongTermMemory**: Almacenamiento persistente de usuarios, hechos y estadísticas
- **FeedbackSystem**: Mejora basada en retroalimentación 👍/👎 de usuarios
- **ConsolidationEngine**: Optimización durante inactividad ("sueño"), refuerza patrones exitosos

### Mejoras en Generación de Imágenes

- **5 Estilos de Arte**: fractal, flow, particles, waves, neural
- **12 Paletas de Colores**: desde cosmic hasta fire
- **Semillas Únicas**: Cada imagen es genuinamente diferente basada en timestamp + hash

### Sistema de Chat Mejorado

- **17 Categorías de Intención**: identidad, saludo, imagen, código, filosofía, memoria, etc.
- **Detección Mejorada**: Sin falsos positivos en nombres propios
- **Respuestas Contextuales**: Mayor coherencia que TinyLMv2 para este caso de uso

### Nuevos Endpoints API

- `POST /api/feedback` - Enviar feedback 👍/👎 sobre respuestas
- `GET /api/learning-stats` - Estadísticas de aprendizaje
- `GET|DELETE /api/memory` - Gestión de memoria a largo plazo
- `POST /api/consolidate` - Forzar consolidación manual

### Panel de Aprendizaje (Frontend)

- Visualización de eventos de aprendizaje
- Lista de usuarios conocidos
- Lista de hechos aprendidos
- Estadísticas de feedback
- Botones de consolidación y limpieza de memoria
- Botones 👍/👎 en cada mensaje de IA

### Persistencia

- `long_term_memory.json` - Usuarios, hechos, stats de aprendizaje
- `feedback.json` - Historial de valoraciones por patrón

### Benchmark Integral v2.0

- Nuevo archivo `benchmark_full.py` en raíz
- 8 módulos de prueba (ESN, cuantización, plasticidad, TinyLM, aprendizaje, memoria, imágenes, sistema)
- Modos `--quick` y `--export`
- Resultados verificados: 8-bit retiene 99.6% precisión

## [1.3.0] - 2024-12-08

### Sistema de Memoria y Estadísticas

- **Historial Persistente**: Conversaciones guardadas en `chat_history.json`
- **Estadísticas de Uso**: Tracking de mensajes, imágenes, archivos procesados
- **Aprendizaje desde Archivos**: Soporte para .txt, .md, .py, .js, .json, .csv
- **Configuración de Personalidad**: Estilos (formal, casual, creative, precise, balanced)

### Nuevos Endpoints API

- `GET /api/stats` - Estadísticas de uso completas
- `GET|DELETE /api/history` - Gestión del historial de chat
- `GET|POST /api/personality` - Configuración de personalidad
- `POST /api/learn-text` - Aprender de texto nuevo
- `POST /api/upload` - Subir archivos para aprendizaje

### Mejoras de Frontend

- Panel de Estadísticas de Uso (mensajes, imágenes, archivos, uptime)
- Panel de Personalidad (selector de estilo y verbosidad)
- Botón "Limpiar Historial"
- Subida de archivos funcional con aprendizaje real
- Actualización automática de estadísticas cada 30s

### Correcciones

- Mejorada integración frontend-backend
- Persistencia de estadísticas entre sesiones

## [1.2.0] - 2024-12-08

### Integración TinyLMv2 en Chat

- **Modelo de Lenguaje**: TinyLMv2 integrado para respuestas generativas
- **Entrenamiento Automático**: Se entrena al iniciar con textos filosóficos
- **Respuestas Híbridas**: Intenciones conocidas usan respuestas predefinidas, mensajes genéricos usan el LM
- **Nuevo Endpoint**: `/api/lm-status` para ver estado del modelo de lenguaje
- **Configuración Dinámica**: La temperatura y max_tokens afectan la generación

### Estadísticas del Modelo

- 256 neuronas en el reservorio
- 102 palabras en vocabulario
- 99.9% accuracy en entrenamiento
- Embeddings de 32 dimensiones

## [1.1.0] - 2024-12-08

### Interfaz Web Principal (web/)

- **Servidor Flask**: API REST completa en `web/server.py`
- **Chat Conversacional**: Sistema de respuestas basado en detección de intenciones
- **Generación de Arte Neuronal**: Endpoint `/api/generate-image` usando ESN
- **Configuración de IA**: Parámetros típicos (temperatura, top-p, max_tokens, etc.)
- **Estado del Sistema**: Endpoint `/api/status` con información del Momento Cero
- **Interfaz Moderna**: Chat, Dream (visualización), Estado & Config

### Correcciones

- Corregido `DATA_DIR` no definido en server.py
- Eliminado endpoint `/api/birth` (reemplazado por `/api/genesis` solo lectura)
- Eón siempre existe desde el Momento Cero (inmutable)
- Botones de imagen y subir archivo ahora funcionales

### Limpieza de Código

- Eliminado `phase3-integration/demos/aeon.js` (duplicado)
- Eliminado directorio `venv` duplicado (se conserva `.venv`)
- Actualizada referencia en `phase3-integration/demos/index.html`

## [1.0.0] - 2024-12-08

### Fase 1: Fundamentos

- Echo State Network en Python con NumPy
- Cuantización 8-bit, 4-bit, 1-bit
- Plasticidad Hebbiana, STDP, Anti-Hebbiana
- Módulo Genesis (Momento Cero)

### Fase 2: Núcleo C

- **Benchmarks de Energía**: Eón (0.0045 μJ) vs TinyML (0.0015 μJ) en Cortex-M4.
- **Documentación Completa**: Arquitectura, benchmarks, y guías de uso actualizadas.

### Fase 2: Núcleo C

- libAeon: 1.3KB de memoria
- Aritmética de punto fijo Q8.8
- Entrenamiento Gauss-Jordan
- Persistencia binaria

### Fase 3: Integración Web

- aeon.js: Núcleo JavaScript puro
- Demo interactivo en navegador
- Visualización en tiempo real

### Fase 4: Hardware

- Librería Arduino (Aeon.h)
- Extensión ESP32 con WiFi
- Ejemplos de predicción

### Fase 9: Empaquetado

- **Empaquetado**: NPM, PyPI, Arduino Library.

### Fase 10: Generación de Paper Académico

- **Generación de Paper Académico**: (LaTeX) para arXiv.

### Fase 5: Aplicaciones IoT

- Predictor de temperatura
- Detector de anomalías
- Dashboard (pendiente)

### Fase 6: Mente Colectiva

- **Intercambio 1-Bit**: Protocolo MQTT ultraligero para ESP32 (`phase6-collective/src`).
- Compresión 17x (Float32 -> 1-Bit) para transmisión de pesos.
- AeonNode: Nodo individual
- CollectiveMind: Coordinador
- Sincronización de pesos W_out

### Fase 7: TinyLM

- v1: Tokenización por caracteres
- v2: Tokenización por palabras (99.9% accuracy)
- **Trie Dictionary**: Vocabulario comprimido basado en LCRS arrays (`phase7-language/src/trie_vocab.py`).
- Servidor web Flask

### Fase 8: Paper Académico

- Template LaTeX completo
- Comparativas formales
- Listo para arXiv

---

(c) 2024 SenseLab - Build with Sense
