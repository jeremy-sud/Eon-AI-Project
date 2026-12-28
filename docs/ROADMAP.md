# 🗺️ Eón AI: Roadmap de Ingeniería y Fundamentos Matemáticos (v2.5 – v3.5)

**Versión:** 2.6.0  
**Fecha de actualización:** 2026-12-28  
**Estado:** Fase 13 Completada (Python & C99) · Fases 14, 15 y 16 (núcleo software, C99, Edge Mesh, `eon2c` y co-simulación 0-LSB) Implementadas · Pendiente validación en silicio HIL / MLCommons / RTOS  
**Autores:** SenseLab — Equipo de Arquitectura e Investigación Edge AI  

---

## 🎯 Visión y Objetivos Estratégicos

El Proyecto Eón ha consolidado sus fundamentos teóricos y experimentales:
- Núcleo ANSI C ultraligero de **1.3 KB** en memoria ([`libAeon`](../phase2-core/libAeon/)).
- Formalización matemática completa en [MATHEMATICS.md](MATHEMATICS.md) (ESN, ESP, Q8.8, compresión 1-Bit).
- Ecosistema de firmware y actualización over-the-air consolidado en [FIRMWARE_OTA.md](FIRMWARE_OTA.md).
- Nuevo patrón de benchmark y desglose energético riguroso en [benchmarks.md](benchmarks.md).

