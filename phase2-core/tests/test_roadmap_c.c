/**
 * @file test_roadmap_c.c
 * @brief Tests de regresión C99 para Roadmap Fase 13.3 (U-D RLS en C) y
 *        Fase 14 (Block Floating Point Q1.14, Hook CMSIS-DSP y Event Gate)
 */

#include "../libAeon/libAeon.h"
#include "../libAeon/libAeon_bfp.h"
#include "../libAeon/libAeon_rls_ud.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#define ASSERT_TRUE(cond, msg)                                                 \
  do {                                                                         \
    if (!(cond)) {                                                             \
      fprintf(stderr, "FAIL: %s (line %d)\n", msg, __LINE__);                  \
      exit(1);                                                                 \
    }                                                                          \
  } while (0)

static void test_bfp_tanh_q14_accuracy(void) {
  printf("Testing BFP Q1.14 Padé [5/4] + range-reduction tanh...\n");

  /* Imparidad exacta y conservación del cero */
  ASSERT_TRUE(aeon_bfp_tanh_q14(0) == 0, "tanh(0) == 0");

  int16_t prev = -AEON_Q14_SCALE;
  double max_err = 0.0;

  for (int32_t xq = -98000; xq <= 98000; xq += 256) {
    int16_t yq = aeon_bfp_tanh_q14(xq);
    int16_t yq_neg = aeon_bfp_tanh_q14(-xq);
    ASSERT_TRUE(yq == -yq_neg, "tanh Q1.14 must be strictly odd");
    ASSERT_TRUE(yq >= prev, "tanh Q1.14 must be monotonically non-decreasing");
    prev = yq;

    double xf = (double)xq / (double)AEON_Q14_SCALE;
    double yf = (double)yq / (double)AEON_Q14_SCALE;
    double ref = tanh(xf);
    double err = fabs(yf - ref);
    if (err > max_err) {
      max_err = err;
    }
  }

  printf("  Max abs error over [-6, 6]: %.6f (1 LSB = %.6f)\n", max_err,
         1.0 / (double)AEON_Q14_SCALE);
  ASSERT_TRUE(max_err <= 2.0 / (double)AEON_Q14_SCALE,
              "tanh Q1.14 error must be <= 2 LSB");
  printf("  [PASS]\n");
}

static void test_bfp_q14_vs_q88_precision(void) {
  printf("Testing BFP Q1.14 training & precision vs Q8.8...\n");

  const uint16_t T = 260;
  const uint16_t washout = 40;
  float inputs_f[260];
  float targets_f[260];
  aeon_state_t inputs_q8[260];
  aeon_state_t targets_q8[260];

  for (uint16_t t = 0; t < T; t++) {
    float u = 0.5f * sinf(0.15f * (float)t) + 0.25f * cosf(0.07f * (float)t);
    float y = 0.5f * sinf(0.15f * (float)(t + 1)) +
              0.25f * cosf(0.07f * (float)(t + 1));
    inputs_f[t] = u;
    targets_f[t] = y;
#if AEON_USE_FIXED_POINT
    inputs_q8[t] = (aeon_state_t)(u * (float)AEON_SCALE);
    targets_q8[t] = (aeon_state_t)(y * (float)AEON_SCALE);
#else
    inputs_q8[t] = u;
    targets_q8[t] = y;
#endif
  }

  aeon_bfp_core_t bfp;
  ASSERT_TRUE(aeon_bfp_init(&bfp, 137) == 0, "bfp init");
  float rho_bfp = aeon_bfp_spectral_radius(&bfp);
  ASSERT_TRUE(rho_bfp > 0.70f && rho_bfp < 1.0f, "bfp ESP rho < 1");

  float mse_bfp = aeon_bfp_train(&bfp, inputs_f, targets_f, T, washout, 1e-4f);

  aeon_core_t core_q8;
  ASSERT_TRUE(aeon_birth(&core_q8, 137) == 0, "q88 init");
  float mse_q8 = aeon_train(&core_q8, inputs_q8, targets_q8, T, washout);

  printf("  rho_bfp=%.4f | out_block_exp=%d | MSE Q1.14=%.6f | MSE Q8.8=%.6f | "
         "RAM=%u B\n",
         rho_bfp, (int)bfp.out_block_exp, mse_bfp, mse_q8,
         aeon_bfp_memory_usage(&bfp));

  ASSERT_TRUE(mse_bfp >= 0.0f && mse_bfp < 0.002f, "BFP Q1.14 MSE < 0.002");
  ASSERT_TRUE(mse_bfp < mse_q8, "BFP Q1.14 must beat Q8.8 precision");
  printf("  [PASS]\n");
}

