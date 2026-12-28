/**
 * @file mock_mqtt.c
 * @brief Simulates canonical 14-byte Eon 1-Bit Weight Exchange MQTT packet
 *        generation aligned with `phase6-collective/protocol_1bit.py`.
 */

#include "quantization.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

/* Canonical 14-byte Big-Endian Header (matches protocol_1bit.py):
 *   [0..2]  : "EON"
 *   [3]     : ptype (1=SYNC)
 *   [4..7]  : uint32 seed (BE)
 *   [8..9]  : uint16 count (BE)
 *   [10..13]: float32 optimal scale alpha* (BE IEEE-754)
 */
#define HEADER_SIZE 14
#define PACKET_TYPE_SYNC 0x01
#define SEED 0xDEADBEEFu

static void write_be32(uint8_t *dst, uint32_t v) {
  dst[0] = (uint8_t)((v >> 24) & 0xFFu);
  dst[1] = (uint8_t)((v >> 16) & 0xFFu);
  dst[2] = (uint8_t)((v >> 8) & 0xFFu);
  dst[3] = (uint8_t)(v & 0xFFu);
}

static void write_be16(uint8_t *dst, uint16_t v) {
  dst[0] = (uint8_t)((v >> 8) & 0xFFu);
  dst[1] = (uint8_t)(v & 0xFFu);
}

static void write_be_f32(uint8_t *dst, float f) {
  uint32_t bits = 0;
  memcpy(&bits, &f, sizeof(bits));
  write_be32(dst, bits);
}

static uint32_t read_be32(const uint8_t *src) {
  return ((uint32_t)src[0] << 24) | ((uint32_t)src[1] << 16) |
         ((uint32_t)src[2] << 8) | (uint32_t)src[3];
}

static float read_be_f32(const uint8_t *src) {
  uint32_t bits = read_be32(src);
  float f = 0.0f;
  memcpy(&f, &bits, sizeof(f));
  return f;
}

static void mock_mqtt_publish(const char *topic, const uint8_t *payload,
                              size_t len) {
  printf("[MQTT] Publish to '%s' (%zu bytes):\n", topic, len);
  printf("       Header: %c%c%c Type:0x%02X Seed:0x%08X Scale:%.4f\n",
         payload[0], payload[1], payload[2], payload[3],
         read_be32(payload + 4), read_be_f32(payload + 10));

  printf("       Data (hex): ");
  size_t limit = len > 20 ? 20 : len;
  for (size_t i = 0; i < limit; i++) {
    printf("%02X ", payload[i]);
  }
  printf("...\n");
}

int main(void) {
  printf("Eon 1-Bit Weight Exchange Simulation (Canonical 14B MSB Protocol)\n");

  const int n_weights = 100;
  float weights[100];
  srand(42);

  printf("Generated %d weights (Float32): %zu bytes\n", n_weights,
         (size_t)n_weights * sizeof(float));

  for (int i = 0; i < n_weights; i++) {
    weights[i] = ((float)rand() / (float)RAND_MAX) - 0.5f;
  }

  /* Escala óptima L2/MSE: alpha* = mean(|w_i|) */
  float optimal_scale = compute_optimal_1bit_scale(weights, n_weights);

  size_t payload_size = (size_t)((n_weights + 7) / 8);
  size_t packet_size = HEADER_SIZE + payload_size;

  uint8_t *packet = malloc(packet_size);
  if (!packet) {
    fprintf(stderr, "Allocation failed\n");
    return 1;
  }

  packet[0] = 'E';
  packet[1] = 'O';
  packet[2] = 'N';
  packet[3] = PACKET_TYPE_SYNC;
  write_be32(packet + 4, SEED);
  write_be16(packet + 8, (uint16_t)n_weights);
  write_be_f32(packet + 10, optimal_scale);

  int bytes_written = quantize_1bit_msb(weights, n_weights, packet + HEADER_SIZE);

  printf("Optimal 1-bit scale alpha*: %.6f\n", optimal_scale);
  printf("Compressed Payload: %d bytes\n", bytes_written);
  printf("Total Packet: %zu bytes (Compression Ratio: %.2fx)\n", packet_size,
         (float)(n_weights * (int)sizeof(float)) / (float)packet_size);

  mock_mqtt_publish("eon/hive/update", packet, packet_size);

  printf("\n[Receiver] Decompressing...\n");
  float recovered[100];
  float rx_scale = read_be_f32(packet + 10);
  dequantize_1bit_msb(packet + HEADER_SIZE, n_weights, recovered, rx_scale);

  int matching_signs = 0;
  double mse = 0.0;
  for (int i = 0; i < n_weights; i++) {
    if ((weights[i] >= 0.0f && recovered[i] > 0.0f) ||
        (weights[i] < 0.0f && recovered[i] < 0.0f)) {
      matching_signs++;
    }
    double diff = (double)weights[i] - (double)recovered[i];
    mse += diff * diff;
  }
  mse /= (double)n_weights;

  printf("Sign Consistency: %d / %d (%.1f%%) | Reconstruction MSE: %.6f\n",
         matching_signs, n_weights,
         (float)matching_signs * 100.0f / (float)n_weights, mse);

  /* Verificación Delta-RLE (Roadmap 15.1): simular 3% de deriva en signos */
  float drifted[100];
  memcpy(drifted, weights, sizeof(weights));
  drifted[5] = -drifted[5];
  drifted[42] = -drifted[42];
  drifted[91] = -drifted[91];

  uint8_t new_packed[16];
  uint8_t delta_buf[32];
  uint8_t recon_packed[16];
  quantize_1bit_msb(drifted, n_weights, new_packed);
  int delta_len = encode_delta_rle_1bit(packet + HEADER_SIZE, new_packed,
                                        n_weights, delta_buf, sizeof(delta_buf));
  if (delta_len <= 0 ||
      decode_delta_rle_1bit(packet + HEADER_SIZE, delta_buf, (size_t)delta_len,
                            n_weights, recon_packed) != 0 ||
      memcmp(new_packed, recon_packed, payload_size) != 0) {
    fprintf(stderr, "FAIL: Delta-RLE C round-trip mismatch\n");
    free(packet);
    return 1;
  }
  printf("\n[Delta-RLE] 3 flips / %d weights -> payload=%d bytes (vs %zu bytes "
         "full 1-bit) [PASS]\n",
         n_weights, delta_len, payload_size);

  free(packet);
  return 0;
}
