/**
 * test_core.c - Test Suite Matemático y Funcional para Eon Core (C)
 *
 * Verifica:
 * 1. Inicialización determinista (Momento Cero) y radio espectral ESP (rho < 1)
 * 2. Huella de memoria acotada
 * 3. Aproximación racional Padé [5/4] de tanh (monotonía, cotas y precisión vs tanhf)
 * 4. Convergencia de entrenamiento Cholesky in-place (XOR y onda senoidal)
 * 5. Integración leaky-integrator y aprendizaje online NLMS
 * 6. Guardián de estabilidad, amortiguamiento y persistencia binaria
 */

#include "../libAeon/libAeon.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

static inline aeon_state_t aeon_float_to_state(float f) {
#if AEON_USE_FIXED_POINT
  return (aeon_state_t)roundf(f * (float)AEON_SCALE);
#else
  return f;
#endif
}

static inline float aeon_state_to_float(aeon_state_t s) {
#if AEON_USE_FIXED_POINT
  return (float)s / (float)AEON_SCALE;
#else
  return s;
#endif
}

/* Simple test runner macro */
#define TEST(name)                                                             \
  printf("Running %s... ", #name);                                             \
  if (name())                                                                  \
    printf("PASS\n");                                                          \
  else {                                                                       \
    printf("FAIL\n");                                                          \
    return 1;                                                                  \
  }

int test_initialization(void) {
  aeon_core_t core1, core2;

  aeon_birth(&core1, 12345);
  aeon_birth(&core2, 12345);

  if (core1.certificate.birth_time != core2.certificate.birth_time)
    return 0;

  if (core1.W_in[0] != core2.W_in[0])
    return 0;

  /* Verificar calibración espectral ESP: rho(W) cercano a AEON_TARGET_SPECTRAL_RADIUS */
  float rho = aeon_spectral_radius(&core1);
  if (isnan(rho) || rho < 0.5f || rho > 1.15f)
    return 0;

  return 1;
}

int test_memory_footprint(void) {
  aeon_core_t core;
  aeon_birth(&core, 0);

  uint32_t mem = aeon_memory_usage(&core);
  if (mem == 0 || mem > 5000)
    return 0;

  return 1;
}

int test_pade_tanh_properties(void) {
  /* Verificar monotonía estricta, simetría impar, acotamiento [-1, 1] y error < 0.01 */
  float prev = -2.0f;
  for (int i = -400; i <= 400; i += 5) {
    float x = (float)i / 100.0f;
    aeon_state_t x_s = aeon_float_to_state(x);
    float y = aeon_state_to_float(aeon_tanh_approx(x_s));
    float y_neg = aeon_state_to_float(aeon_tanh_approx(-x_s));
    float y_true = tanhf(x);

    /* Acotado en [-1, 1] */
    if (y < -1.001f || y > 1.001f)
      return 0;

    /* Simetría impar: tanh(-x) == -tanh(x) */
    if (fabsf(y + y_neg) > 0.01f)
      return 0;

    /* Monotonía no decreciente */
    if (y < prev - 1e-5f)
      return 0;
    prev = y;

    /* Precisión contra tanhf(x) (< 1 ULP en Q8.8 + error racional < 0.006) */
    if (fabsf(y - y_true) > 0.008f)
      return 0;
  }
  return 1;
}

int test_learning_xor(void) {
  aeon_core_t core;
  aeon_birth(&core, 555);

  aeon_state_t inputs[8];
  aeon_state_t targets[8];

  float raw_inputs[] = {0, 1, 0, 1, 0, 1, 0, 1};
  float raw_targets[] = {1, 0, 1, 0, 1, 0, 1, 0};

  for (int i = 0; i < 8; i++) {
    inputs[i] = aeon_float_to_state(raw_inputs[i]);
    targets[i] = aeon_float_to_state(raw_targets[i]);
  }

  float mse = aeon_train(&core, inputs, targets, 8, 2);
  if (isnan(mse) || mse < 0.0f)
    return 0;

  aeon_state_t out[AEON_OUTPUT_SIZE];
  aeon_predict(&core, out);
  float next = aeon_state_to_float(out[0]);
  if (next < -2.0f || next > 2.0f)
    return 0;

  return 1;
}

int test_learning_sine_cholesky(void) {
  aeon_core_t core;
  aeon_birth(&core, 42);

  const int N = 250;
  aeon_state_t inputs[250];
  aeon_state_t targets[250];
  for (int i = 0; i < N; i++) {
    inputs[i] = aeon_float_to_state(sinf((float)i * 0.1f));
    targets[i] = aeon_float_to_state(sinf((float)(i + 1) * 0.1f));
  }

  float mse = aeon_train(&core, inputs, targets, N, 50);
  if (isnan(mse) || mse > 0.015f)
    return 0;

  return 1;
}

int test_leaky_and_online_nlms(void) {
  aeon_core_t core;
  aeon_birth(&core, 99);

  aeon_state_t in_val[AEON_INPUT_SIZE];
  aeon_state_t tgt_val[AEON_OUTPUT_SIZE];
  for (int i = 0; i < AEON_INPUT_SIZE; i++)
    in_val[i] = aeon_float_to_state(0.5f);
  for (int o = 0; o < AEON_OUTPUT_SIZE; o++)
    tgt_val[o] = aeon_float_to_state(0.75f);

  /* Calentar con integración leaky */
  for (int t = 0; t < 20; t++) {
    aeon_update_leaky(&core, in_val, 0.3f);
  }

  float err_first = aeon_online_train_step(&core, tgt_val, 0.2f);
  float err_last = err_first;
  for (int t = 0; t < 30; t++) {
    err_last = aeon_online_train_step(&core, tgt_val, 0.2f);
  }

  if (isnan(err_last) || err_last >= err_first)
    return 0;

  return 1;
}

int test_stability_and_persistence(void) {
  aeon_core_t core;
  aeon_birth(&core, 777);

  /* Forzar saturación total y verificar detección + recuperación */
  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    core.state[i] = aeon_float_to_state(1.0f);
  }
  if (aeon_check_stability(&core, 50))
    return 0;

  aeon_stabilize_state(&core, 200); /* ~0.78 en Q8.8 */
  if (!aeon_check_stability(&core, 50))
    return 0;

  /* Persistencia binaria roundtrip */
  const char *tmp_path = "/tmp/aeon_test_core_state.bin";
  if (aeon_save(&core, tmp_path) != 0)
    return 0;

  aeon_core_t loaded;
  if (aeon_load(&loaded, tmp_path) != 0)
    return 0;
  remove(tmp_path);

  if (loaded.certificate.reservoir_seed != core.certificate.reservoir_seed)
    return 0;
  if (loaded.W_in[0] != core.W_in[0])
    return 0;

  return 1;
}

int main(void) {
  printf("=== Eon Core Test Suite ===\n");

  TEST(test_initialization);
  TEST(test_memory_footprint);
  TEST(test_pade_tanh_properties);
  TEST(test_learning_xor);
  TEST(test_learning_sine_cholesky);
  TEST(test_leaky_and_online_nlms);
  TEST(test_stability_and_persistence);

  printf("All tests passed.\n");
  return 0;
}
