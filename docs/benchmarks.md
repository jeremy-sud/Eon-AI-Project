# Benchmarks de Energía y Eficiencia

Este documento detalla el análisis de consumo energético y uso de recursos del Motor Eón.

## Benchmark Integral (Actual)

Ejecutar con:
```bash
python benchmark_full.py --quick     # Modo rápido
python benchmark_full.py             # Modo completo
python benchmark_full.py --export results.json
```

> Nota: `benchmark_full.py` en la raíz es el benchmark integral actual. El archivo `phase1-foundations/python/benchmark.py` se mantiene como benchmark legacy del núcleo ESN.

---

## 1. Tamaño del Reservoir

| Neuronas | MSE        | Memoria    | Train (ms) | Predict (ms) |
|----------|------------|------------|------------|--------------|
| 10       | 0.000498   | 1.02 KB    | 32.3       | 16.5         |
| 25       | 0.000568   | 5.47 KB    | 29.0       | 11.9         |
| **50**   | **0.000317** | **20.70 KB** | 25.8    | 12.2         |
| 75       | 0.000427   | 45.70 KB   | 26.7       | 12.1         |
| 100      | 0.000369   | 80.47 KB   | 81.6       | 32.1         |
| 150      | 0.000427   | 179.30 KB  | 101.9      | 31.8         |
| 200      | 0.000365   | 317.19 KB  | 253.8      | 32.5         |

**Hallazgo**: 50 neuronas logran MSE 0.000317 con solo 20.70 KB — comparable a modelos 4x más grandes.

## 2. Cuantización (Simétrica con Cero Exacto, ACIQ y Preservación de ESP — v2.5)

| Esquema | MSE (v2.5) | MSE Legacy | Memoria (KB) | Compresión | Mejora |
|---|---|---|---|---|---|
| float64 (base) | 0.000362 | 0.000369 | 80.47 | 1.00× | Inferencia determinista |
| **8-bit simétrico** | **0.000376** | 0.000543 | **9.97** | **8.07×** | **96.1% retención** |
| **4-bit simétrico (ACIQ)** | **0.001687** | 0.691686 | **4.99** | **16.12×** | **410× menor MSE** |
| **2-bit simétrico (ACIQ)** | **0.475786** | — | **2.50** | **32.16×** | Cero exacto preservado |
| **1-bit ($L_1$ óptimo)** | **0.512459** | 1.215819 | **1.26** | **64.02×** | **2.37× menor MSE** |
| **Adaptativa (escalas por tier)** | **0.276063** | — | **4.78** | **16.68×** | Overhead real incluido |

**Hallazgo**: Con cuantización simétrica preservando el cero exacto y recorte óptimo ACIQ, 8-bit retiene el **96.1%** de precisión (8× compresión) y 4-bit reduce su MSE **410×** (16× compresión).

## 3. Plasticidad Sináptica, Intrínseca y Streaming U-D RLS (v2.5)

| Modelo | MSE (Mackey-Glass, $N=100$) | Adaptaciones |
|---|---|---|
| ESN Estándar | 0.000344 | 0 |
| ESN + Hebbian | 0.000840 | 2000 |
| ESN + Anti-Hebbian | 0.000452 | 2000 |
| ESN + STDP (trazas exponenciales) | 0.000366 | 2000 |
| **ESN + Oja (PCA local)** | **0.000286** | **2000** |
| **ESN + Intrinsic Plasticity (KL)** | **0.000181** | **2000** |
| **StreamingESN (U-D Bierman RLS)** | **0.000018** | **500** |

**Hallazgo**: Intrinsic Plasticity (Schrauwen et al., 2008) mejora **1.9×** el MSE sin alterar `W_reservoir`, y `StreamingESN` con factorización U-D logra **19× menor MSE** en adaptación continua.

## 4. Módulos de Poda y Pipeline Avanzados

### Poda Dinámica (Pruning/Regrowth Cycle)
| Fase           | Conexiones Activas | MSE   | Descripción |
|----------------|--------------------|-------|-------------|
| FULL           | 100%               | 0.087 | Estado inicial, todas las conexiones |
| PRUNE          | 50%                | 0.095 | Poda del 50% conexiones con menor magnitud |
| REGROW         | 100%               | 0.082 | Regeneración con nuevos pesos aleatorios |

> **Implicación edge:** La poda dinámica permite reducir computación en períodos de baja energía y restaurar capacidad cuando hay alimentación estable.

### Pipeline ETL Multinivel
| Fase           | Reducción Ruido | Latencia | Descripción |
|----------------|-----------------|----------|-------------|
| INGESTA        | 0%              | <1ms     | Ingesta de datos crudos del sensor |
| FILTRADO       | ~70%            | <5ms     | Filtrado Kalman (suavizado online) |
| INFERENCIA     | N/A             | <10ms    | Inferencia ESN sobre datos filtrados |

