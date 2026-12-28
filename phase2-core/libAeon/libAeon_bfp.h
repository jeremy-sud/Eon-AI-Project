/**
 * @file libAeon_bfp.h
 * @brief Proyecto Eón - Motor Block Floating Point (Q1.14), Hook CMSIS-DSP y
 *        Compuerta Neuromórfica Event-Driven (Roadmap Fase 14.1, 14.3, 14.4)
 *
 * Características:
 * - Estados y pesos del reservorio en punto fijo Q1.14 (resolución 6.1e-5,
 *   64x más preciso que Q8.8 con idéntica huella de 16 bits por parámetro).
 * - Exponente de bloque compartido (Block Floating Point) para W_out e input,
 *   evitando saturación de lectura mientras aprovecha los 14 bits fraccionarios.
 * - Activación tanh(x) mediante Padé [5/4] + reducción de rango exacta
 *   tanh(2z) = 2*t/(1+t^2), error <= 1 LSB en todo R y cero overflow int64_t.
 * - Hook nativo para CMSIS-DSP (`-DAEON_USE_CMSIS_DSP` -> `arm_dot_prod_q15` /
 *   SIMD `SMLAD` en Cortex-M4/M7) con fallback C99 bit-exacto.
 * - Compuerta neuromórfica Event-Driven (`aeon_event_gate_t`) para despertar
 *   el reservorio solo cuando ||u(t) - u(t-1)||_inf > epsilon.
 *
 * (c) 2024-2026 SenseLab - Build with Sense
 */

#ifndef LIBAEON_BFP_H
#define LIBAEON_BFP_H

#include "libAeon.h"
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================
 * CONFIGURACIÓN Q1.14 (BLOCK FLOATING POINT)
 * ============================================================ */

#define AEON_Q14_BITS 14
#define AEON_Q14_SCALE 16384 /* 2^14: 1.0 == 16384, rango [-2.0, 1.99994] */

#ifndef AEON_BFP_RESERVOIR_SIZE
#define AEON_BFP_RESERVOIR_SIZE AEON_RESERVOIR_SIZE
#endif

#ifndef AEON_BFP_INPUT_SIZE
#define AEON_BFP_INPUT_SIZE AEON_INPUT_SIZE
#endif

#ifndef AEON_BFP_OUTPUT_SIZE
#define AEON_BFP_OUTPUT_SIZE AEON_OUTPUT_SIZE
#endif

#ifndef AEON_BFP_SPARSITY_FACTOR
#define AEON_BFP_SPARSITY_FACTOR AEON_SPARSITY_FACTOR
#endif

/** Núcleo ESN en Block Floating Point Q1.14 */
typedef struct {
  uint32_t seed;
  int16_t state[AEON_BFP_RESERVOIR_SIZE]; /**< Estado en Q1.14 [-16384, 16384] */

  /* Pesos en Q1.14 con exponentes de bloque compartidos (valor = q * 2^(exp - 14)) */
  int16_t W_in[AEON_BFP_RESERVOIR_SIZE * AEON_BFP_INPUT_SIZE];
  int8_t in_block_exp;

  int16_t W_reservoir[AEON_BFP_RESERVOIR_SIZE * AEON_BFP_RESERVOIR_SIZE /
                      AEON_BFP_SPARSITY_FACTOR];
  uint16_t sparse_indices[AEON_BFP_RESERVOIR_SIZE * AEON_BFP_RESERVOIR_SIZE /
                          AEON_BFP_SPARSITY_FACTOR];
  uint16_t sparse_count;

  int16_t W_out[AEON_BFP_OUTPUT_SIZE * AEON_BFP_RESERVOIR_SIZE];
  int8_t out_block_exp;

  uint32_t samples_processed;
  bool is_trained;
} aeon_bfp_core_t;

