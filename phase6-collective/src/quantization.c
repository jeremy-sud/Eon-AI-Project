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

/* ============================================================
 * COMPRESIÓN DELTA-RLE SOBRE MÁSCARA XOR 1-BIT (ROADMAP 15.1)
 * ============================================================ */

static int write_varint(uint32_t value, uint8_t *buf, size_t pos,
                        size_t capacity) {
  do {
    if (pos >= capacity) {
      return -1;
    }
    uint8_t byte = (uint8_t)(value & 0x7Fu);
    value >>= 7;
    if (value != 0u) {
      byte |= 0x80u;
    }
    buf[pos++] = byte;
  } while (value != 0u);
  return (int)pos;
}

static int read_varint(const uint8_t *buf, size_t len, size_t *pos,
                       uint32_t *out_value) {
  uint32_t result = 0u;
  uint32_t shift = 0u;
  while (*pos < len) {
    uint8_t byte = buf[(*pos)++];
    result |= (uint32_t)(byte & 0x7Fu) << shift;
    if ((byte & 0x80u) == 0u) {
      *out_value = result;
      return 0;
    }
    shift += 7u;
    if (shift > 28u) {
      return -1;
    }
  }
  return -1;
}

int encode_delta_rle_1bit(const uint8_t *prev_packed, const uint8_t *new_packed,
                          int count, uint8_t *out_buf, size_t out_capacity) {
  if (!prev_packed || !new_packed || !out_buf || count <= 0) {
    return -1;
  }

  size_t expected_bytes = (size_t)((count + 7) / 8);
  size_t raw_size = 1u + expected_bytes;
  if (out_capacity < raw_size) {
    return -1;
  }

  /* Primera pasada: contar bits alterados */
  uint32_t flips = 0u;
  for (int i = 0; i < count; i++) {
    int byte_idx = i / 8;
    uint8_t mask = (uint8_t)(1u << (7 - (i % 8)));
    if ((prev_packed[byte_idx] ^ new_packed[byte_idx]) & mask) {
      flips++;
    }
  }

  /* Intentar codificación RLE; abortar hacia RAW si excede raw_size */
  size_t pos = 0u;
  out_buf[pos++] = EON_DELTA_MODE_RLE;
  int next = write_varint(flips, out_buf, pos, raw_size);
  if (next < 0) {
    out_buf[0] = EON_DELTA_MODE_RAW;
    memcpy(out_buf + 1, new_packed, expected_bytes);
    return (int)raw_size;
  }
  pos = (size_t)next;

  int prev_idx = -1;
  for (int i = 0; i < count; i++) {
    int byte_idx = i / 8;
    uint8_t mask = (uint8_t)(1u << (7 - (i % 8)));
    if ((prev_packed[byte_idx] ^ new_packed[byte_idx]) & mask) {
      uint32_t gap = (uint32_t)(i - prev_idx - 1);
      next = write_varint(gap, out_buf, pos, raw_size);
      if (next < 0) {
        out_buf[0] = EON_DELTA_MODE_RAW;
        memcpy(out_buf + 1, new_packed, expected_bytes);
        return (int)raw_size;
      }
      pos = (size_t)next;
      prev_idx = i;
    }
  }

  return (int)pos;
}

int decode_delta_rle_1bit(const uint8_t *prev_packed, const uint8_t *delta_buf,
                          size_t delta_len, int count, uint8_t *out_packed) {
  if (!prev_packed || !delta_buf || !out_packed || count <= 0 ||
      delta_len < 1u) {
    return -1;
  }

  size_t expected_bytes = (size_t)((count + 7) / 8);
  uint8_t mode = delta_buf[0];

  if (mode == EON_DELTA_MODE_RAW) {
    if (delta_len != 1u + expected_bytes) {
      return -1;
    }
    memcpy(out_packed, delta_buf + 1, expected_bytes);
    return 0;
  }

  if (mode != EON_DELTA_MODE_RLE) {
    return -1;
  }

  size_t pos = 1u;
  uint32_t flips = 0u;
  if (read_varint(delta_buf, delta_len, &pos, &flips) != 0) {
    return -1;
  }
  if ((int)flips > count) {
    return -1;
  }

  memcpy(out_packed, prev_packed, expected_bytes);
  int idx = -1;
  for (uint32_t f = 0u; f < flips; f++) {
    uint32_t gap = 0u;
    if (read_varint(delta_buf, delta_len, &pos, &gap) != 0) {
      return -1;
    }
    idx += (int)gap + 1;
    if (idx < 0 || idx >= count) {
      return -1;
    }
    int byte_idx = idx / 8;
    uint8_t mask = (uint8_t)(1u << (7 - (idx % 8)));
    out_packed[byte_idx] ^= mask;
  }

  if (pos != delta_len) {
    return -1;
  }
  return 0;
}
