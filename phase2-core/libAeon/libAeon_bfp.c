/**
 * @file libAeon_bfp.c
 * @brief Proyecto Eón - Implementación BFP Q1.14, Hook CMSIS-DSP y Event Gate
 */

#include "libAeon_bfp.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef AEON_USE_CMSIS_DSP
#include "arm_math.h"
#endif

/* ============================================================
 * PRIMITIVAS DE PUNTO FIJO Q1.14 Y SIMD
 * ============================================================ */

int32_t aeon_q14_round_shift(int64_t acc, int shift) {
  if (shift == 0) {
    return (int32_t)acc;
  }
  if (shift < 0) {
    return (int32_t)(acc << (-shift));
  }
  int64_t half = (int64_t)1 << (shift - 1);
  if (acc >= 0) {
    return (int32_t)((acc + half) >> shift);
  }
  return (int32_t)(-(((-acc) + half) >> shift));
}

static int16_t clamp_i16(int32_t v) {
  if (v > 32767) {
    return 32767;
  }
  if (v < -32768) {
    return -32768;
  }
  return (int16_t)v;
}

static int16_t float_to_q14(float x) {
  float scaled = x * (float)AEON_Q14_SCALE;
  if (scaled >= 32767.0f) {
    return 32767;
  }
  if (scaled <= -32768.0f) {
    return -32768;
  }
  return (scaled >= 0.0f) ? (int16_t)(scaled + 0.5f)
                          : (int16_t)(scaled - 0.5f);
}

/**
 * @brief Producto punto Q1.14 x Q1.14 -> Q2.28 (int64_t).
 *
 * Cuando se compila con -DAEON_USE_CMSIS_DSP utiliza `arm_dot_prod_q15`
 * (instrucción SIMD SMLAD de 2 MAC/ciclo en ARM Cortex-M4/M7/M33).
 */
int64_t aeon_bfp_dot_q14(const int16_t *a, const int16_t *b, uint32_t len) {
  if (a == NULL || b == NULL || len == 0) {
    return 0;
  }
#ifdef AEON_USE_CMSIS_DSP
  q63_t acc = 0;
  arm_dot_prod_q15((const q15_t *)a, (const q15_t *)b, len, &acc);
  return (int64_t)acc;
#else
  int64_t acc = 0;
  for (uint32_t i = 0; i < len; i++) {
    acc += (int64_t)a[i] * (int64_t)b[i];
  }
  return acc;
#endif
}

/**
 * @brief tanh(x) en Q1.14 mediante Padé [5/4] + identidad exacta de ángulo doble:
 *   1. Reducción de rango: z = x / 2^k hasta |z| <= 1.5 (k <= 2).
 *   2. Padé [5/4] en z: error < 2e-7 (< 0.004 LSB en Q1.14).
 *   3. Reconstrucción: tanh(2z) = 2*t / (1 + t^2) repetida k veces.
 *
 * Garantiza monotonía estricta, imparidad exacta, cero overflow en int64_t
 * y error <= 1 LSB (6.1e-5) en todo R.
 */