static void test_c_ud_rls_long_horizon_spd(void) {
  printf("Testing C U-D Factorized RLS SPD stability & tracking (5000 steps)...\n");

  aeon_core_t core;
  ASSERT_TRUE(aeon_birth(&core, 42) == 0, "core birth");

  aeon_rls_ud_t rls;
  ASSERT_TRUE(aeon_rls_ud_init(&rls, &core, 0.992f, 50.0f, 1e-7f, 1e5f) == 0,
              "rls_ud init");

  double mse_early = 0.0;
  double mse_late = 0.0;
  double mse_after_drift = 0.0;

  for (int t = 0; t < 5000; t++) {
    /* Cambio de régimen (sensor drift) en t = 2500 */
    float freq = (t < 2500) ? 0.12f : 0.21f;
    float amp = (t < 2500) ? 0.6f : 0.8f;
    float u_f = amp * sinf(freq * (float)t);
    float y_f = amp * sinf(freq * (float)(t + 1));

#if AEON_USE_FIXED_POINT
    aeon_state_t u_s = (aeon_state_t)(u_f * (float)AEON_SCALE);
    aeon_state_t y_s = (aeon_state_t)(y_f * (float)AEON_SCALE);
#else
    aeon_state_t u_s = u_f;
    aeon_state_t y_s = y_f;
#endif

    aeon_update(&core, &u_s);
    float step_mse = aeon_rls_ud_step(&rls, &core, &y_s);
    ASSERT_TRUE(isfinite(step_mse) && step_mse >= 0.0f, "finite step MSE");

    if (t < 25) {
      mse_early += step_mse;
    } else if (t >= 2000 && t < 2400) {
      mse_late += step_mse;
    } else if (t >= 4500 && t < 5000) {
      mse_after_drift += step_mse;
    }
  }

  mse_early /= 25.0;
  mse_late /= 400.0;
  mse_after_drift /= 500.0;

  printf("  SPD OK | MSE early(0..24)=%.5f -> late(2000..2399)=%.6f -> post-drift(4500..4999)=%.6f\n",
         mse_early, mse_late, mse_after_drift);

  ASSERT_TRUE(aeon_rls_ud_verify_spd(&rls),
              "P = U D U^T must remain strictly SPD after 5000 steps");
  ASSERT_TRUE(mse_late < mse_early * 0.10,
              "U-D RLS must converge sharply before drift");
  ASSERT_TRUE(mse_late < 0.005,
              "U-D RLS late MSE must be < 0.005");
  ASSERT_TRUE(mse_after_drift < 0.01,
              "U-D RLS must recover after concept drift at t=2500");
  printf("  [PASS]\n");
}

static void test_event_gate_c(void) {
  printf("Testing Neuromorphic Event Gate in C...\n");

  aeon_event_gate_t gate;
  ASSERT_TRUE(aeon_event_gate_init(&gate, 0.05f, 0.5f, 50) == 0,
              "event gate init");

  /* Señal cuasi-estacionaria con 3 ráfagas breves */
  for (int t = 0; t < 500; t++) {
    float val = 0.10f;
    if ((t >= 100 && t < 110) || (t >= 250 && t < 260) ||
        (t >= 400 && t < 410)) {
      val = 0.80f * sinf(0.5f * (float)t);
    } else {
      val += 0.005f * sinf(0.1f * (float)t); /* Ruido < epsilon */
    }
    (void)aeon_event_gate_should_wake(&gate, &val, 1);
  }

  float duty = aeon_event_gate_duty_cycle(&gate);
  float savings = aeon_event_gate_energy_savings(&gate, 50.0f, 0.05f);

  printf("  Steps=%u | Active=%u | Sleep=%u | Duty=%.1f%% | Energy Savings=%.1f%%\n",
         gate.total_steps, gate.active_steps, gate.sleep_steps, duty * 100.0f,
         savings * 100.0f);

  ASSERT_TRUE(duty < 0.20f, "Duty cycle on sparse burst signal must be < 20%");
  ASSERT_TRUE(savings > 0.80f, "Energy savings must exceed 80%");
  printf("  [PASS]\n");
}

int main(void) {
  printf("=== Proyecto Eón C99 Roadmap Verification (Phase 13.3 & 14) ===\n");
  test_bfp_tanh_q14_accuracy();
  test_bfp_q14_vs_q88_precision();
  test_c_ud_rls_long_horizon_spd();
  test_event_gate_c();
  printf("=== ALL C99 ROADMAP TESTS PASSED ===\n");
  return 0;
}