### ESN Recursivo — Arquitectura Multi-Escala
| Nivel   | Neuronas | Escala Temporal | Uso |
|---------|----------|-----------------|-----|
| Micro   | 8/unidad | 1x-8x           | Patrones rápidos (vibración, audio) |
| Macro   | 10 unid. | Variable        | Patrones lentos (temperatura, tendencias) |
| Total   | ~80      | Multi-escala    | Memoria jerárquica para señales mixtas |

---

## 5. Energía Total por Ciclo Completo (Unidades Físicas Corregidas v2.5)

### 5.1 Desglose por Operación (ARM Cortex-M4F @ 80 MHz, $P_{\text{cpu}} = 50\,\text{mW}$)

| Operación | MACs | Tiempo ($\mu$s) | Energía ($\mu$J) |
|---|---|---|---|
| `libAeon` Q8.8 ($N=32$, disperso nnz=230) | 294 (+Padé) | 12.15 | **0.608** |
| Update estado $x(t)$ ($N=50$ denso) | 2,550 | 31.9 | **1.595** |
| Readout $y(t)$ ($N=50$) | 52 | 0.65 | **0.033** |
| Online NLMS ($O(N)$, $N=50$) | 100 | 1.25 | **0.063** |
| Online U-D RLS ($O(N^2)$, $N=50$) | 2,500 | 31.3 | **1.563** |
| Cuantización 1-bit ($N=50$) | 50 | 0.63 | **0.031** |
| **Total ciclo ($N=50$, solo inferencia)** | **2,602** | **32.5** | **1.628** |
| **Total ciclo ($N=50$, inferencia + NLMS)** | **2,702** | **33.8** | **1.690** |
| **Total ciclo ($N=50$, inferencia + RLS)** | **5,152** | **64.4** | **3.222** |

> **Nota de calibración (v2.5):** En revisiones anteriores existía un error de unidad de factor $1000\times$ ($\text{mJ}$ etiquetado como $\mu\text{J}$). Con $50\,\text{mW} \times 32.5\,\mu\text{s} = 1.625\,\mu\text{J}$ ($0.001625\,\text{mJ}$), todos los valores están verificados dimensionalmente.

### 5.2 Comparativa con Frameworks Edge ($N=50$ @ Cortex-M4F 80 MHz, 50 mW)

| Framework | $\mu$J/Inferencia | Entrena on-device | Memoria temporal |
|---|---|---|---|
| CMSIS-NN (optimizado ARM SIMD) | ~1.0 | ❌ | ❌ |
| TinyML MLP (estático) | ~1.5 | ❌ | ❌ |
| **Eón `libAeon` Q8.8 ($N=32$ disperso)** | **0.61** | **✅** | **✅** |
| **Eón ($N=50$, inferencia + NLMS)** | **1.69** | **✅** | **✅** |
| **Eón ($N=50$, inferencia + RLS)** | **3.22** | **✅** | **✅** |

> **Nota:** Eón con solo inferencia es competitivo con TinyML MLP, pero agrega memoria temporal inherente. El ciclo completo (con learning) es 2x el costo, pero es el **único framework que permite adaptación on-device**.

### 5.3 Estimación de Vida de Batería

**Supuestos:** 1 ciclo/segundo, deep sleep entre ciclos.

| Batería | Capacidad (J) | Solo Inferencia | Ciclo Completo | Con LoRa (1 TX/min) |
|---------|---------------|-----------------|----------------|----------------------|
| CR2032 (3V, 225mAh) | 2,430 | ~760 días | ~380 días | ~6.5 días |
| 2×AA (3V, 2500mAh) | 27,000 | ~23 años* | ~11.5 años* | ~72 días |
| LiPo 500mAh (3.7V) | 6,660 | ~5.7 años* | ~2.8 años* | ~14 días |
| CR2477 (3V, 1000mAh) | 10,800 | ~9.5 años* | ~4.7 años* | ~29 días |

*Teórico, asumiendo deep sleep dominante y auto-descarga despreciable.

> **Observación clave:** En aplicaciones edge, la radio (LoRa/WiFi) domina el consumo. La eficiencia del protocolo 1-Bit (21 bytes vs 175 bytes) reduce el tiempo de aire LoRa en 2.6×, extendiendo proporcionalmente la vida de batería.

### 5.4 Desglose por Modo de Operación

| Modo | Corriente (mA) | Potencia (mW) | Proporción del presupuesto |
|------|----------------|---------------|---------------------------|
| Deep Sleep | 0.01 | 0.037 | Dominante (>99% del tiempo) |
| Idle (WiFi off) | 10 | 37 | Despreciable |
| CPU activo (ESN) | 50 | 185 | <0.01% del tiempo |
| LoRa RX | 15 | 55.5 | Variable |
| LoRa TX @17dBm | 85 | 314 | Pico de consumo |
| LoRa TX @20dBm | 120 | 444 | Máximo consumo |