int16_t aeon_bfp_tanh_q14(int32_t x_q14) {
  /* tanh(5.8) = 0.9999817 -> 16383.7 -> 16384 en Q1.14 */
  const int32_t sat_limit = 95027; /* round(5.8 * 16384) */
  if (x_q14 >= sat_limit) {
    return (int16_t)AEON_Q14_SCALE;
  }
  if (x_q14 <= -sat_limit) {
    return (int16_t)(-AEON_Q14_SCALE);
  }

  int halvings = 0;
  int64_t z = (int64_t)x_q14;
  const int64_t range_limit = 24576; /* 1.5 * 16384 */

  while (z > range_limit || z < -range_limit) {
    z = (z >= 0) ? ((z + 1) >> 1) : -(((-z) + 1) >> 1);
    halvings++;
  }

  const int64_t S = (int64_t)AEON_Q14_SCALE; /* 16384 */
  const int64_t S2 = S * S;                  /* 268435456 */

  int64_t u = (z * z + (S >> 1)) >> AEON_Q14_BITS; /* z^2 en Q1.14 */
  int64_t num_bracket = 945 * S2 + 105 * S * u + u * u;
  int64_t den = 945 * S2 + 420 * S * u + 15 * u * u;
  int64_t num = z * num_bracket;

  int64_t t;
  if (num >= 0) {
    t = (num + (den >> 1)) / den;
  } else {
    t = -(((-num) + (den >> 1)) / den);
  }

  for (int h = 0; h < halvings; h++) {
    int64_t d = S2 + t * t;
    int64_t n = 2 * t * S2;
    if (n >= 0) {
      t = (n + (d >> 1)) / d;
    } else {
      t = -(((-n) + (d >> 1)) / d);
    }
  }

  if (t > S) {
    return (int16_t)S;
  }
  if (t < -S) {
    return (int16_t)(-S);
  }
  return (int16_t)t;
}

/* ============================================================
 * INICIALIZACIÓN Y PROPIEDAD DE ESTADO DE ECO (ESP)
 * ============================================================ */

float aeon_bfp_spectral_radius(const aeon_bfp_core_t *core) {
  if (core == NULL || core->sparse_count == 0) {
    return 0.0f;
  }

  float v[AEON_BFP_RESERVOIR_SIZE];
  float w[AEON_BFP_RESERVOIR_SIZE];

  uint32_t rng = 0x9E3779B9u ^ (uint32_t)core->sparse_count;
  float norm = 0.0f;
  for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
    uint32_t r = aeon_random(&rng);
    v[i] = ((float)(r & 0xFFFFu) / 32768.0f) - 1.0f;
    norm += v[i] * v[i];
  }
  norm = sqrtf(norm);
  if (norm < 1e-12f) {
    return 0.0f;
  }
  for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
    v[i] /= norm;
  }

  float log_growth_sum = 0.0f;
  const int warmup_iters = 8;
  const int measure_iters = 16;
  int counted = 0;

  for (int iter = 0; iter < warmup_iters + measure_iters; iter++) {
    for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
      w[i] = 0.0f;
    }
    for (int k = 0; k < core->sparse_count; k++) {
      uint16_t idx = core->sparse_indices[k];
      int i = idx / AEON_BFP_RESERVOIR_SIZE;
      int j = idx % AEON_BFP_RESERVOIR_SIZE;
      float wk = (float)core->W_reservoir[k] / (float)AEON_Q14_SCALE;
      w[i] += wk * v[j];
    }

    float w_norm = 0.0f;
    for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
      w_norm += w[i] * w[i];
    }
    w_norm = sqrtf(w_norm);
    if (w_norm < 1e-12f) {
      return 0.0f;
    }
    if (iter >= warmup_iters) {
      log_growth_sum += logf(w_norm);
      counted++;
    }
    float inv = 1.0f / w_norm;
    for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
      v[i] = w[i] * inv;
    }
  }

  return (counted > 0) ? expf(log_growth_sum / (float)counted) : 0.0f;
}

