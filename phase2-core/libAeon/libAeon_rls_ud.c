/**
 * @file libAeon_rls_ud.c
 * @brief Proyecto Eón - Implementación C99 de U-D Factorized RLS (Bierman-Thornton)
 */

#include "libAeon_rls_ud.h"
#include <math.h>
#include <string.h>

static float aeon_state_to_float(aeon_state_t v) {
#if AEON_USE_FIXED_POINT
  return (float)v / (float)AEON_SCALE;
#else
  return v;
#endif
}

static aeon_weight_t aeon_float_to_weight(float w) {
  if (w > AEON_WEIGHT_MAX) {
    w = AEON_WEIGHT_MAX;
  } else if (w < -AEON_WEIGHT_MAX) {
    w = -AEON_WEIGHT_MAX;
  }
#if AEON_USE_FIXED_POINT
  float scaled = w * (float)AEON_SCALE;
  int32_t q = (scaled >= 0.0f) ? (int32_t)(scaled + 0.5f)
                               : (int32_t)(scaled - 0.5f);
  if (q > 32767) {
    q = 32767;
  } else if (q < -32768) {
    q = -32768;
  }
  return (aeon_weight_t)q;
#else
  return w;
#endif
}

int aeon_rls_ud_init(aeon_rls_ud_t *rls, const aeon_core_t *core,
                     float forgetting_factor, float initial_p_diag,
                     float d_min, float d_max) {
  if (rls == NULL) {
    return -1;
  }
  if (!(forgetting_factor > 0.0f && forgetting_factor <= 1.0f)) {
    return -1;
  }
  if (!(d_min > 0.0f && d_max > d_min && initial_p_diag > 0.0f)) {
    return -1;
  }

  memset(rls, 0, sizeof(aeon_rls_ud_t));
  rls->beta = (double)forgetting_factor;
  rls->d_min = (double)d_min;
  rls->d_max = (double)d_max;
  rls->step_count = 0;
  rls->total_squared_error = 0.0;

  double p0 = (double)initial_p_diag;
  if (p0 < rls->d_min) {
    p0 = rls->d_min;
  } else if (p0 > rls->d_max) {
    p0 = rls->d_max;
  }

  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    rls->U[i][i] = (aeon_rls_real_t)1.0;
    rls->D[i] = (aeon_rls_real_t)p0;
  }

  if (core != NULL) {
    for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
      for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
#if AEON_USE_FIXED_POINT
        rls->W_shadow[o][i] =
            (aeon_rls_real_t)((double)core->W_out[o * AEON_RESERVOIR_SIZE + i] /
                              (double)AEON_SCALE);
#else
        rls->W_shadow[o][i] =
            (aeon_rls_real_t)core->W_out[o * AEON_RESERVOIR_SIZE + i];
#endif
      }
    }
  }

  return 0;
}

void aeon_rls_ud_sync_weights(const aeon_rls_ud_t *rls, aeon_core_t *core) {
  if (rls == NULL || core == NULL) {
    return;
  }
  for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
    for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
      core->W_out[o * AEON_RESERVOIR_SIZE + i] =
          aeon_float_to_weight((float)rls->W_shadow[o][i]);
    }
  }
  core->is_trained = true;
}