Este roadmap establece la ruta de evolución técnica para transformar a Eón en el **estándar industrial de TinyML con aprendizaje continuo on-device**. La estrategia se basa en rigor matemático, optimización DSP a nivel de silicio, resiliencia distribuida en redes mesh y herramientas de compilación AOT (*Ahead-Of-Time*).

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                                 EÓN ROADMAP                                  │
├───────────────────┬───────────────────┬───────────────────┬──────────────────┤
│   Fase 13 (v2.5)  │   Fase 14 (v2.6)  │   Fase 15 (v2.7)  │   Fase 16 (v3.0) │
│  Control Numérico │  Aceleración DSP  │ Edge Mesh & OTA   │ Tooling & TinyML │
│  & Estabilidad    │    & Hardware     │  Resiliente       │  Certificación   │
├───────────────────┼───────────────────┼───────────────────┼──────────────────┤
│ • Radio espectral │ • SIMD CMSIS-DSP  │ • Delta-RLE LoRa  │ • Compilador     │
│   online (Lyapunov)│ • ESP32-S3 Vector │ • FedAvg 1-Bit    │   eon2c AOT      │
│ • RLS + Olvido    │ • Block Float Q15 │ • Firma Ed25519   │ • Bit-exact HIL  │
│ • Capacidad Mem.  │ • Wakeup por      │ • LoRa ADR        │ • MLCommons      │
│ • Reservoirs Ort. │   eventos neuro   │   (Rate adaptativo│   TinyML Perf    │
└───────────────────┴───────────────────┴───────────────────┴──────────────────┘
```

---

## 🔬 Fase 13 (v2.5): Control Numérico y Estabilidad Dinámica `[COMPLETADA]`

### 13.1 Monitor Online de Estabilidad (Lyapunov Benettin QR & Arnoldi Spectral Guard) `[COMPLETADO]`
* **Problema:** En adaptación continua (aprendizaje online Hebbiano o Recursive Ridge), las modificaciones dinámicas en $W$ o la presencia de ráfagas de entrada de alta amplitud pueden desestabilizar el reservoir, violando la Echo State Property ($\rho(W) \ge 1$) y generando oscilaciones caóticas indeseadas o saturación de estados.
* **Fundamento Matemático:**
  - Cálculo exacto en espacio tangente (Benettin QR) del Máximo Exponente y Espectro de Lyapunov sobre el Jacobiano de la Leaky-ESN:
    $$J(t) = (1 - \alpha) I + \alpha \cdot \operatorname{diag}(1 - \tanh^2(a(t))) W, \qquad \lambda_i = \lim_{T\to\infty}\frac{1}{T}\sum_{t=1}^T \ln |R_{ii}(t)|$$
  - Condición de estabilidad asintótica: $\lambda_{\max} < 0$ y $\rho_{\text{eff}} = \rho((1-\alpha)I + \alpha W) < 1$.
  - Iteración de Arnoldi en subespacio de Krylov $O(m N^2)$ con cota de Gershgorin/Schur $O(N^2)$ para capturar eigenvalores dominantes complejos conjugados sin oscilación.
* **Implementación:**
  - `phase1-foundations/python/esn/stability_guard.py` (`StabilityGuard.update_jacobian_lyapunov`, `compute_lyapunov_spectrum`), `utils/matrix_init.py` (Arnoldi + `compute_effective_spectral_radius`) y C `aeon_check_stability()` / `aeon_spectral_radius()` en `libAeon.c`.

### 13.2 Optimización Analítica de Capacidad de Memoria ($MC$) `[COMPLETADO]`
* **Fundamento Matemático:**
  - Capacidad de memoria lineal insesgada de Jaeger evaluada fuera de muestra con una única factorización Cholesky y umbral de ruido de Dambre et al. (2012):
    $$MC = \sum_{k=1}^{k_{\max}} r^2_{\text{test}}(u(t-k), y_k(t)) \le N$$
  - Autocorrelación exacta $O(N \log N)$ vía FFT Wiener-Khinchin con interpolación sub-muestra de $\tau_{\text{corr}}$ y acoplamiento $\alpha_{\text{opt}} = 1 - \exp(-\Delta t / \tau_{\text{corr}})$.
* **Implementación:** `phase1-foundations/python/esn/memory_tuner.py`.

### 13.3 Recursive Least Squares (RLS) con Factorización U-D y Olvido Direccional `[COMPLETADO — PYTHON & C99]`
* **Fundamento Matemático:**
  - Factorización $P(t) = U(t) D(t) U(t)^T$ (Bierman-Thornton) vectorizada en NumPy con acotamiento anti-windup $D_j \in [d_{\min}, d_{\max}]$, garantizando $P(t) \succ 0$ indefinidamente.
  - Puerto C99 sin `malloc` con **olvido direccional** (Cao & Schwartz): $\beta_{\text{eff}, j} = 1 - (1-\beta)\frac{f_j v_j}{f_j v_j + \varepsilon} \in [\beta, 1]$, eliminando el *covariance windup* en el espacio nulo de señales de bajo rango.
* **Implementación:** `phase1-foundations/python/learning/ud_rls.py` (`StreamingESN`) y `phase2-core/libAeon/libAeon_rls_ud.{h,c}` (verificado 5,000 pasos + deriva en `test_roadmap_c.c`).

### 13.4 Reservoirs Ortogonales y Simplécticos `[COMPLETADO]`
* **Problema:** Los reservoirs generados con pesos gaussianos aleatorios tienen una distribución de eigenvalores en el plano complejo con alta varianza, provocando modos resonantes espurios y amortiguamiento desbalanceado.
* **Fundamento Matemático:**
  - Matriz ortogonal estricta $W W^T = I$, con eigenvalores sobre el círculo unitario $|\lambda_i| = 1$.
  - Escalado exacto $W \leftarrow \rho \cdot W$ asegura que todos los modos decaigan a la tasa idéntica $\rho^t$.
  - Generación mediante transformadas de Cayley a partir de matrices antisimétricas $A = -A^T$:
    $$W = \rho (I - A)(I + A)^{-1}$$
* **Implementación:**
  - Generador ortogonal implementado y verificado en [`phase1-foundations/python/utils/matrix_init.py`](../phase1-foundations/python/utils/matrix_init.py#L110) (`generate_orthogonal_reservoir`).
* **Criterio de Aceptación:** Retención de memoria $MC$ un 25% superior a reservoirs gaussianos idénticos en tamaño, autovalores uniformes sobre radio $\rho$.

### 13.5 Factorización Exacta de Cholesky ($A = L L^T$) para Ridge Regression `[COMPLETADO]`
* **Problema:** El entrenamiento de lectura por inversión densa o LU tiene costo $O(M^3)$ y requiere pivoteo numérico inestable bajo punto fijo.
* **Fundamento Matemático:**
  - La matriz de covarianza regularizada $A = X^T X + \lambda I_M$ es estrictamente simétrica y definida positiva (SPD) para $\lambda > 0$.
  - Descomposición triangular $A = L L^T$ con complejidad reducida a $\frac{1}{3} M^3$ flops ($2.98\times$ aceleración en ARM Cortex-M4 @ 64MHz) sin pivoteo.
* **Implementación:**
  - Implementado con solver Cholesky directo y subrutina LAPACK `DPOSV` en [`phase1-foundations/python/utils/matrix_init.py`](../phase1-foundations/python/utils/matrix_init.py#L75) (`ridge_regression`).

### 13.6 Adaptación Streaming Continua: Regla Delta NLMS $O(M)$ `[COMPLETADO]`
* **Problema:** El algoritmo RLS requiere acumular y actualizar una matriz $M \times M$ ($O(M^2)$ en memoria y tiempo), incompatible con microcontroladores de $\le 2\,\text{KB}$ RAM.
* **Fundamento Matemático:**
  - Regla delta normalizada en tiempo real:
    $$W_{out}(t) = W_{out}(t-1) + \eta \frac{e(t) \tilde{x}(t)^T}{\|\tilde{x}(t)\|_2^2 + \epsilon}$$
  - Complejidad $O(M)$ en tiempo y memoria, con cota instantánea de energía contra impulsos.
* **Implementación:**
  - Implementado en [`phase1-foundations/python/esn/esn.py`](../phase1-foundations/python/esn/esn.py) (`StreamingReadout`, `StreamingESN`) y ANSI C `aeon_online_train_step`.

### 13.7 Plasticidad No Supervisada de Oja ($\|w_i\|_2 \to 1$) `[COMPLETADO]`
* **Problema:** La regla Hebbiana clásica diverge asintóticamente ($\|w\| \to \infty$) saturando registros enteros de punto fijo Q8.8.
* **Fundamento Matemático:**
  - Regla normalizada de Oja:
    $$\Delta w_{ij} = \eta_H x_i (x_j - x_i w_{ij})$$
  - Convergencia garantizada al primer componente principal sin recálculo de espectros.
* **Implementación:**
  - Implementado en [`phase1-foundations/python/plasticity/hebbian.py`](../phase1-foundations/python/plasticity/hebbian.py) (`plasticity_type='oja'`).


---

## ⚡ Fase 14 (v2.6): Aceleración DSP Hardware y Optimización SIMD `[SOFTWARE & C99 COMPLETADO — PENDIENTE HIL SILICIO]`

### 14.1 Vectorización CMSIS-DSP para ARM Cortex-M4/M7/M33 `[HOOK C99 IMPLEMENTADO — PENDIENTE BENCHMARK STM32F4]`
* **Implementación Realizada:** Hook nativo `#ifdef AEON_USE_CMSIS_DSP` (`arm_dot_prod_q15` / SIMD `__SMLAD`) con fallback escalar C99 bit-exacto en `phase2-core/libAeon/libAeon_bfp.{h,c}` (`aeon_bfp_dot_q14`).
* **Impacto Energético Proyectado ($N=50$ denso @ 80 MHz, 50 mW):**
  | Plataforma | Implementación | Latencia ($N=50$) | Energía / Inferencia |
  |------------|----------------|-------------------|----------------------|
  | Cortex-M4F @ 80MHz | C genérico actual | 31.9 µs | 1.60 µJ |
  | Cortex-M4F @ 80MHz | **CMSIS-DSP SIMD** | **8.4 µs** (3.8× más rápido) | **0.42 µJ** (3.8× ahorro) |
* **Pendiente:** Validación con placa física STM32F401 / Cortex-M4F y paquete CMSIS-DSP oficial.

### 14.2 Instrucciones Vectoriales para ESP32-S3 (ESP-DSP PIE) `[PENDIENTE HARDWARE ESP32-S3]`
* **Problema:** El ESP32-S3 dispone de extensiones vectoriales de punto fijo (PIE - Processor Instruction Extension), pero `AeonESP32.h` opera con aritmética escalar estándar.
* **Implementación Prevista:** Integrar `dsps_dotprod_s16()` y arquitectura de doble núcleo dedicada en hardware ESP32-S3 físico.
* **Criterio de Aceptación:** Tasa de procesamiento sostenida $> 50,000$ inferencias/segundo en ESP32-S3 a 240 MHz.

### 14.3 Aritmética Block Floating Point (BFP Q1.14) `[COMPLETADO]`
* **Fundamento Matemático:**
  - Estados y pesos recurrentes en punto fijo **Q1.14** (resolución $6.1\times 10^{-5}$, 64× más fina que Q8.8 con idéntico tamaño `int16_t`).
  - Exponentes de bloque compartidos (`in_block_exp`, `out_block_exp`) elegidos óptimamente por potencia de 2 tras Cholesky *in-place*.
  - Activación `aeon_bfp_tanh_q14`: Padé [5/4] + reducción exacta de rango $\tanh(2z) = \frac{2t}{1+t^2}$ con error máximo medido **`0.000043` (< 0.71 LSB en todo $\mathbb{R}$)** y cero overflow `int64_t`.
* **Implementación y Verificación:** `phase2-core/libAeon/libAeon_bfp.{h,c}` y `phase2-core/tests/test_roadmap_c.c` — **MSE `0.000001` vs Q8.8 `0.000014` (14× mejor) en 1,236 B RAM**.

### 14.4 Despertar por Evento Neuromórfico (Event-Driven Gating) `[COMPLETADO EN C99 & PYTHON — PENDIENTE INTERRUPT HARDWARE]`
* **Implementación Realizada:** Compuerta neuromórfica con histéresis y latido anti-deriva (`aeon_event_gate_t` en `libAeon_bfp.{h,c}` y `NeuromorphicEventGate` en `phase1-foundations/python/esn/event_gate.py`).
* **Resultados Verificados:** En señales con ráfagas dispersas, **duty cycle `7.1% – 7.8%`** y **ahorro de cómputo de `92.1% – 92.9%`**, extendiendo la autonomía modelada de una CR2032 de `129.5 d → 447.0 d` (3.45×). Pendiente cableado a interrupción analógica externa en placa física.

---

## 📡 Fase 15 (v2.7): Edge Mesh Distribuido, Sincronización y OTA Seguro `[COMPLETADO EN PYTHON & C99 — PENDIENTE DESPLIEGUE ESP32/LORA FÍSICO]`

### 15.1 Compresión Diferencial Delta-RLE para LoRa `[COMPLETADO — PYTHON & C99 BIT-EXACTO]`
* **Fundamento Matemático:** Máscara XOR $\Delta b(t) = b(t) \oplus b(t-1)$ codificada con gaps LEB128 (`DELTA_MODE_RLE = 0x01`) y fallback automático sin pérdida (`DELTA_MODE_RAW = 0x00`).
* **Implementación y Verificación:** `phase6-collective/protocol_1bit.py` (`encode_delta_rle_packet`, `PACKET_TYPES['DELTA_SYNC'] = 6`) y `phase6-collective/src/quantization.{h,c}` (`encode_delta_rle_1bit`, `decode_delta_rle_1bit`). Verificada interoperabilidad bit-a-bit Python↔C (`test_edge_mesh_roadmap.py`): **2 B payload** para 0 flips y **5–6 B payload** para 3% de deriva (vs 13–16 B 1-bit completo).

### 15.2 Federated Averaging Descentralizado (Decentralized FedAvg) sobre Consenso 1-Bit `[COMPLETADO EN PYTHON]`
* **Fundamento Matemático:** Pesos doblemente estocásticos simétricos de Metropolis-Hastings $a_{ij} = \frac{1}{1 + \max(\deg(i), \deg(j))}$ sobre grafos conexos (`ring`, `complete`, `small_world`, `random_geometric`) con cuantización 1-bit óptima $L_1$, Error-Feedback (EF21) y dominancia estricta Delta-RLE.
* **Implementación y Verificación:** `phase6-collective/mesh_consensus.py` (`DecentralizedFedAvgMesh`). Convergencia verificada con **>90%–100% reducción de desacuerdo** sin servidor central y **100% rechazo de paquetes bizantinos forjados** cuando se habilita Ed25519. Pendiente sketch Arduino/ESP32 en hardware físico.

### 15.3 Integridad Criptográfica y OTA Blindado (Ed25519) `[COMPLETADO EN PYTHON]`
* **Implementación Realizada:** `phase6-collective/crypto_auth.py` (`Ed25519KeyPair`, `Ed25519Authenticator`, `PeerTrustStore` con sobres autenticados `b"ES1"` y `OTAFirmwareSigner` con digest SHA-256 + firma Ed25519 de 64 B).
* **Resultados Verificados:** Firma en **`97 µs`**, verificación en **`257 µs`**, 100% rechazo de corrupción de 1 bit, adulteración de manifiesto o claves revocadas. Pendiente port Monocypher en bootloader ESP32.

### 15.4 Adaptive Data Rate (ADR) para LoRa `[COMPLETADO]`
* **Implementación Realizada:** `phase6-collective/lora_adr.py` (`LoRaADRController`, cálculo exacto de Time-on-Air Semtech AN1200.22, cumplimiento EU868 1% duty cycle y modelo energético SX1262 @ 3.3 V).
* **Resultados Verificados:** Optimización automática SF11 full 1-bit (`164.30 mJ`) → SF7 Delta-RLE (`4.11 mJ`), logrando **40.0× menor energía TX** con recuperación automática ante pérdidas de ACK.

---

## 🛠️ Fase 16 (v3.0): Tooling de Producción, Interoperabilidad y Certificación `[16.1 y 16.2 COMPLETADOS]`

### 16.1 Compilador `eon2c` — Zero-Dependency AOT C99 Generator `[COMPLETADO]`
* **Implementación Realizada:** `phase1-foundations/python/compiler/eon2c.py` (`Eon2CCompiler`, `export_esn_to_c` y CLI `python3 -m compiler.eon2c`).
* **Características Verificadas:**
  - Cero dependencias externas (solo `<stdint.h>` y `<stddef.h>`, sin `<math.h>` ni `malloc`).
  - `W_in`, `W_reservoir` (CSR disperso) y `W_out` emitidos como `static const int16_t` en Flash ROM (`.rodata`).
  - SRAM persistente mínima: **`64 bytes`** para $N=32$ (`int16_t state[32]`), Flash ROM **`3.18 KB`**.
  - Compilación limpia verificada con **`gcc -Wall -Wextra -Werror -pedantic -std=c99 -O2`**.

### 16.2 Harness de Co-Simulación Bit-Exact (Python ↔ C99) `[COMPLETADO PYTHON ↔ GCC C99 — PENDIENTE CI QEMU ARM]`
* **Implementación Realizada:** `phase1-foundations/python/esn/bit_exact_simulator.py` (`BitExactESNSimulator` en Q8.8 y Q1.14) y suite automatizada `phase1-foundations/python/tests/test_eon2c_and_bit_exact.py`.
* **Garantía Verificada:** Discrepancia estricta de **0 LSB** (`max |y_py - y_c| == 0`) entre Python y el binario C99 compilado tanto en Q8.8 como en Q1.14 leaky multi-entrada/multi-salida, con MSE vs float64 de **`2.20e-8`** en Q1.14. Pendiente pipeline CI sobre QEMU ARM Cortex-M.

### 16.3 Suite de Certificación TinyML Perf / MLCommons `[PENDIENTE]`
* **Objetivo:** Medición estandarizada y auditable del rendimiento de Eón frente a los líderes del sector (TFLite Micro, CMSIS-NN, Edge Impulse).
* **Benchmarks a Certificar:**
  1. **Predicción de Series Temporales Caóticas (Mackey-Glass Benchmark)**: Métricas de MSE, latencia por muestra y energía por inferencia.
  2. **Detección de Anomalías Industriales (Vibración IMS Bearings Dataset)**: AUC-ROC, latencia de detección y consumo de RAM.
  3. **Bioseñales ECG (MIT-BIH Arrhythmia Database)**: Detección en tiempo real con $< 2$ KB de RAM.
* **Criterio de Aceptación:** Publicación de resultados auditables en el repositorio oficial y documentación comparativa.

### 16.4 Bindings para Zephyr RTOS y MicroPython `[PENDIENTE]`
* **Implementación:**
  - Driver nativo para Zephyr RTOS (`zephyr/modules/eon_ai`), facilitando integración en proyectos automotrices e industriales basados en RTOS estándar.
  - Módulo C para MicroPython / CircuitPython para prototipado rápido en placas RP2040, ESP32 y nRF52840.

---

## 📊 Matriz de Priorización e Impacto Técnico

| Fase | Tarea / Módulo | Complejidad | Impacto Rendimiento | Impacto Energético | Prioridad |
|:----:|:---------------|:-----------:|:-------------------:|:------------------:|:---------:|
| **13** | **13.1** Stability Guard (Lyapunov) | Media | ⭐⭐⭐⭐ (Previene fallos) | Neutro | **P0 (Inmediata)** |
| **13** | **13.2** Memory Capacity Auto-Tuning | Media | ⭐⭐⭐⭐⭐ (+30% MC) | Neutro | **P0 (Inmediata)** |
| **13** | **13.3** RLS con Olvido & Factorización U-D | Alta | ⭐⭐⭐⭐⭐ (Anti-drift) | Neutro | **P0 (Inmediata)** |
| **13** | **13.4** Reservoirs Ortogonales / Cayley | Media | ⭐⭐⭐⭐ (+25% retención)| Neutro | **P1 (Alta)** |
| **14** | **14.1** CMSIS-DSP Vectorization (M4) | Media | ⭐⭐⭐⭐⭐ (3.8× velocidad) | ⭐⭐⭐⭐⭐ (3.8× ahorro) | **P0 (Inmediata)** |
| **14** | **14.2** ESP32-S3 Vector Extension | Media | ⭐⭐⭐⭐ (5× velocidad) | ⭐⭐⭐⭐ (3× ahorro) | **P1 (Alta)** |
| **14** | **14.3** Block Floating Point (Q1.14) | Media | ⭐⭐⭐⭐ (Precisión 98%) | Neutro | **P1 (Alta)** |
| **14** | **14.4** Event-Driven Wakeup Gating | Alta | ⭐⭐⭐ (Menor latencia) | ⭐⭐⭐⭐⭐ (>5 años bat.)| **P0 (Inmediata)** |
| **15** | **15.1** Delta-RLE LoRa Sync | Baja | ⭐⭐⭐ (Menor tráfico) | ⭐⭐⭐⭐⭐ (2.6× ahorro LoRa)| **P0 (Inmediata)** |
| **15** | **15.2** Decentralized FedAvg 1-Bit | Alta | ⭐⭐⭐⭐⭐ (Mesh colaborativo)| ⭐⭐⭐ (P2P eficiente) | **P1 (Alta)** |
| **15** | **15.3** Firma Criptográfica Ed25519 | Media | ⭐⭐⭐⭐⭐ (Seguridad militar) | Leve overhead (<1%) | **P1 (Alta)** |
| **16** | **16.1** Compilador `eon2c` AOT | Alta | ⭐⭐⭐⭐⭐ (Cero footprint)| ⭐⭐⭐⭐ (Zero overhead) | **P0 (Inmediata)** |
| **16** | **16.2** Harness Bit-Exact HIL (QEMU) | Media | ⭐⭐⭐⭐⭐ (Calidad CI/CD) | N/A (Tooling) | **P1 (Alta)** |
| **16** | **16.3** Suite MLCommons TinyML Perf | Media | ⭐⭐⭐⭐⭐ (Visibilidad) | N/A (Benchmark) | **P1 (Alta)** |

---

## 📈 Métricas Globales de Éxito del Roadmap (Target v3.0)

1. **Eficiencia Energética:** Reducción de la energía por inferencia ($N=50$ denso) en ARM Cortex-M4 a **$< 0.50$ µJ** (actualmente $1.60$ µJ; `libAeon` Q8.8 disperso $N=32$ ya logra $0.61$ µJ).
2. **Huella de Memoria Flash:** Mantener el núcleo C en **$< 4$ KB de Flash** y el reservoir $N=50$ en **$< 250$ bytes de RAM** para inferencia pura en modo AOT.
3. **Autonomía Operativa de Batería:** Superar los **10 años** de operación continua en monitorización con celda de litio no recargable y **$> 20$ días** en transmisión de telemetría LoRa activa periódica.
4. **Resiliencia Numérica:** Cero desbordamientos, valores NaN o degradación de estabilidad demostrados tras 1,000,000 de ciclos continuos de adaptación online.
5. **Ecosistema y Adopción:** Suite de pruebas con cobertura $> 95\%$ e integración bit-exact validada por hardware en bucle continuo.

---

*Proyecto Eón — SenseLab — Build with Sense*  
*Documento aprobado para ejecución técnica en versiones 2.5 a 3.5*