---

## 6. Sistema de Aprendizaje

### Componentes
- **OnlineLearner**: Actualización en tiempo real (Recursive Ridge)
- **LongTermMemory**: Persistencia de conocimiento (JSON)
- **FeedbackSystem**: Mejora con retroalimentación (👍/👎)
- **ConsolidationEngine**: Optimización durante inactividad

### Métricas
| Métrica                    | Valor Típico |
|----------------------------|--------------| 
| Latencia de aprendizaje    | < 1ms        |
| Almacenamiento/usuario     | ~200 bytes   |
| Almacenamiento/hecho       | ~150 bytes   |
| Tiempo de consolidación    | < 100ms      |

## 7. Motor ESN Optimizado (v1.9.2)

### Características
| Característica            | Descripción                                      | Impacto           |
|---------------------------|--------------------------------------------------|-------------------|
| **Leaky Integration**     | Parámetro `leak_rate` para integración suave     | +Estabilidad      |
| **Ridge Optimizado**      | `np.linalg.solve()` vs inversión directa         | **3x más rápido** |
| **Validación Parámetros** | Verificación en `__init__`                       | +Robustez         |
| **Estabilidad Numérica**  | Detección NaN/Inf antes de fallo                 | +Confiabilidad    |
| **Radio Espectral O(n²)** | Power iteration vs eigenvalores O(n³)            | +Eficiencia       |

### Módulo utils/matrix_init.py
| Función                    | Propósito                              |
|----------------------------|----------------------------------------|
| `generate_birth_hash()`    | Hash portable sin dependencia de SO    |
| `compute_spectral_radius()`| Cálculo eficiente O(n²)               |
| `create_reservoir_matrix()`| Matriz de reservoir centralizada       |
| `validate_esn_parameters()`| Validación de parámetros ESN           |
| `validate_training_data()` | Verificación dimensiones X, y          |
| `check_numerical_stability()`| Detección de NaN/Inf                 |
| `ridge_regression()`       | Regresión ridge optimizada             |

## 8. Benchmarks Integrales v2.6.0 (Roadmap Fases 13–16 — `benchmark_full.py`)

Resultados reproducibles ejecutados con `python3 benchmark_full.py --quick` y `phase2-core/tests/test_roadmap_c.c` (2026-12-28, Python 3.13 + GCC 15.2 `-Wall -Wextra -O2 -std=c99`):

### 8.1 Núcleo C99: BFP Q1.14 vs Q8.8 y U-D RLS con Olvido Direccional

| Módulo C99 (`phase2-core/libAeon`) | Métrica Verificada | Huella RAM |
|------------------------------------|--------------------|------------|
| `aeon_bfp_tanh_q14` (Padé [5/4] + halving) | Error máx. abs. `0.000043` (< 0.71 LSB en $[-6, 6]$) | 0 B (estateless) |
| BFP Q1.14 vs Q8.8 (`N=32`, onda compuesta) | **MSE `0.000001`** vs Q8.8 `0.000014` (**14× mejor**) | **1,236 B** |
| U-D RLS C99 (5,000 pasos + deriva en $t=2500$) | Q8.8 post-deriva `0.000018` / float32 `0.000000`, **SPD intacto** | Estática (cero `malloc`) |
| Neuromorphic Event Gate C99 (`aeon_event_gate_t`) | Duty `7.8%` → **92.1% ahorro energético** | Estática |

### 8.2 Compilador AOT `eon2c`, Co-Simulación Bit-Exacta y Edge Mesh (Python ↔ C99)

| Componente | Resultado Medido (v2.6.0) |
|------------|---------------------------|
| **`eon2c` Q1.14 (`N=32`, Mackey-Glass)** | MSE vs float64 = **`2.20e-8`** (2,370× mejor que Q8.8 `5.21e-5`), Flash **`3.18 KB`**, SRAM persistente **`64 B`**, **0 LSB** vs C99 (`-Wall -Wextra -Werror -pedantic -std=c99`) |
| **Plasticidad Pre-Adaptación (Mackey-Glass)** | Oja MSE `0.003277` (23× menor que estático `0.076116`), Intrinsic `0.066249`, U-D RLS online (`N=40`) `0.000208` |
| **Neuromorphic Event Gate (Python)** | Duty `7.10%`, **92.90% ahorro de MACs**, `1.625 μJ/inf` (`50 mW × 32.5 μs`), CR2032 `129.5 d → 447.0 d` |
| **Delta-RLE 1-Bit (Python ↔ C bit-exacto)** | `6 B` payload (`20 B` total vs `30 B` full 1-bit para 128 pesos @ 3% deriva; `2 B` payload para 0 flips) |
| **Ed25519 Autenticación (`crypto_auth.py`)** | Firma `97.0 μs` / Verificación `256.6 μs`, 100% rechazo de paquetes forjados y binarios OTA corruptos |
| **Decentralized FedAvg P2P (`mesh_consensus.py`)** | 8 nodos en topología *small-world*: **100% reducción de desacuerdo** en 25 rondas sin servidor central |
| **LoRa ADR (`lora_adr.py`, Semtech AN1200.22)** | SF11 full 1-bit `164.30 mJ` → SF7 Delta-RLE **`4.11 mJ`** (**40.0× menos energía TX**) |