float aeon_rls_ud_step(aeon_rls_ud_t *rls, aeon_core_t *core,
                       const aeon_state_t *target) {
  if (rls == NULL || core == NULL || target == NULL) {
    return -1.0f;
  }

  const int M = AEON_RESERVOIR_SIZE;
  double z[AEON_RESERVOIR_SIZE];
  double f[AEON_RESERVOIR_SIZE];
  double v[AEON_RESERVOIR_SIZE];
  double b[AEON_RESERVOIR_SIZE];

  /* 1. Extraer vector de estado z */
  for (int i = 0; i < M; i++) {
    z[i] = (double)aeon_state_to_float(core->state[i]);
  }

  /* 2. Predicción a priori y error por canal de salida */
  double err[AEON_OUTPUT_SIZE];
  double step_sq_err = 0.0;
  for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
    double pred = 0.0;
    for (int i = 0; i < M; i++) {
      pred += (double)rls->W_shadow[o][i] * z[i];
    }
    double y_t = (double)aeon_state_to_float(target[o]);
    double e = y_t - pred;
    err[o] = e;
    step_sq_err += e * e;
  }

  /* 3. f = U^T * z, v = D * f (aprovechando que U es triangular superior unitaria) */
  for (int j = 0; j < M; j++) {
    double sum = z[j];
    for (int i = 0; i < j; i++) {
      sum += (double)rls->U[i][j] * z[i];
    }
    f[j] = sum;
    v[j] = (double)rls->D[j] * sum;
    b[j] = 0.0;
  }

  /* 4. Actualización Bierman-Thornton U-D con Olvido Direccional (Cao & Schwartz):
   *    Solo aplica factor de olvido beta en direcciones excitadas (f_j * v_j > 0),
   *    eliminando covariance windup en el espacio nulo de señales de bajo rango. */
  double alpha = rls->beta;

  for (int j = 0; j < M; j++) {
    double f_j = f[j];
    double v_j = v[j];
    double info_j = f_j * v_j;
    double alpha_prev = alpha;
    alpha = alpha_prev + info_j;

    if (alpha < 1e-12) {
      alpha = 1e-12;
    }

    /* Factor de olvido direccional beta_eff in [beta, 1.0]:
     *   info_j == 0 -> beta_eff = 1.0 (cero windup en modos no excitados)
     *   info_j >> 1e-6 -> beta_eff -> beta (olvido completo en modos activos) */
    double excitation = info_j / (info_j + 1e-6);
    double beta_eff = 1.0 - (1.0 - rls->beta) * excitation;
    double d_new = ((double)rls->D[j] * alpha_prev) / (alpha * beta_eff);
    if (d_new < rls->d_min) {
      d_new = rls->d_min;
    } else if (d_new > rls->d_max) {
      d_new = rls->d_max;
    }
    rls->D[j] = (aeon_rls_real_t)d_new;

    if (j > 0) {
      double lambda_j = -f_j / (alpha_prev > 1e-12 ? alpha_prev : 1e-12);
      for (int i = 0; i < j; i++) {
        double u_old = (double)rls->U[i][j];
        rls->U[i][j] = (aeon_rls_real_t)(u_old + lambda_j * b[i]);
        b[i] += u_old * v_j;
      }
    }

    b[j] = v_j;
  }

  /* 5. Ganancia de Kalman K = b / alpha y actualización de W_shadow */
  double inv_alpha = 1.0 / (alpha > 1e-12 ? alpha : 1e-12);
  for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
    double e_o = err[o];
    for (int i = 0; i < M; i++) {
      double k_i = b[i] * inv_alpha;
      double w_new = (double)rls->W_shadow[o][i] + e_o * k_i;
      rls->W_shadow[o][i] = (aeon_rls_real_t)w_new;
    }
  }

  /* 6. Proyectar hacia core->W_out */
  aeon_rls_ud_sync_weights(rls, core);

  rls->step_count++;
  rls->total_squared_error += step_sq_err;

  return (float)(step_sq_err / (double)AEON_OUTPUT_SIZE);
}

bool aeon_rls_ud_verify_spd(const aeon_rls_ud_t *rls) {
  if (rls == NULL) {
    return false;
  }
  const int M = AEON_RESERVOIR_SIZE;
  for (int j = 0; j < M; j++) {
    if (!isfinite((double)rls->D[j]) || rls->D[j] <= (aeon_rls_real_t)0.0) {
      return false;
    }
    if (!isfinite((double)rls->U[j][j]) ||
        fabs((double)rls->U[j][j] - 1.0) > 1e-6) {
      return false;
    }
    for (int i = 0; i < j; i++) {
      if (!isfinite((double)rls->U[i][j])) {
        return false;
      }
    }
    for (int i = j + 1; i < M; i++) {
      if (rls->U[i][j] != (aeon_rls_real_t)0.0) {
        return false;
      }
    }
  }
  for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
    for (int i = 0; i < M; i++) {
      if (!isfinite((double)rls->W_shadow[o][i])) {
        return false;
      }
    }
  }
  return true;
}

float aeon_rls_ud_get_mse(const aeon_rls_ud_t *rls) {
  if (rls == NULL || rls->step_count == 0) {
    return 0.0f;
  }
  return (float)(rls->total_squared_error /
                 ((double)rls->step_count * (double)AEON_OUTPUT_SIZE));
}