int aeon_bfp_init(aeon_bfp_core_t *core, uint32_t seed) {
  if (core == NULL) {
    return -1;
  }

  memset(core, 0, sizeof(aeon_bfp_core_t));
  if (seed == 0) {
    seed = 42u;
  }
  core->seed = seed;
  core->in_block_exp = 0;
  core->out_block_exp = 0;

  uint32_t rng = seed;

  /* 1. Pesos de entrada W_in en [-0.5, 0.5] en Q1.14 */
  for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE * AEON_BFP_INPUT_SIZE; i++) {
    uint32_t r = aeon_random(&rng);
    float val = (((float)(r & 0xFFFFu) / 32768.0f) - 1.0f) * 0.5f;
    core->W_in[i] = float_to_q14(val);
  }

  /* 2. Matriz dispersa del reservorio */
  int max_sparse =
      AEON_BFP_RESERVOIR_SIZE * AEON_BFP_RESERVOIR_SIZE / AEON_BFP_SPARSITY_FACTOR;
  core->sparse_count = 0;
  for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
    for (int j = 0; j < AEON_BFP_RESERVOIR_SIZE; j++) {
      if ((aeon_random(&rng) % AEON_BFP_SPARSITY_FACTOR) == 0 &&
          core->sparse_count < max_sparse) {
        uint32_t r = aeon_random(&rng);
        float val = (((float)(r & 0xFFFFu) / 32768.0f) - 1.0f) * 0.45f;
        core->W_reservoir[core->sparse_count] = float_to_q14(val);
        core->sparse_indices[core->sparse_count] =
            (uint16_t)(i * AEON_BFP_RESERVOIR_SIZE + j);
        core->sparse_count++;
      }
    }
  }

  /* 3. Calibración espectral automática -> rho(W) = AEON_TARGET_SPECTRAL_RADIUS */
  float rho = aeon_bfp_spectral_radius(core);
  if (rho > 1e-4f) {
    float scale = AEON_TARGET_SPECTRAL_RADIUS / rho;
    for (int k = 0; k < core->sparse_count; k++) {
      float scaled = ((float)core->W_reservoir[k] / (float)AEON_Q14_SCALE) * scale;
      core->W_reservoir[k] = float_to_q14(scaled);
    }
  }

  return 0;
}

void aeon_bfp_reset(aeon_bfp_core_t *core) {
  if (core == NULL) {
    return;
  }
  memset(core->state, 0, sizeof(core->state));
}

/* ============================================================
 * INFERENCIA Y ACTUALIZACIÓN EN Q1.14
 * ============================================================ */

void aeon_bfp_update_q14(aeon_bfp_core_t *core, const int16_t *input_q14) {
  if (core == NULL || input_q14 == NULL) {
    return;
  }

  int64_t acc[AEON_BFP_RESERVOIR_SIZE];

  /* Contribución de entrada W_in * u con exponente de bloque in_block_exp */
  for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
    int64_t in_acc = aeon_bfp_dot_q14(
        &core->W_in[i * AEON_BFP_INPUT_SIZE], input_q14, AEON_BFP_INPUT_SIZE);
    if (core->in_block_exp > 0) {
      in_acc <<= core->in_block_exp;
    } else if (core->in_block_exp < 0) {
      int sh = -core->in_block_exp;
      int64_t half = (int64_t)1 << (sh - 1);
      in_acc = (in_acc >= 0) ? ((in_acc + half) >> sh)
                             : -(((-in_acc) + half) >> sh);
    }
    acc[i] = in_acc;
  }

  /* Contribución recurrente dispersa W_reservoir * state en Q2.28 */
  for (int k = 0; k < core->sparse_count; k++) {
    uint16_t idx = core->sparse_indices[k];
    int i = idx / AEON_BFP_RESERVOIR_SIZE;
    int j = idx % AEON_BFP_RESERVOIR_SIZE;
    acc[i] += (int64_t)core->W_reservoir[k] * (int64_t)core->state[j];
  }

  /* Único desplazamiento con redondeo simétrico Q2.28 -> Q1.14 + tanh Q1.14 */
  for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
    int32_t pre = aeon_q14_round_shift(acc[i], AEON_Q14_BITS);
    core->state[i] = aeon_bfp_tanh_q14(pre);
  }

  core->samples_processed++;
}