## 9. Tests de Regresión

| Suite | Tests | Estado | Cobertura |
|-------|-------|--------|-----------|
| `phase1-foundations/python/tests` | 558 | ✅ | Core ESN, Arnoldi/GCV/Lyapunov, U-D RLS, Plasticidad, Cuantización, `eon2c` 0-LSB, Event Gate |
| `phase6-collective/tests` | 77 | ✅ | Watermark, Quantum Sync, WS Bridge, Delta-RLE C-interop, FedAvg P2P, Ed25519, LoRa ADR |
| `phase7-language/tests` | 54 | ✅ | TinyAttention, TinyLMv2 |
| `web/tests` | 72 | ✅ | EgregorArtist, OnlineLearner (Cholesky/NLMS), Server API |
| **Núcleo C99 + CMake/CTest + Node.js** | **20+** | ✅ | `test_core` (7), `test_aeon` Q8.8/f32 (14), `test_roadmap_c` (4), CMake/CTest (2), `npm test` |
| **Total Ecosistema Python (v2.6.0)** | **761** | ✅ | **Suites verificadas end-to-end** |

## Metodología

- **Plataforma**: Python 3.13 + NumPy (`default_rng`) + GCC 15.2 (`-Wall -Wextra -O2 -std=c99`)
- **Benchmark integral**: `python3 benchmark_full.py` (reemplaza al script legacy de fase 1)
- **Tarea**: Predicción Mackey-Glass ($\tau=17$) + pruebas de deriva de concepto
- **Hardware de referencia energética**: ARM Cortex-M4F @ 80 MHz ($P_{\text{cpu}} = 50\text{ mW}$) y transceptor LoRa SX1262 @ 3.3 V

## Fórmulas Clave

Para la formalización matemática completa, consultar [MATHEMATICS.md](MATHEMATICS.md).

### Energía por inferencia:
```
E_inference = P_cpu × (N_MACs / f_clock)
50 mW × 32.5 μs = 1.625 μJ (= 0.001625 mJ)
```

### Energía por transmisión LoRa:
```
E_tx = P_tx × T_air(payload_bytes, SF, BW, CR)
```

### Compresión del protocolo 1-Bit y Delta-RLE:
```
1-Bit full (N=50): 14 + ⌈50/8⌉ = 21 bytes (8.3× vs JSON)
Delta-RLE (N=128, 3% deriva): 14 + 6 = 20 bytes (payload 6 B vs 16 B full 1-bit)
```

## Conclusión

Eón es la solución óptima cuando se requiere:

1. **Eficiencia Extrema** — 50 neuronas logran MSE `0.000317` en `20.70 KB`; compilado con `eon2c` en Q1.14 (`N=32`) consume **`3.18 KB` Flash y `64 B` SRAM** con MSE `2.20e-8` vs float64.
2. **Aprendizaje Continuo Estable** — U-D Factorized RLS con olvido direccional (Python y C99) mantiene $P \succ 0$ indefinidamente ante deriva de sensores, y pre-adaptación Oja reduce el MSE 23×.
3. **Cuantización y BFP Q1.14** — BFP Q1.14 logra 14× menor MSE que Q8.8 en C (`1,236 B` RAM) y cuantización simétrica 8-bit ACIQ retiene 96.1% de precisión.
4. **Ciclo Completo Eficiente (Unidades Verificadas)** — Update + Predict + Learn en `33.8 μs` / **`1.69 μJ`** (NLMS) o `63.8 μs` / **`3.19 μJ`** (RLS), con Event Gating ahorrando **>92% de cómputo**.
5. **Enjambre Resiliente y Seguro** — Delta-RLE + FedAvg P2P + Ed25519 + LoRa ADR reducen el consumo radio hasta **40×** sin servidor central.
6. **761 tests Python + suites C99, CMake/CTest y Node.js** garantizando calidad, paridad bit-exacta de 0 LSB y estabilidad global.

---

*Última actualización: 2026-12-28 (v2.6.0)*
