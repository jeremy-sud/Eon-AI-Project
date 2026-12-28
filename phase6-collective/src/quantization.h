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

/* ============================================================
 * COMPRESIÓN DELTA-RLE SOBRE MÁSCARA XOR 1-BIT (ROADMAP 15.1)
 * ============================================================ */

#define EON_DELTA_MODE_RAW 0x00u
#define EON_DELTA_MODE_RLE 0x01u

/**
 * @brief Codifica el delta XOR + RLE (LEB128 gaps) entre dos buffers 1-bit MSB-first.
 *        Selecciona automáticamente RAW (0x00) si RLE no ahorra espacio.
 *        Compatible bit-a-bit con `encode_delta_rle_payload()` en Python.
 *
 * @param prev_packed Buffer 1-bit previo (ceil(count/8) bytes).
 * @param new_packed Buffer 1-bit nuevo (ceil(count/8) bytes).
 * @param count Número total de pesos.
 * @param out_buf Buffer de salida para el payload delta.
 * @param out_capacity Capacidad en bytes de out_buf (mínimo ceil(count/8) + 1).
 * @return Número de bytes escritos, o -1 en caso de error / capacidad insuficiente.
 */
int encode_delta_rle_1bit(const uint8_t *prev_packed, const uint8_t *new_packed,
                          int count, uint8_t *out_buf, size_t out_capacity);

/**
 * @brief Decodifica un payload delta RLE/RAW y reconstruye el buffer 1-bit MSB-first.
 *        Compatible bit-a-bit con `decode_delta_rle_payload()` en Python.
 *
 * @param prev_packed Buffer 1-bit previo (ceil(count/8) bytes).
 * @param delta_buf Payload delta recibido.
 * @param delta_len Longitud en bytes de delta_buf.
 * @param count Número total de pesos.
 * @param out_packed Buffer de salida reconstruido (ceil(count/8) bytes).
 * @return 0 si éxito, -1 si el payload está corrupto o truncado.
 */
int decode_delta_rle_1bit(const uint8_t *prev_packed, const uint8_t *delta_buf,
                          size_t delta_len, int count, uint8_t *out_packed);

#endif