void aeon_bfp_update_leaky(aeon_bfp_core_t *core, const float *input,
                           float leak_rate) {
  if (core == NULL || input == NULL) {
    return;
  }
  if (leak_rate <= 0.0f) {
    return;
  }
  if (leak_rate > 1.0f) {
    leak_rate = 1.0f;
  }

  int16_t prev[AEON_BFP_RESERVOIR_SIZE];
  memcpy(prev, core->state, sizeof(prev));

  int16_t in_q14[AEON_BFP_INPUT_SIZE];
  for (int j = 0; j < AEON_BFP_INPUT_SIZE; j++) {
    in_q14[j] = float_to_q14(input[j]);
  }

  aeon_bfp_update_q14(core, in_q14);

  if (leak_rate < 1.0f) {
    int32_t alpha_q = (int32_t)(leak_rate * (float)AEON_Q14_SCALE + 0.5f);
    int32_t one_minus_q = AEON_Q14_SCALE - alpha_q;
    for (int i = 0; i < AEON_BFP_RESERVOIR_SIZE; i++) {
      int64_t blended = (int64_t)one_minus_q * (int64_t)prev[i] +
                        (int64_t)alpha_q * (int64_t)core->state[i];
      core->state[i] = clamp_i16(aeon_q14_round_shift(blended, AEON_Q14_BITS));
    }
  }
}

void aeon_bfp_predict(const aeon_bfp_core_t *core, float *output) {
  if (core == NULL || output == NULL) {
    return;
  }

  /* Escala combinada: W_out (Q1.14 * 2^out_block_exp) * state (Q1.14) = Q2.28 * 2^e */
  float scale = ldexpf(1.0f, (int)core->out_block_exp - 2 * AEON_Q14_BITS);

  for (int o = 0; o < AEON_BFP_OUTPUT_SIZE; o++) {
    int64_t acc = aeon_bfp_dot_q14(
        &core->W_out[o * AEON_BFP_RESERVOIR_SIZE], core->state,
        AEON_BFP_RESERVOIR_SIZE);
    output[o] = (float)acc * scale;
  }
}

/* ============================================================
 * ENTRENAMIENTO RIDGE + CHOLESKY IN-PLACE + EXPONENTE BFP ÓPTIMO
 * ============================================================ */

static bool cholesky_solve_inplace(double A[AEON_BFP_RESERVOIR_SIZE][AEON_BFP_RESERVOIR_SIZE],
                                   double b[AEON_BFP_RESERVOIR_SIZE],
                                   double x[AEON_BFP_RESERVOIR_SIZE], int N) {
  for (int i = 0; i < N; i++) {
    for (int j = 0; j <= i; j++) {
      double sum = A[i][j];
      for (int k = 0; k < j; k++) {
        sum -= A[i][k] * A[j][k];
      }
      if (i == j) {
        if (sum <= 1e-12) {
          return false;
        }
        A[i][j] = sqrt(sum);
      } else {
        A[i][j] = sum / A[j][j];
      }
    }
  }

  /* Forward substitution L y = b */
  for (int i = 0; i < N; i++) {
    double sum = b[i];
    for (int k = 0; k < i; k++) {
      sum -= A[i][k] * x[k];
    }
    x[i] = sum / A[i][i];
  }

  /* Backward substitution L^T x = y */
  for (int i = N - 1; i >= 0; i--) {
    double sum = x[i];
    for (int k = i + 1; k < N; k++) {
      sum -= A[k][i] * x[k];
    }
    x[i] = sum / A[i][i];
  }
  return true;
}

