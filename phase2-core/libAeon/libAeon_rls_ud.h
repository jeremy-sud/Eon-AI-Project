/**
 * @file libAeon_rls_ud.h
 * @brief Proyecto Eón - Recursive Least Squares con Factorización U-D en C99
 *
 * Puerto embebido (cero malloc, memoria estática) del algoritmo de Bierman-Thornton
 * para actualización online incondicionalmente estable de W_out en libAeon.
 *
 * Garantía matemática:
 *   P(t) = U(t) * diag(D(t)) * U(t)^T
 * donde U es triangular superior unitaria y D_j in [d_min, d_max] > 0,
 * asegurando que P(t) permanece estrictamente definida positiva (SPD)
 * indefinidamente incluso en aritmética float32 / Q8.8.
 *
 * (c) 2024-2026 SenseLab - Build with Sense
 */

#ifndef LIBAEON_RLS_UD_H
#define LIBAEON_RLS_UD_H

#include "libAeon.h"
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/** Precisión interna de los factores U-D (double por defecto para estabilidad a largo horizonte) */
#ifndef AEON_RLS_REAL_T
#define AEON_RLS_REAL_T double
#endif
typedef AEON_RLS_REAL_T aeon_rls_real_t;

/** Estado del estimador U-D RLS (memoria estática, sin asignación dinámica) */
typedef struct {
  aeon_rls_real_t U[AEON_RESERVOIR_SIZE][AEON_RESERVOIR_SIZE]; /**< Factor triangular superior unitario */
  aeon_rls_real_t D[AEON_RESERVOIR_SIZE];                      /**< Diagonal estrictamente positiva */
  aeon_rls_real_t W_shadow[AEON_OUTPUT_SIZE][AEON_RESERVOIR_SIZE]; /**< Sombra alta precisión de W_out */
  double beta;                                       /**< Factor de olvido en (0, 1] */
  double d_min;                                      /**< Cota inferior SPD para D_j */
  double d_max;                                      /**< Cota superior anti-windup para D_j */
  uint32_t step_count;                               /**< Número de actualizaciones */
  double total_squared_error;                        /**< Error cuadrático acumulado */
} aeon_rls_ud_t;

/**
 * @brief Inicializa el estimador U-D RLS con U = I, D = initial_p_diag * I.
 *
 * @param rls Puntero a la estructura U-D RLS
 * @param core Núcleo libAeon opcional desde el cual copiar W_out inicial (puede ser NULL)
 * @param forgetting_factor Factor de olvido beta en (0, 1] (ej. 0.995f)
 * @param initial_p_diag Varianza a priori inicial (ej. 100.0f)
 * @param d_min Cota inferior estrictamente positiva (ej. 1e-7f)
 * @param d_max Cota superior anti-windup (ej. 1e6f)
 * @return 0 si éxito, -1 si los parámetros son inválidos
 */
int aeon_rls_ud_init(aeon_rls_ud_t *rls, const aeon_core_t *core,
                     float forgetting_factor, float initial_p_diag,
                     float d_min, float d_max);

/**
 * @brief Ejecuta un paso online Bierman-Thornton usando core->state y target,
 *        actualizando W_shadow y proyectando simétricamente hacia core->W_out.
 *
 * @param rls Estado U-D RLS
 * @param core Núcleo libAeon cuyo estado actual se usa como vector de características
 * @param target Vector objetivo de longitud AEON_OUTPUT_SIZE
 * @return Error cuadrático medio (MSE) a priori de este paso (-1.0f si error)
 */
float aeon_rls_ud_step(aeon_rls_ud_t *rls, aeon_core_t *core,
                       const aeon_state_t *target);

/**
 * @brief Sincroniza los pesos float32 internos (W_shadow) hacia core->W_out
 *        respetando AEON_WEIGHT_MAX y redondeo simétrico en Q8.8.
 */
void aeon_rls_ud_sync_weights(const aeon_rls_ud_t *rls, aeon_core_t *core);

/**
 * @brief Verifica los invariantes SPD: D_j > 0 finito, U unitaria triangular
 *        superior y todos los pesos finitos.
 */
bool aeon_rls_ud_verify_spd(const aeon_rls_ud_t *rls);

/**
 * @brief Devuelve el MSE acumulado promedio desde la inicialización.
 */
float aeon_rls_ud_get_mse(const aeon_rls_ud_t *rls);

#ifdef __cplusplus
}
#endif

#endif /* LIBAEON_RLS_UD_H */
