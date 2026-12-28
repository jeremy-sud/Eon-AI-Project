/**
 * Aeon.cpp - Implementación de librería Arduino (v2.5)
 *
 * Mejoras matemáticas:
 * - PRNG Xorshift32 alineado con libAeon C y Python
 * - Activación racional Padé [5/4] en Q8.8 (error < 0.5 ULP, sin saltos discontinuos)
 * - Acumulación completa int32_t con redondeo simétrico único (elimina sesgo -0.5 ULP)
 * - Escala consistente Q1.6 (>> 6) en _W_out y predict() (corrige atenuación 4x)
 * - Factorización de Cholesky in-place en train() + adaptación online NLMS
 * - Corrección del cálculo de MSE con washout completo y de memoryUsage()
 *
 * (c) 2024-2026 SenseLab - Build with Sense
 */

#include "Aeon.h"
#include <math.h>

// Factores de escala de punto fijo
#define SCALE 256
#define SCALE_BITS 8
// _W_in y _sparse_weight usan int8_t en Q0.7 (128 = 1.0)
#define W_IN_BITS 7
// _W_out usa int8_t en Q1.6 (64 = 1.0, rango [-2.0, +1.984])
#define W_OUT_SCALE 64
#define W_OUT_BITS 6

static inline int16_t round_shift(int32_t acc, uint8_t bits) {
  int32_t half = 1L << (bits - 1);
  if (acc >= 0) {
    return (int16_t)((acc + half) >> bits);
  }
  return (int16_t)(-(((-acc) + half) >> bits));
}

Aeon::Aeon(uint8_t reservoirSize) {
  _size = min(reservoirSize, (uint8_t)AEON_MAX_RESERVOIR);
  _trained = false;
  _sparse_count = 0;
  _rng = 1337UL;
}

void Aeon::begin(uint32_t seed) {
  // Inicializar RNG Xorshift32 (no puede ser 0)
  _rng = (seed == 0) ? (uint32_t)millis() : seed;
  if (_rng == 0) {
    _rng = 0x9E3779B9UL;
  }

  reset();

  // Inicializar W_in (Q0.7 en [-127, 127])
  for (uint8_t i = 0; i < _size; i++) {
    _W_in[i] = (int8_t)(((int32_t)(_random() % 255)) - 127);
    _W_out[i] = 0;
  }

  // Inicializar reservoir escaso con escalado de Girko para asegurar ESP (rho <= 0.9)
  _sparse_count = 0;
  uint16_t target = ((uint16_t)_size * _size) / AEON_SPARSITY;
  uint16_t max_sparse = sizeof(_sparse_from);
  float avg_degree = (float)target / (float)(_size > 0 ? _size : 1);
  // Para pesos uniformes [-1, 1], sigma = 1/sqrt(3); rho ≈ sqrt(avg_degree / 3)
  float weight_scale = (avg_degree > 0.0f)
                           ? (0.90f / sqrtf(avg_degree / 3.0f))
                           : 0.90f;
  if (weight_scale > 1.0f) {
    weight_scale = 1.0f;
  }

  for (uint16_t i = 0; i < target && _sparse_count < max_sparse; i++) {
    uint8_t from = _random() % _size;
    uint8_t to = _random() % _size;
    float w_f = ((((float)(_random() % 2001)) / 1000.0f) - 1.0f) * weight_scale;
    int32_t w_q = (int32_t)roundf(w_f * 127.0f);
    w_q = constrain(w_q, -127, 127);

    _sparse_from[_sparse_count] = from;
    _sparse_to[_sparse_count] = to;
    _sparse_weight[_sparse_count] = (int8_t)w_q;
    _sparse_count++;
  }

  _trained = false;
}

uint32_t Aeon::_random() {
  uint32_t x = _rng;
  if (x == 0) {
    x = 0x9E3779B9UL;
  }
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  _rng = x;
  return x;
}

int16_t Aeon::_tanh_approx(int16_t x) {
  // Padé [5/4] racional en Q8.8: exacto a <= 0.5 ULP en todo R, monótono en [-1, 1]
  const int16_t sat_limit = (SCALE * 7) / 2; // 3.5 en Q8.8 = 896
  if (x >= sat_limit)
    return SCALE;
  if (x <= -sat_limit)
    return -SCALE;

  int64_t xq = (int64_t)x;
  int64_t u = xq * xq;
  const int64_t s2 = (int64_t)SCALE * (int64_t)SCALE;
  const int64_t s4 = s2 * s2;

  int64_t num = xq * (945LL * s4 + 105LL * s2 * u + u * u);
  int64_t den = 945LL * s4 + 420LL * s2 * u + 15LL * u * u;
  int64_t res = (num >= 0) ? ((num + (den >> 1)) / den)
                           : -(((-num) + (den >> 1)) / den);
  if (res > SCALE)
    return SCALE;
  if (res < -SCALE)
    return -SCALE;
  return (int16_t)res;
}

float Aeon::_toFloat(int16_t fixed) { return (float)fixed / (float)SCALE; }

int16_t Aeon::_toFixed(float f) {
  float scaled = f * (float)SCALE;
  scaled = constrain(scaled, -32767.0f, 32767.0f);
  return (int16_t)roundf(scaled);
}

