/**
 * @file find_seed.c
 * @brief Búsqueda determinista de semillas óptimas para libAeon con validación
 *        de radio espectral (ESP) y error MSE en predicción senoidal.
 */

#include "libAeon.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

static void generate_data(aeon_state_t *data, int n_samples) {
  for (int i = 0; i < n_samples; i++) {
    float val = sinf((float)i * 0.1f);
#if AEON_USE_FIXED_POINT
    data[i] = (aeon_state_t)roundf(val * (float)AEON_SCALE);
#else
    data[i] = val;
#endif
  }
}

int main(int argc, char **argv) {
  const float target_mse = (argc > 1) ? (float)atof(argv[1]) : 0.005f;
  const int max_seeds = (argc > 2) ? atoi(argv[2]) : 500;
  const int N_SAMPLES = 300;
  aeon_state_t inputs[300];
  aeon_state_t targets[300];
  generate_data(inputs, N_SAMPLES);

  for (int i = 0; i < N_SAMPLES - 1; i++)
    targets[i] = inputs[i + 1];
  targets[N_SAMPLES - 1] = inputs[0];

  aeon_core_t core;
  int best_seed = -1;
  float best_mse = 1e9f;
  float best_rho = 0.0f;

  printf("Searching %d seeds for MSE < %.5f (Reservoir N=%d, FixedPoint=%d)...\n",
         max_seeds, target_mse, AEON_RESERVOIR_SIZE, AEON_USE_FIXED_POINT);

  for (int seed = 1; seed <= max_seeds; seed++) {
    aeon_birth(&core, (uint32_t)seed);
    float rho = aeon_spectral_radius(&core);
    float mse = aeon_train(&core, inputs, targets, N_SAMPLES, 50);

    if (mse >= 0.0f && mse < best_mse) {
      best_mse = mse;
      best_seed = seed;
      best_rho = rho;
    }

    if (mse >= 0.0f && mse < target_mse) {
      printf("\nFOUND! Seed: %d | MSE: %.6f | rho(W): %.4f\n", seed, mse, rho);
      return 0;
    }
    if (seed % 100 == 0) {
      printf(".");
      fflush(stdout);
    }
  }

  printf("\nBest seed in [1..%d]: Seed=%d | MSE=%.6f | rho(W)=%.4f\n",
         max_seeds, best_seed, best_mse, best_rho);
  return 0;
}
