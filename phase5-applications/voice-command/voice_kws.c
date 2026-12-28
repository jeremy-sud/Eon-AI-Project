/**
 * Eón Voice - Keyword Spotting
 * Target: Cortex-M4 (e.g., STM32F4, nRF52)
 * Memory: < 4KB
 *
 * Logic available:
 * 1. Read 4 floats (Spectral Bands).
 * 2. Update Reservoir.
 * 3. Train on first N samples (Supervised Learning Simulation).
 * 4. Predict probability of Keyword.
 */

#include "../../phase2-core/libAeon/libAeon.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Compilar con -DAEON_INPUT_SIZE=4 */

#define TRAIN_SAMPLES 1000
#define THRESHOLD 0.7f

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

int main(void) {
  aeon_core_t core;
  aeon_birth(&core, 123);

  aeon_state_t *inputs = malloc(TRAIN_SAMPLES * 4 * sizeof(aeon_state_t));
  aeon_state_t *targets = malloc(TRAIN_SAMPLES * 1 * sizeof(aeon_state_t));
  if (inputs == NULL || targets == NULL) {
    fprintf(stderr, "Allocation failure.\n");
    free(inputs);
    free(targets);
    return 1;
  }

  float b1, b2, b3, b4;
  int target_in;
  char line[256];

  int sample_idx = 0;
  int test_mode = 0;

  /* Skip header if present */
  if (fgets(line, sizeof(line), stdin) == NULL) {
    free(inputs);
    free(targets);
    return 0;
  }

  printf("EON VOICE KWS STARTED\n");
  printf("Status: RECORDING/TRAINING (%d samples)...\n", TRAIN_SAMPLES);

  while (fgets(line, sizeof(line), stdin)) {
    if (sscanf(line, "%f,%f,%f,%f,%d", &b1, &b2, &b3, &b4, &target_in) != 5)
      continue;

    aeon_state_t in_vec[4];
    in_vec[0] = aeon_float_to_state(b1);
    in_vec[1] = aeon_float_to_state(b2);
    in_vec[2] = aeon_float_to_state(b3);
    in_vec[3] = aeon_float_to_state(b4);

    aeon_state_t tgt_val = aeon_float_to_state((float)target_in);

    if (!test_mode) {
      memcpy(&inputs[sample_idx * 4], in_vec, 4 * sizeof(aeon_state_t));
      targets[sample_idx] = tgt_val;
      sample_idx++;

      if (sample_idx >= TRAIN_SAMPLES) {
        printf("Status: TRAINING... ");
        float mse = aeon_train(&core, inputs, targets, TRAIN_SAMPLES, 50);
        printf("DONE (MSE=%.5f).\nStatus: LISTENING...\n", mse);
        test_mode = 1;

        free(inputs);
        free(targets);
        inputs = NULL;
        targets = NULL;
      }
    } else {
      aeon_update(&core, in_vec);

      aeon_state_t out[1];
      aeon_predict(&core, out);

      float prob = aeon_state_to_float(out[0]);

      if (prob > THRESHOLD) {
        printf("DETECTED: EON (Conf: %.2f) at sample %d\n", prob, sample_idx);
      }
      sample_idx++;
    }
  }

  free(inputs);
  free(targets);
  return 0;
}