void Aeon::update(float input) {
  int16_t input_fixed = _toFixed(input);
  int32_t acc[AEON_MAX_RESERVOIR];

  // Acumulación completa (Q0.7 * Q8.8 = Q8.15) con un solo redondeo final por neurona
  for (uint8_t i = 0; i < _size; i++) {
    acc[i] = (int32_t)_W_in[i] * (int32_t)input_fixed;
  }

  for (uint16_t k = 0; k < _sparse_count; k++) {
    uint8_t from = _sparse_from[k];
    uint8_t to = _sparse_to[k];
    acc[to] += (int32_t)_sparse_weight[k] * (int32_t)_state[from];
  }

  for (uint8_t i = 0; i < _size; i++) {
    int16_t pre = round_shift(acc[i], W_IN_BITS);
    _state[i] = _tanh_approx(pre);
  }
}

float Aeon::predict() {
  // _W_out está en Q1.6 y _state en Q8.8 -> producto en Q9.14; shift >> 6 da Q8.8 exacto
  int32_t acc = 0;
  for (uint8_t i = 0; i < _size; i++) {
    acc += (int32_t)_W_out[i] * (int32_t)_state[i];
  }
  return _toFloat(round_shift(acc, W_OUT_BITS));
}

float Aeon::onlineTrainStep(float target, float learningRate) {
  float pred = predict();
  float err = target - pred;

  float norm_sq = 0.0f;
  float x_f[AEON_MAX_RESERVOIR];
  for (uint8_t i = 0; i < _size; i++) {
    x_f[i] = _toFloat(_state[i]);
    norm_sq += x_f[i] * x_f[i];
  }

  float factor = (learningRate * err) / (norm_sq + 1e-4f);
  for (uint8_t i = 0; i < _size; i++) {
    float w = ((float)_W_out[i] / (float)W_OUT_SCALE) + factor * x_f[i];
    w = constrain(w, -1.98f, 1.98f);
    _W_out[i] = (int8_t)roundf(w * (float)W_OUT_SCALE);
  }

  _trained = true;
  return err * err;
}

float Aeon::train(float *inputs, float *targets, uint16_t n_samples,
                  uint8_t washout) {
  if (inputs == NULL || targets == NULL || n_samples <= washout)
    return -1.0f;

  uint16_t train_samples = n_samples - washout;

  // Factorización de Cholesky in-place para Ridge Regression (StS + lambda*I) w = StY
  float StS[AEON_MAX_RESERVOIR][AEON_MAX_RESERVOIR];
  float StY[AEON_MAX_RESERVOIR];
  const float ridge_lambda = 0.01f;

  for (uint8_t i = 0; i < _size; i++) {
    StY[i] = 0.0f;
    for (uint8_t j = 0; j < _size; j++) {
      StS[i][j] = (i == j) ? ridge_lambda : 0.0f;
    }
  }

  reset();
  for (uint16_t t = 0; t < n_samples; t++) {
    update(inputs[t]);
    if (t >= washout) {
      float y = targets[t];
      for (uint8_t i = 0; i < _size; i++) {
        float xi = _toFloat(_state[i]);
        StY[i] += xi * y;
        for (uint8_t j = i; j < _size; j++) {
          float prod = xi * _toFloat(_state[j]);
          StS[i][j] += prod;
          if (i != j)
            StS[j][i] += prod;
        }
      }
    }
  }

  // Cholesky in-place en el triángulo inferior de StS
  for (uint8_t j = 0; j < _size; j++) {
    float sum = 0.0f;
    for (uint8_t k = 0; k < j; k++) {
      sum += StS[j][k] * StS[j][k];
    }
    float d = StS[j][j] - sum;
    StS[j][j] = sqrtf(d > 1e-6f ? d : 1e-6f);

    for (uint8_t i = j + 1; i < _size; i++) {
      float off = 0.0f;
      for (uint8_t k = 0; k < j; k++) {
        off += StS[i][k] * StS[j][k];
      }
      StS[i][j] = (StS[i][j] - off) / StS[j][j];
    }
  }

  // Sustitución progresiva (L * z = StY) y regresiva (L^T * w = z)
  float z[AEON_MAX_RESERVOIR];
  float w[AEON_MAX_RESERVOIR];
  for (uint8_t i = 0; i < _size; i++) {
    float sum = 0.0f;
    for (uint8_t k = 0; k < i; k++) {
      sum += StS[i][k] * z[k];
    }
    z[i] = (StY[i] - sum) / StS[i][i];
  }
  for (int i = (int)_size - 1; i >= 0; i--) {
    float sum = 0.0f;
    for (uint8_t k = (uint8_t)(i + 1); k < _size; k++) {
      sum += StS[k][i] * w[k];
    }
    w[i] = (z[i] - sum) / StS[i][i];
    float clamped = constrain(w[i], -1.98f, 1.98f);
    _W_out[i] = (int8_t)roundf(clamped * (float)W_OUT_SCALE);
  }

  _trained = true;

  // Calcular MSE respetando el washout completo t = 0 .. n_samples - 1
  reset();
  float mse = 0.0f;
  for (uint16_t t = 0; t < n_samples; t++) {
    update(inputs[t]);
    if (t >= washout) {
      float pred = predict();
      float diff = pred - targets[t];
      mse += diff * diff;
    }
  }

  return mse / (float)train_samples;
}

void Aeon::reset() {
  for (uint8_t i = 0; i < _size; i++) {
    _state[i] = 0;
  }
}

uint16_t Aeon::memoryUsage() {
  // sizeof(Aeon) ya incluye todos los arrays estáticos de la instancia
  return (uint16_t)sizeof(Aeon);
}
