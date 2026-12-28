/**
 * @file benchmark_energy.c
 * @brief Benchmark de latencia en host y estimación energética rigurosa por
 *        conteo de MACs para ARM Cortex-M4F @ 80 MHz (libAeon).
 */

#include "../libAeon.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#define N_CYCLES 100000

int main(void) {
  aeon_core_t core;
  if (aeon_birth(&core, 42) != 0) {
    fprintf(stderr, "Failed to initialize Eon core.\n");
    return 1;
  }

#if AEON_USE_FIXED_POINT
  aeon_state_t input[AEON_INPUT_SIZE];
  for (int i = 0; i < AEON_INPUT_SIZE; i++) {
    input[i] = (aeon_state_t)(0.5f * AEON_SCALE);
  }
#else
  aeon_state_t input[AEON_INPUT_SIZE];
  for (int i = 0; i < AEON_INPUT_SIZE; i++) {
    input[i] = 0.5f;
  }
#endif
  aeon_state_t output[AEON_OUTPUT_SIZE];

  printf("Benchmarking Eon Motor (N=%d, nnz=%u, FixedPoint=%d, %d cycles)...\n",
         AEON_RESERVOIR_SIZE, core.sparse_count, AEON_USE_FIXED_POINT, N_CYCLES);

  clock_t start = clock();
  for (int i = 0; i < N_CYCLES; i++) {
    aeon_update(&core, input);
    aeon_predict(&core, output);
    input[0] = output[0];
  }
  clock_t end = clock();

  double host_seconds = (double)(end - start) / (double)CLOCKS_PER_SEC;
  double host_us_per_cycle = (host_seconds * 1e6) / (double)N_CYCLES;

  /* Conteo analítico exacto de operaciones MAC por inferencia:
   *   W_in * u       : N * K MACs
   *   W_res * x      : sparse_count MACs
   *   Padé [5/4] tanh: ~12 ops * N
   *   W_out * x      : L * N MACs
   */
  uint32_t macs_inference = (uint32_t)(AEON_RESERVOIR_SIZE * AEON_INPUT_SIZE) +
                            (uint32_t)core.sparse_count +
                            (uint32_t)(AEON_OUTPUT_SIZE * AEON_RESERVOIR_SIZE);
  uint32_t ops_tanh = (uint32_t)(12 * AEON_RESERVOIR_SIZE);
  uint32_t total_cycles_m4 = macs_inference * 2u + ops_tanh; /* ~2 ciclos/MAC escalar */

  /* Modelo ARM Cortex-M4F @ 80 MHz, P_active = 50 mW (3.3V, ~15 mA):
   *   T_m4 (s) = total_cycles_m4 / 80e6
   *   E_m4 (uJ) = P_active (W) * T_m4 (s) * 1e6
   */
  const double m4_clock_hz = 80e6;
  const double m4_power_w = 0.050; /* 50 mW */
  double m4_time_s = (double)total_cycles_m4 / m4_clock_hz;
  double m4_time_us = m4_time_s * 1e6;
  double m4_energy_uj = m4_power_w * m4_time_s * 1e6;

  printf("Host Total Time: %.6f s (%.3f us/cycle)\n", host_seconds,
         host_us_per_cycle);
  printf("Memory Footprint: %u bytes (%.2f KB) | rho(W): %.4f\n",
         aeon_memory_usage(&core), (double)aeon_memory_usage(&core) / 1024.0,
         aeon_spectral_radius(&core));
  printf("Exact MACs/inference: %u (sparse nnz=%u) | Est. Cortex-M4 cycles: %u\n",
         macs_inference, core.sparse_count, total_cycles_m4);
  printf("Est. Cortex-M4F @ 80MHz Latency: %.2f us | Energy @ 50mW: %.4f uJ\n",
         m4_time_us, m4_energy_uj);

  return 0;
}
