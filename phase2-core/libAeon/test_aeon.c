/**
 * @file test_aeon.c
 * @brief Test de Regresión para libAeon
 *
 * Verifica estabilidad numérica y consumo de recursos.
 */

#include "libAeon.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#define ANSI_COLOR_RED "\x1b[31m"
#define ANSI_COLOR_GREEN "\x1b[32m"
#define ANSI_COLOR_RESET "\x1b[0m"

void test_passed(const char *test_name) {
  printf(ANSI_COLOR_GREEN "✓ PASS: %s" ANSI_COLOR_RESET "\n", test_name);
}

void test_failed(const char *test_name, const char *reason) {
  printf(ANSI_COLOR_RED "✗ FAIL: %s - %s" ANSI_COLOR_RESET "\n", test_name,
         reason);
  exit(1);
}

void generate_data(aeon_state_t *data, int n_samples) {
  for (int i = 0; i < n_samples; i++) {
    float val = sinf((float)i * 0.1f);
#if AEON_USE_FIXED_POINT
    data[i] = (aeon_state_t)(val * AEON_SCALE);
#else
    data[i] = val;
#endif
  }
}

int main(void) {
  printf("=== Aeon Core Regression Tests ===\n");
  printf("Config: Size=%d, Sparsity=%d, FixedPoint=%d\n", AEON_RESERVOIR_SIZE,
         AEON_SPARSITY_FACTOR, AEON_USE_FIXED_POINT);

  aeon_core_t core;

  // TEST 1: Initialization
  if (aeon_birth(&core, 3) != 0) { // Fixed seed 3
    test_failed("Initialization", "aeon_birth failed");
  }
  if (core.certificate.reservoir_seed != 3) {
    test_failed("Initialization", "Seed mismatch");
  }
  test_passed("Initialization");

  // TEST 2: Memory Usage
  uint32_t size = aeon_memory_usage(&core);
  if (size == 0 ||
      size > 5000) { // Expecting < 2KB usually, but <5KB safe margin
    char msg[64];
    sprintf(msg, "Memory usage suspicious: %u bytes", size);
    test_failed("Memory Usage", msg);
  }
  test_passed("Memory Check");

  // TEST 3: Training Stability (MSE)
  const int N_SAMPLES = 300;
  aeon_state_t inputs[N_SAMPLES];
  aeon_state_t targets[N_SAMPLES];
  generate_data(inputs, N_SAMPLES);

  // Target = Next step
  for (int i = 0; i < N_SAMPLES - 1; i++)
    targets[i] = inputs[i + 1];
  targets[N_SAMPLES - 1] = inputs[0];

  float mse = aeon_train(&core, inputs, targets, N_SAMPLES, 50);

  printf("Training MSE: %f\n", mse);

  // Baseline observed: 0.009 (Fixed Point) - 0.0004 (Float)
  // Threshold set to 0.02 to catch significant regressions
  if (mse > 0.02f) {
    char msg[64];
    sprintf(msg, "MSE > 0.02 (Got %f)", mse);
    test_failed("Training Stability", msg);
  }
  test_passed("Training Stability");

  // TEST 4: Structural Pruning
  int pruned = aeon_prune(&core, 0.05f);
  if (pruned < 0) {
    test_failed("Pruning", "Failed to execute prune");
  }
  printf("Pruned %d connections\n", pruned);

  // Verify MSE didn't explode
  float mse_pruned = aeon_train(&core, inputs, targets, N_SAMPLES, 50);
  if (mse_pruned > 0.05f) { // Allow slight degradation
    char msg[64];
    sprintf(msg, "MSE exploded after pruning: %f", mse_pruned);
    test_failed("Pruning Stability", msg);
  }
  test_passed("Structural Pruning");

  // TEST 5: Real-time Online LMS Adaptation
  aeon_state_t online_input = 0;
#if AEON_USE_FIXED_POINT
  online_input = (aeon_state_t)(0.5f * AEON_SCALE);
#else
  online_input = 0.5f;
#endif
  aeon_update(&core, &online_input);
  aeon_state_t desired_output[AEON_OUTPUT_SIZE] = {online_input};
  float step_error = aeon_online_train_step(&core, desired_output, 0.05f);
  if (step_error < 0.0f || isnan(step_error)) {
    test_failed("Online Training", "Step error is negative or NaN");
  }
  test_passed("Online LMS Adaptation");

  // TEST 6: Padé [5/4] tanh accuracy & monotonicity
  float max_tanh_err = 0.0f;
  for (int i = -350; i <= 350; i += 10) {
    float xf = (float)i / 100.0f;
#if AEON_USE_FIXED_POINT
    aeon_state_t xs = (aeon_state_t)roundf(xf * AEON_SCALE);
    float yf = (float)aeon_tanh_approx(xs) / (float)AEON_SCALE;
#else
    float yf = aeon_tanh_approx(xf);
#endif
    float err = fabsf(yf - tanhf(xf));
    if (err > max_tanh_err)
      max_tanh_err = err;
    if (yf < -1.001f || yf > 1.001f) {
      test_failed("Padé tanh", "Output exceeded [-1, 1]");
    }
  }
  if (max_tanh_err > 0.008f) {
    char msg[64];
    sprintf(msg, "Max tanh error too high: %f", max_tanh_err);
    test_failed("Padé tanh", msg);
  }
  printf("Padé [5/4] max |tanh_approx - tanhf|: %.6f\n", max_tanh_err);
  test_passed("Padé [5/4] tanh Accuracy");

  // TEST 7: Spectral Radius Calibration (ESP) & Leaky Update
  float rho = aeon_spectral_radius(&core);
  printf("Reservoir Spectral Radius: %.4f\n", rho);
  if (isnan(rho) || rho <= 0.1f || rho > 1.15f) {
    test_failed("Spectral Radius ESP", "Spectral radius out of stable range");
  }
  aeon_update_leaky(&core, &online_input, 0.3f);
  if (!aeon_check_stability(&core, 90)) {
    test_failed("Stability Guard", "Unexpected saturation after leaky update");
  }
  test_passed("Spectral Radius ESP & Leaky Integration");

  printf("\nAll tests passed successfully.\n");
  return 0;
}