float aeon_bfp_train(aeon_bfp_core_t *core, const float *inputs,
                     const float *targets, uint16_t n_samples,
                     uint16_t washout, float ridge_lambda) {
  if (core == NULL || inputs == NULL || targets == NULL ||
      n_samples <= washout) {
    return -1.0f;
  }

  const int N = AEON_BFP_RESERVOIR_SIZE;
  const int eff_samples = (int)(n_samples - washout);
  if (ridge_lambda <= 0.0f) {
    ridge_lambda = 1e-4f;
  }

  double XtX[AEON_BFP_RESERVOIR_SIZE][AEON_BFP_RESERVOIR_SIZE];
  double XtY[AEON_BFP_OUTPUT_SIZE][AEON_BFP_RESERVOIR_SIZE];
  memset(XtX, 0, sizeof(XtX));
  memset(XtY, 0, sizeof(XtY));

  aeon_bfp_reset(core);

  for (uint16_t t = 0; t < n_samples; t++) {
    int16_t in_q14[AEON_BFP_INPUT_SIZE];
    for (int j = 0; j < AEON_BFP_INPUT_SIZE; j++) {
      in_q14[j] = float_to_q14(inputs[t * AEON_BFP_INPUT_SIZE + j]);
    }
    aeon_bfp_update_q14(core, in_q14);

    if (t >= washout) {
      double s[AEON_BFP_RESERVOIR_SIZE];
      for (int i = 0; i < N; i++) {
        s[i] = (double)core->state[i] / (double)AEON_Q14_SCALE;
      }
      for (int i = 0; i < N; i++) {
        for (int j = 0; j <= i; j++) {
          XtX[i][j] += s[i] * s[j];
        }
        for (int o = 0; o < AEON_BFP_OUTPUT_SIZE; o++) {
          XtY[o][i] += s[i] * (double)targets[t * AEON_BFP_OUTPUT_SIZE + o];
        }
      }
    }
  }

  /* Simetrizar y regularizar */
  for (int i = 0; i < N; i++) {
    for (int j = 0; j < i; j++) {
      XtX[j][i] = XtX[i][j];
    }
    XtX[i][i] += (double)ridge_lambda;
  }

  /* Resolver (S^T S + lambda I) W_out^T = S^T Y */
  double W_fp[AEON_BFP_OUTPUT_SIZE][AEON_BFP_RESERVOIR_SIZE];
  double max_abs_w = 0.0;

  for (int o = 0; o < AEON_BFP_OUTPUT_SIZE; o++) {
    double A_copy[AEON_BFP_RESERVOIR_SIZE][AEON_BFP_RESERVOIR_SIZE];
    memcpy(A_copy, XtX, sizeof(XtX));
    double sol[AEON_BFP_RESERVOIR_SIZE];
    if (!cholesky_solve_inplace(A_copy, XtY[o], sol, N)) {
      return -1.0f;
    }
    for (int i = 0; i < N; i++) {
      W_fp[o][i] = sol[i];
      double a = fabs(sol[i]);
      if (a > max_abs_w) {
        max_abs_w = a;
      }
    }
  }

  /* Elegir exponente de bloque compartido óptimo para Q1.14 (rango [-1.9999, 1.9999]) */
  int8_t block_exp = 0;
  if (max_abs_w > 1e-12) {
    /* Queremos max_abs_w * 2^(-block_exp) <= 1.95 -> block_exp = ceil(log2(max_abs_w / 1.95)) */
    double ratio = max_abs_w / 1.95;
    int exp_int = (int)ceil(log2(ratio));
    if (exp_int < -12) {
      exp_int = -12;
    } else if (exp_int > 12) {
      exp_int = 12;
    }
    block_exp = (int8_t)exp_int;
  }
  core->out_block_exp = block_exp;

  double inv_block = ldexp(1.0, -(int)block_exp);
  for (int o = 0; o < AEON_BFP_OUTPUT_SIZE; o++) {
    for (int i = 0; i < N; i++) {
      core->W_out[o * N + i] = float_to_q14((float)(W_fp[o][i] * inv_block));
    }
  }
  core->is_trained = true;

  /* Evaluación exacta de MSE post-entrenamiento respetando washout */
  aeon_bfp_reset(core);
  double mse_sum = 0.0;
  for (uint16_t t = 0; t < n_samples; t++) {
    int16_t in_q14[AEON_BFP_INPUT_SIZE];
    for (int j = 0; j < AEON_BFP_INPUT_SIZE; j++) {
      in_q14[j] = float_to_q14(inputs[t * AEON_BFP_INPUT_SIZE + j]);
    }
    aeon_bfp_update_q14(core, in_q14);

    if (t >= washout) {
      float pred[AEON_BFP_OUTPUT_SIZE];
      aeon_bfp_predict(core, pred);
      for (int o = 0; o < AEON_BFP_OUTPUT_SIZE; o++) {
        double d = (double)targets[t * AEON_BFP_OUTPUT_SIZE + o] - (double)pred[o];
        mse_sum += d * d;
      }
    }
  }

  return (float)(mse_sum / ((double)eff_samples * (double)AEON_BFP_OUTPUT_SIZE));
}