/** Compuerta Neuromórfica Event-Driven (Roadmap 14.4) */
typedef struct {
  float threshold;                     /**< Umbral epsilon de activación */
  float hysteresis;                    /**< Factor en (0, 1] para evitar rebote */
  uint32_t max_sleep_steps;            /**< Límite de latido (0 = sin límite) */
  float last_active_input[AEON_BFP_INPUT_SIZE];
  uint32_t total_steps;
  uint32_t active_steps;
  uint32_t sleep_steps;
  uint32_t consecutive_sleep;
  bool initialized;
} aeon_event_gate_t;

/* ============================================================
 * FUNCIONES BFP Q1.14
 * ============================================================ */

/** Desplazamiento con redondeo simétrico sin UB sobre negativos */
int32_t aeon_q14_round_shift(int64_t acc, int shift);

/** Activación tanh(x) en Q1.14 con Padé [5/4] + reducción de rango (<= 1 LSB) */
int16_t aeon_bfp_tanh_q14(int32_t x_q14);

/** Producto punto int16 x int16 con hook CMSIS-DSP (arm_dot_prod_q15) */
int64_t aeon_bfp_dot_q14(const int16_t *a, const int16_t *b, uint32_t len);

/** Inicializa núcleo BFP Q1.14 con calibración espectral automática (ESP < 1) */
int aeon_bfp_init(aeon_bfp_core_t *core, uint32_t seed);

/** Resetea los estados a cero */
void aeon_bfp_reset(aeon_bfp_core_t *core);

/** Estima el radio espectral rho(W) del reservorio Q1.14 */
float aeon_bfp_spectral_radius(const aeon_bfp_core_t *core);

/** Actualiza estado en Q1.14 dada una entrada en Q1.14 (o float mediante helper) */
void aeon_bfp_update_q14(aeon_bfp_core_t *core, const int16_t *input_q14);

/** Actualiza estado con leaky integrator alpha in (0, 1] usando entradas float */
void aeon_bfp_update_leaky(aeon_bfp_core_t *core, const float *input,
                           float leak_rate);

/** Predicción en float usando W_out Q1.14 * 2^(out_block_exp) y hook SIMD */
void aeon_bfp_predict(const aeon_bfp_core_t *core, float *output);

/** Entrenamiento Ridge + Cholesky in-place con selección automática de out_block_exp */
float aeon_bfp_train(aeon_bfp_core_t *core, const float *inputs,
                     const float *targets, uint16_t n_samples,
                     uint16_t washout, float ridge_lambda);

/** Uso de memoria en bytes de la estructura BFP */
uint32_t aeon_bfp_memory_usage(const aeon_bfp_core_t *core);

/* ============================================================
 * FUNCIONES EVENT-DRIVEN GATING (ROADMAP 14.4)
 * ============================================================ */

/** Inicializa compuerta neuromórfica basada en eventos */
int aeon_event_gate_init(aeon_event_gate_t *gate, float threshold,
                         float hysteresis, uint32_t max_sleep_steps);

/**
 * @brief Decide si el reservorio debe despertar ante la nueva entrada.
 *
 * Despierta si:
 *  - Es la primera muestra, o
 *  - max_i |input[i] - last_active_input[i]| > epsilon_eff, o
 *  - consecutive_sleep >= max_sleep_steps (latido anti-deriva).
 */
bool aeon_event_gate_should_wake(aeon_event_gate_t *gate, const float *input,
                                 uint32_t dim);

/** Fracción de pasos activos en [0, 1] (ciclo de trabajo) */
float aeon_event_gate_duty_cycle(const aeon_event_gate_t *gate);

/**
 * @brief Estima el ahorro energético porcentual considerando potencia activa y sleep.
 *
 * @param gate Estado de la compuerta
 * @param active_power_mw Potencia activa del MCU (ej. 50.0 mW)
 * @param sleep_power_mw Potencia en deep sleep (ej. 0.05 mW = 50 uW)
 * @return Fracción de energía ahorrada en [0, 1]
 */
float aeon_event_gate_energy_savings(const aeon_event_gate_t *gate,
                                     float active_power_mw,
                                     float sleep_power_mw);

#ifdef __cplusplus
}
#endif

#endif /* LIBAEON_BFP_H */
