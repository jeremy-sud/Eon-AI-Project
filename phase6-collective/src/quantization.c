#include "quantization.h"
#include <math.h>
#include <string.h>

float compute_optimal_1bit_scale(const float *weights, int count) {
  if (!weights || count <= 0)
    return 0.0f;

  double abs_sum = 0.0;
  for (int i = 0; i < count; i++) {
    abs_sum += fabs((double)weights[i]);
  }
  return (float)(abs_sum / (double)count);
}

int quantize_1bit(const float *weights, int count, uint8_t *output) {
  if (!weights || !output || count <= 0)
    return 0;

  int bytes = (count + 7) / 8;
  memset(output, 0, (size_t)bytes);

  for (int i = 0; i < count; i++) {
    if (weights[i] >= 0.0f) {
      output[i / 8] |= (uint8_t)(1u << (i % 8));
    }
  }
  return bytes;
}

void dequantize_1bit(const uint8_t *input, int count, float *weights,
                     float scale) {
  if (!input || !weights || count <= 0)
    return;

  for (int i = 0; i < count; i++) {
    int byte_idx = i / 8;
    int bit_idx = i % 8;
    weights[i] = (input[byte_idx] & (1u << bit_idx)) ? scale : -scale;
  }
}

int quantize_1bit_msb(const float *weights, int count, uint8_t *output) {
  if (!weights || !output || count <= 0)
    return 0;

  int bytes = (count + 7) / 8;
  memset(output, 0, (size_t)bytes);

  for (int i = 0; i < count; i++) {
    if (weights[i] >= 0.0f) {
      int byte_idx = i / 8;
      int bit_idx = 7 - (i % 8);
      output[byte_idx] |= (uint8_t)(1u << bit_idx);
    }
  }
  return bytes;
}

void dequantize_1bit_msb(const uint8_t *input, int count, float *weights,
                         float scale) {
  if (!input || !weights || count <= 0)
    return;

  for (int i = 0; i < count; i++) {
    int byte_idx = i / 8;
    int bit_idx = 7 - (i % 8);
    weights[i] = (input[byte_idx] & (1u << bit_idx)) ? scale : -scale;
  }
}
