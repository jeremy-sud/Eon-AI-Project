#ifndef QUANTIZATION_H
#define QUANTIZATION_H

#include <stddef.h>
#include <stdint.h>

/**
 * @brief Calcula la escala óptima en sentido L2/MSE para cuantización binaria 1-bit:
 *        alpha* = argmin_alpha ||w - alpha * sign(w)||_2^2 = (1 / N) * sum(|w_i|).
 *
 * @param weights Array de pesos flotantes.
 * @param count Número de pesos.
 * @return Escala óptima alpha* (>= 0.0f).
 */
float compute_optimal_1bit_scale(const float *weights, int count);

/**
 * @brief Compress float array to 1-bit per element (LSB-first packed, legacy).
 *
 * @param weights Input array of floats.
 * @param count Number of weights.
 * @param output Output buffer (must be at least ceil(count/8) bytes).
 * @return Number of bytes written.
 */
int quantize_1bit(const float *weights, int count, uint8_t *output);

/**
 * @brief Decompress 1-bit packed array to floats (LSB-first, legacy).
 *
 * @param input Input buffer (1-bit packed).
 * @param count Number of weights to unpack.
 * @param weights Output array of floats.
 * @param scale Magnitude to assign (e.g., alpha* -> +alpha* / -alpha*).
 */
void dequantize_1bit(const uint8_t *input, int count, float *weights,
                     float scale);

/**
 * @brief Compress float array to 1-bit per element (MSB-first packed).
 *        Compatible bit-a-bit con `phase6-collective/protocol_1bit.py`.
 *
 * @param weights Input array of floats.
 * @param count Number of weights.
 * @param output Output buffer (must be at least ceil(count/8) bytes).
 * @return Number of bytes written.
 */
int quantize_1bit_msb(const float *weights, int count, uint8_t *output);

/**
 * @brief Decompress MSB-first 1-bit packed array to floats.
 *        Compatible bit-a-bit con `phase6-collective/protocol_1bit.py`.
 */
void dequantize_1bit_msb(const uint8_t *input, int count, float *weights,
                         float scale);

#endif