uint32_t aeon_bfp_memory_usage(const aeon_bfp_core_t *core) {
  if (core == NULL) {
    return 0;
  }
  return (uint32_t)sizeof(aeon_bfp_core_t);
}

/* ============================================================
 * COMPUERTA NEUROMÓRFICA EVENT-DRIVEN (ROADMAP 14.4)
 * ============================================================ */

int aeon_event_gate_init(aeon_event_gate_t *gate, float threshold,
                         float hysteresis, uint32_t max_sleep_steps) {
  if (gate == NULL || threshold < 0.0f ||
      !(hysteresis > 0.0f && hysteresis <= 1.0f)) {
    return -1;
  }
  memset(gate, 0, sizeof(aeon_event_gate_t));
  gate->threshold = threshold;
  gate->hysteresis = hysteresis;
  gate->max_sleep_steps = max_sleep_steps;
  gate->initialized = false;
  return 0;
}

bool aeon_event_gate_should_wake(aeon_event_gate_t *gate, const float *input,
                                 uint32_t dim) {
  if (gate == NULL || input == NULL || dim == 0) {
    return true;
  }
  uint32_t eff_dim = (dim > AEON_BFP_INPUT_SIZE) ? AEON_BFP_INPUT_SIZE : dim;
  gate->total_steps++;

  if (!gate->initialized) {
    for (uint32_t i = 0; i < eff_dim; i++) {
      gate->last_active_input[i] = input[i];
    }
    gate->initialized = true;
    gate->active_steps++;
    gate->consecutive_sleep = 0;
    return true;
  }

  float max_delta = 0.0f;
  for (uint32_t i = 0; i < eff_dim; i++) {
    float d = fabsf(input[i] - gate->last_active_input[i]);
    if (d > max_delta) {
      max_delta = d;
    }
  }

  /* Si está dormido exige cruzar threshold completo; si viene activo aplica histéresis */
  float eff_thresh = (gate->consecutive_sleep > 0)
                         ? gate->threshold
                         : (gate->threshold * gate->hysteresis);

  bool heartbeat_due =
      (gate->max_sleep_steps > 0 &&
       gate->consecutive_sleep >= gate->max_sleep_steps);

  if (max_delta > eff_thresh || heartbeat_due) {
    for (uint32_t i = 0; i < eff_dim; i++) {
      gate->last_active_input[i] = input[i];
    }
    gate->active_steps++;
    gate->consecutive_sleep = 0;
    return true;
  }

  gate->sleep_steps++;
  gate->consecutive_sleep++;
  return false;
}

float aeon_event_gate_duty_cycle(const aeon_event_gate_t *gate) {
  if (gate == NULL || gate->total_steps == 0) {
    return 0.0f;
  }
  return (float)gate->active_steps / (float)gate->total_steps;
}

float aeon_event_gate_energy_savings(const aeon_event_gate_t *gate,
                                     float active_power_mw,
                                     float sleep_power_mw) {
  if (gate == NULL || gate->total_steps == 0 || active_power_mw <= 0.0f) {
    return 0.0f;
  }
  float duty = aeon_event_gate_duty_cycle(gate);
  float avg_power = duty * active_power_mw + (1.0f - duty) * sleep_power_mw;
  float savings = 1.0f - (avg_power / active_power_mw);
  if (savings < 0.0f) {
    return 0.0f;
  }
  if (savings > 1.0f) {
    return 1.0f;
  }
  return savings;
}
