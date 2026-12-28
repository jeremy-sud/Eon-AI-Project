/**
 * @file libAeon.c
 * @brief Proyecto Eón - Implementación del Núcleo ESN Ultraligero
 *
 * "La inteligencia no se crea, se descubre."
 */

#include "libAeon.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>  /* Para fabsf() */

/* ============================================================
 * FUNCIONES INTERNAS
 * ============================================================ */

/**
 * @brief Generador Xorshift32 - mejor calidad que LCG, mismo costo
 * Período: 2^32 - 1, distribución uniforme mejorada
 */
uint32_t aeon_random(uint32_t *state) {
  if (state == NULL) {
    return 0;  /* Seguridad: evitar dereferenciar NULL */
  }
  uint32_t x = *state;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  *state = x;
  return x;
}

#if AEON_USE_FIXED_POINT
/**
 * @brief Desplazamiento aritmético Q16.16 -> Q8.8 con redondeo simétrico al entero
 *        más cercano. Elimina el sesgo sistemático de -0.5 ULP del truncamiento
 *        hacia -infinito y evita desplazamiento a la derecha de enteros negativos
 *        (implementation-defined en C99).
 */
static inline aeon_state_t q88_round_shift(int64_t acc) {
  if (acc >= 0) {
    return (aeon_state_t)((acc + (AEON_SCALE >> 1)) >> AEON_SCALE_BITS);
  }
  return (aeon_state_t)(-(((-acc) + (AEON_SCALE >> 1)) >> AEON_SCALE_BITS));
}
#endif

/**
 * @brief Aproximación racional de Padé [5/4] de tanh(x) (fracción continua de Lambert):
 *
 *   tanh(x) ≈ x * (945 + 105*x^2 + x^4) / (945 + 420*x^2 + 15*x^4)
 *
 * Propiedades matemáticas garantizadas:
 * - Coincide con la serie de Maclaurin de tanh(x) hasta orden O(x^11).
 * - Estrictamente monótona creciente y acotada en [-1, 1] para todo x in R.
 * - Error máximo absoluto < 0.0018 en todo R (exacta a <= 0.5 ULP en Q8.8).
 * - Cero discontinuidades de salto y cero desbordamientos usando aritmética int64_t.
 */
aeon_state_t aeon_tanh_approx(aeon_state_t x) {
#if AEON_USE_FIXED_POINT
  /* Saturación suave en |x| >= 3.5 (tanh(3.5) = 0.9982 -> 256 en Q8.8) */
  const aeon_state_t sat_limit = (AEON_SCALE * 7) / 2; /* 896 */
  if (x >= sat_limit)
    return AEON_SCALE;
  if (x <= -sat_limit)
    return -AEON_SCALE;

  int64_t xq = (int64_t)x;
  int64_t u = xq * xq; /* x^2 * S^2 */
  const int64_t s2 = (int64_t)AEON_SCALE * (int64_t)AEON_SCALE; /* 65536 */
  const int64_t s4 = s2 * s2;                                    /* 4294967296 */

  int64_t num_bracket = 945 * s4 + 105 * s2 * u + u * u;
  int64_t den = 945 * s4 + 420 * s2 * u + 15 * u * u;
  int64_t num = xq * num_bracket;

  int64_t res;
  if (num >= 0) {
    res = (num + (den >> 1)) / den;
  } else {
    res = -(((-num) + (den >> 1)) / den);
  }

  if (res > AEON_SCALE)
    return AEON_SCALE;
  if (res < -AEON_SCALE)
    return -AEON_SCALE;
  return (aeon_state_t)res;
#else
  if (x >= 3.5f)
    return 1.0f;
  if (x <= -3.5f)
    return -1.0f;
  float x2 = x * x;
  float x4 = x2 * x2;
  float num = x * (945.0f + 105.0f * x2 + x4);
  float den = 945.0f + 420.0f * x2 + 15.0f * x4;
  float res = num / den;
  if (res > 1.0f)
    return 1.0f;
  if (res < -1.0f)
    return -1.0f;
  return res;
#endif
}

/**
 * @brief Estima el radio espectral de la matriz dispersa del reservoir
 *        usando iteración de potencias en aritmética flotante (24 iteraciones).
 */
float aeon_spectral_radius(const aeon_core_t *core) {
  if (core == NULL || core->sparse_count == 0)
    return 0.0f;

  float v[AEON_RESERVOIR_SIZE];
  float w[AEON_RESERVOIR_SIZE];

  /* Vector inicial determinista sin sesgo de simetría */
  uint32_t rng = 0x9E3779B9u ^ (uint32_t)core->sparse_count;
  float norm = 0.0f;
  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    uint32_t r = aeon_random(&rng);
    v[i] = ((float)(r & 0xFFFFu) / 32768.0f) - 1.0f;
    norm += v[i] * v[i];
  }
  norm = sqrtf(norm);
  if (norm < 1e-12f)
    return 0.0f;
  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    v[i] /= norm;
  }

  /* Estimación geométrica acumulada ||W^k v||^(1/k) robusta ante pares complejos */
  float log_growth_sum = 0.0f;
  const int warmup_iters = 8;
  const int measure_iters = 16;
  const int total_iters = warmup_iters + measure_iters;
  int counted = 0;

  for (int iter = 0; iter < total_iters; iter++) {
    for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
      w[i] = 0.0f;
    }
    for (int k = 0; k < core->sparse_count; k++) {
      uint16_t idx = core->sparse_indices[k];
      int i = idx / AEON_RESERVOIR_SIZE;
      int j = idx % AEON_RESERVOIR_SIZE;
#if AEON_USE_FIXED_POINT
      float wk = (float)core->W_reservoir[k] / (float)AEON_SCALE;
#else
      float wk = core->W_reservoir[k];
#endif
      w[i] += wk * v[j];
    }

    float w_norm = 0.0f;
    for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
      w_norm += w[i] * w[i];
    }
    w_norm = sqrtf(w_norm);
    if (w_norm < 1e-12f)
      return 0.0f;

    if (iter >= warmup_iters) {
      log_growth_sum += logf(w_norm);
      counted++;
    }

    float inv_norm = 1.0f / w_norm;
    for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
      v[i] = w[i] * inv_norm;
    }
  }

  return (counted > 0) ? expf(log_growth_sum / (float)counted) : 0.0f;
}

/**
 * @brief Genera hash simple basado en datos
 * @note Usa casting seguro de timestamp para evitar truncamiento en sistemas 64-bit
 */
static void generate_hash(aeon_hash_t *hash, uint32_t seed, time_t timestamp) {
  if (hash == NULL) {
    return;  /* Seguridad: validar puntero */
  }
  /* Casting seguro: usar XOR de parte alta y baja para preservar entropía */
  uint32_t ts_low = (uint32_t)(timestamp & 0xFFFFFFFF);
  uint32_t ts_high = (uint32_t)((timestamp >> 32) & 0xFFFFFFFF);
  uint32_t state = seed ^ ts_low ^ ts_high;

  for (int i = 0; i < 16; i++) {
    state = aeon_random(&state);
    hash->bytes[i] = (uint8_t)(state & 0xFF);
  }
}

/* ============================================================
 * MOMENTO CERO - NACIMIENTO
 * ============================================================ */

int aeon_birth(aeon_core_t *core, uint32_t seed) {
  if (core == NULL)
    return -1;

  /* Limpiar toda la estructura */
  memset(core, 0, sizeof(aeon_core_t));

  /* === MOMENTO CERO === */
  core->certificate.birth_time = time(NULL);

  /* Generar semilla si no se proporcionó */
  if (seed == 0) {
    seed = (uint32_t)core->certificate.birth_time;
  }
  core->certificate.reservoir_seed = seed;

  /* Generar hash de nacimiento */
  generate_hash(&core->certificate.birth_hash, seed,
                core->certificate.birth_time);

  /* Metadatos */
  core->certificate.reservoir_size = AEON_RESERVOIR_SIZE;
  core->certificate.version = AEON_VERSION;

  /* === INICIALIZAR RESERVOIR ("LA NADA") === */
  uint32_t rng_state = seed;

  /* W_in: Pesos de entrada aleatorios */
  for (int i = 0; i < AEON_RESERVOIR_SIZE * AEON_INPUT_SIZE; i++) {
    uint32_t r = aeon_random(&rng_state);
#if AEON_USE_FIXED_POINT
    /* Rango [-128, 127] mapeado a [-1, 1) en punto fijo */
    core->W_in[i] = (aeon_weight_t)((r % 256) - 128);
#else
    core->W_in[i] = ((float)(r % 1000) / 500.0f) - 1.0f;
#endif
  }

  /* W_reservoir: Conexiones escasas */
  core->sparse_count = 0;
  int total_connections = AEON_RESERVOIR_SIZE * AEON_RESERVOIR_SIZE;
  int target_connections = total_connections / AEON_SPARSITY_FACTOR;

  for (int i = 0;
       i < target_connections &&
       core->sparse_count <
           (AEON_RESERVOIR_SIZE * AEON_RESERVOIR_SIZE / AEON_SPARSITY_FACTOR);
       i++) {

    uint32_t r = aeon_random(&rng_state);
    uint16_t idx = r % total_connections;

    /* Evitar duplicados (simple) */
    bool exists = false;
    for (int j = 0; j < core->sparse_count; j++) {
      if (core->sparse_indices[j] == idx) {
        exists = true;
        break;
      }
    }

    if (!exists) {
      core->sparse_indices[core->sparse_count] = idx;
      r = aeon_random(&rng_state);
#if AEON_USE_FIXED_POINT
      core->W_reservoir[core->sparse_count] = (aeon_weight_t)((r % 256) - 128);
#else
      core->W_reservoir[core->sparse_count] =
          ((float)(r % 1000) / 500.0f) - 1.0f;
#endif
      core->sparse_count++;
    }
  }

  /* Calibración espectral automática (Echo State Property: rho(W) = AEON_TARGET_SPECTRAL_RADIUS)
   * Garantiza estabilidad asintótica para cualquier AEON_RESERVOIR_SIZE tanto en Q8.8 como en float. */
  float current_rho = aeon_spectral_radius(core);
  if (current_rho > 0.05f) {
    float scale = AEON_TARGET_SPECTRAL_RADIUS / current_rho;
    for (int k = 0; k < core->sparse_count; k++) {
#if AEON_USE_FIXED_POINT
      float scaled = ((float)core->W_reservoir[k]) * scale;
      int32_t q = (int32_t)roundf(scaled);
      if (q > 32767)
        q = 32767;
      if (q < -32768)
        q = -32768;
      core->W_reservoir[k] = (aeon_weight_t)q;
#else
      core->W_reservoir[k] *= scale;
#endif
    }
  }

  /* W_out: Inicializar a cero (se entrena después) */
  memset(core->W_out, 0, sizeof(core->W_out));

  /* Estado inicial */
  memset(core->state, 0, sizeof(core->state));
  core->samples_processed = 0;
  core->learning_sessions = 0;
  core->is_trained = false;

  return 0;
}

/* ============================================================
 * PERSISTENCIA
 * ============================================================ */

int aeon_save(const aeon_core_t *core, const char *filename) {
  if (core == NULL || filename == NULL)
    return -1;

  FILE *f = fopen(filename, "wb");
  if (f == NULL)
    return -2;

  /* Escribir estructura completa */
  size_t written = fwrite(core, sizeof(aeon_core_t), 1, f);
  fclose(f);

  return (written == 1) ? 0 : -3;
}

int aeon_load(aeon_core_t *core, const char *filename) {
  if (core == NULL || filename == NULL)
    return -1;

  FILE *f = fopen(filename, "rb");
  if (f == NULL)
    return -2;

  /* Verificar tamaño del archivo antes de leer */
  fseek(f, 0, SEEK_END);
  long file_size = ftell(f);
  fseek(f, 0, SEEK_SET);
  
  if (file_size != (long)sizeof(aeon_core_t)) {
    fclose(f);
    return -4;  /* Error: tamaño de archivo inválido */
  }

  /* Leer estructura completa */
  size_t bytes_read = fread(core, sizeof(aeon_core_t), 1, f);
  fclose(f);

  if (bytes_read != 1) {
    return -3;  /* Error de lectura */
  }

  /* Validar datos cargados */
  if (core->certificate.reservoir_size != AEON_RESERVOIR_SIZE) {
    return -5;  /* Error: configuración incompatible */
  }
  
  /* Validar versión (versión mayor debe coincidir) */
  uint16_t loaded_major = core->certificate.version >> 8;
  if (loaded_major != AEON_VERSION_MAJOR) {
    return -6;  /* Error: versión incompatible */
  }

  return 0;
}

/* ============================================================
 * PROCESAMIENTO
 * ============================================================ */

void aeon_update_leaky(aeon_core_t *core, const aeon_state_t *input,
                       float leak_rate) {
  if (core == NULL || input == NULL)
    return;

  if (leak_rate <= 0.0f)
    leak_rate = 0.01f;
  if (leak_rate > 1.0f)
    leak_rate = 1.0f;

#if AEON_USE_FIXED_POINT
  /* Acumulación completa Q16.16 en int64_t con un único redondeo final por neurona:
   * reduce la varianza del error de truncamiento por un factor N y elimina sesgo DC. */
  int64_t acc[AEON_RESERVOIR_SIZE];

  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    int64_t sum = 0;
    for (int j = 0; j < AEON_INPUT_SIZE; j++) {
      int idx = i * AEON_INPUT_SIZE + j;
      sum += (int64_t)core->W_in[idx] * (int64_t)input[j];
    }
    acc[i] = sum;
  }

  for (int k = 0; k < core->sparse_count; k++) {
    uint16_t idx = core->sparse_indices[k];
    int i = idx / AEON_RESERVOIR_SIZE;
    int j = idx % AEON_RESERVOIR_SIZE;
    acc[i] += (int64_t)core->W_reservoir[k] * (int64_t)core->state[j];
  }

  if (leak_rate >= 0.9999f) {
    int i = 0;
    for (; i < AEON_RESERVOIR_SIZE - 3; i += 4) {
      core->state[i]     = aeon_tanh_approx(q88_round_shift(acc[i]));
      core->state[i + 1] = aeon_tanh_approx(q88_round_shift(acc[i + 1]));
      core->state[i + 2] = aeon_tanh_approx(q88_round_shift(acc[i + 2]));
      core->state[i + 3] = aeon_tanh_approx(q88_round_shift(acc[i + 3]));
    }
    for (; i < AEON_RESERVOIR_SIZE; i++) {
      core->state[i] = aeon_tanh_approx(q88_round_shift(acc[i]));
    }
  } else {
    int64_t alpha_q = (int64_t)roundf(leak_rate * (float)AEON_SCALE);
    int64_t one_minus_q = (int64_t)AEON_SCALE - alpha_q;
    for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
      aeon_state_t h_i = aeon_tanh_approx(q88_round_shift(acc[i]));
      int64_t blended = one_minus_q * (int64_t)core->state[i] + alpha_q * (int64_t)h_i;
      core->state[i] = q88_round_shift(blended);
    }
  }
#else
  aeon_state_t new_state[AEON_RESERVOIR_SIZE];

  /* Contribución de entrada: W_in * input */
  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    aeon_state_t sum = 0.0f;
    for (int j = 0; j < AEON_INPUT_SIZE; j++) {
      int idx = i * AEON_INPUT_SIZE + j;
      sum += core->W_in[idx] * input[j];
    }
    new_state[i] = sum;
  }

  /* Contribución del reservoir (escaso): W_reservoir * state */
  for (int k = 0; k < core->sparse_count; k++) {
    uint16_t idx = core->sparse_indices[k];
    int i = idx / AEON_RESERVOIR_SIZE;
    int j = idx % AEON_RESERVOIR_SIZE;
    new_state[i] += core->W_reservoir[k] * core->state[j];
  }

  if (leak_rate >= 0.9999f) {
    int i = 0;
    for (; i < AEON_RESERVOIR_SIZE - 3; i += 4) {
      core->state[i]     = aeon_tanh_approx(new_state[i]);
      core->state[i + 1] = aeon_tanh_approx(new_state[i + 1]);
      core->state[i + 2] = aeon_tanh_approx(new_state[i + 2]);
      core->state[i + 3] = aeon_tanh_approx(new_state[i + 3]);
    }
    for (; i < AEON_RESERVOIR_SIZE; i++) {
      core->state[i] = aeon_tanh_approx(new_state[i]);
    }
  } else {
    float retain = 1.0f - leak_rate;
    for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
      core->state[i] = retain * core->state[i] + leak_rate * aeon_tanh_approx(new_state[i]);
    }
  }
#endif

  core->samples_processed++;
}

void aeon_update(aeon_core_t *core, const aeon_state_t *input) {
  aeon_update_leaky(core, input, 1.0f);
}

void aeon_predict(const aeon_core_t *core, aeon_state_t *output) {
  if (core == NULL || output == NULL)
    return;

  /* output = W_out * state (acumulación completa Q16.16 + redondeo único) */
  for (int i = 0; i < AEON_OUTPUT_SIZE; i++) {
#if AEON_USE_FIXED_POINT
    int64_t sum = 0;
    for (int j = 0; j < AEON_RESERVOIR_SIZE; j++) {
      int idx = i * AEON_RESERVOIR_SIZE + j;
      sum += (int64_t)core->W_out[idx] * (int64_t)core->state[j];
    }
    output[i] = q88_round_shift(sum);
#else
    aeon_state_t sum = 0.0f;
    for (int j = 0; j < AEON_RESERVOIR_SIZE; j++) {
      int idx = i * AEON_RESERVOIR_SIZE + j;
      sum += core->W_out[idx] * core->state[j];
    }
    output[i] = sum;
#endif
  }
}

void aeon_reset(aeon_core_t *core) {
  if (core == NULL)
    return;
  memset(core->state, 0, sizeof(core->state));
}

/* ============================================================
 * ENTRENAMIENTO
 * ============================================================ */

float aeon_train(aeon_core_t *core, const aeon_state_t *inputs,
                 const aeon_state_t *targets, uint16_t n_samples,
                 uint16_t washout) {
  if (core == NULL || inputs == NULL || targets == NULL)
    return -1.0f;
  if (n_samples <= washout)
    return -2.0f;

  uint16_t train_samples = n_samples - washout;

  /*
   * ENTRENAMIENTO OPTIMIZADO PARA PUNTO FIJO
   *
   * Usamos regresión de mínimos cuadrados con acumuladores de mayor precisión.
   * Para evitar overflow en punto fijo, trabajamos en float durante el
   * entrenamiento y convertimos al final.
   */

  /* Reset y recolectar estados en formato float para precisión */
  aeon_reset(core);

  /* Acumuladores para regresión (S^T * S) y (S^T * Y) */
  float StS[AEON_RESERVOIR_SIZE][AEON_RESERVOIR_SIZE];
  float StY[AEON_RESERVOIR_SIZE][AEON_OUTPUT_SIZE];

  /* Inicializar acumuladores con Regularización de Tikhonov (Ridge)
   * Lambda = 0.001 evita sobreajuste y mejora estabilidad numérica
   * en la inversión de matriz. Valor optimizado para ESN pequeños. */
  const float ridge_lambda = 0.001f;
  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    for (int j = 0; j < AEON_RESERVOIR_SIZE; j++) {
      StS[i][j] = (i == j) ? ridge_lambda : 0.0f;
    }
    for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
      StY[i][o] = 0.0f;
    }
  }

  /* Pasar datos y acumular */
  for (uint16_t t = 0; t < n_samples; t++) {
    aeon_update(core, &inputs[t * AEON_INPUT_SIZE]);

    if (t >= washout) {
      /* Extraer estado actual como float */
      float state_f[AEON_RESERVOIR_SIZE];
      for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
#if AEON_USE_FIXED_POINT
        state_f[i] = (float)core->state[i] / AEON_SCALE;
#else
        state_f[i] = core->state[i];
#endif
      }

      /* Target actual */
      float target_f[AEON_OUTPUT_SIZE];
      for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
#if AEON_USE_FIXED_POINT
        target_f[o] = (float)targets[t * AEON_OUTPUT_SIZE + o] / AEON_SCALE;
#else
        target_f[o] = targets[t * AEON_OUTPUT_SIZE + o];
#endif
      }

      /* Acumular S^T * S (matriz de covarianza) */
      for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
        for (int j = i; j < AEON_RESERVOIR_SIZE; j++) {
          float prod = state_f[i] * state_f[j];
          StS[i][j] += prod;
          if (i != j)
            StS[j][i] += prod; /* Simetría */
        }

        /* Acumular S^T * Y */
        for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
          StY[i][o] += state_f[i] * target_f[o];
        }
      }
    }
  }

  /*
   * Factorización de Cholesky IN-PLACE: StS + lambda*I = L * L^T
   * Sobreescribe el triángulo inferior de StS con L, reduciendo a la mitad
   * el uso de pila SRAM (ahorra N*N*4 bytes respecto a almacenar L por separado).
   * Complejidad: N^3 / 3 flops, incondicionalmente estable sin pivoteo.
   */
  for (int j = 0; j < AEON_RESERVOIR_SIZE; j++) {
    float sum = 0.0f;
    for (int k = 0; k < j; k++) {
      sum += StS[j][k] * StS[j][k];
    }
    float d = StS[j][j] - sum;
    if (d < 1e-7f) {
      d = 1e-7f; /* Regularización numérica para garantizar SPD estricto */
    }
    StS[j][j] = sqrtf(d);

    for (int i = j + 1; i < AEON_RESERVOIR_SIZE; i++) {
      sum = 0.0f;
      for (int k = 0; k < j; k++) {
        sum += StS[i][k] * StS[j][k];
      }
      StS[i][j] = (StS[i][j] - sum) / StS[j][j];
    }
  }

  /*
   * Resolver (L * L^T) * W_out^T = StY usando L almacenada en el triángulo inferior de StS:
   *   1. Sustitución hacia adelante: L * z = StY[:, o]
   *   2. Sustitución hacia atrás: L^T * w = z
   */
  for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
    float z[AEON_RESERVOIR_SIZE];
    for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
      float sum = 0.0f;
      for (int k = 0; k < i; k++) {
        sum += StS[i][k] * z[k];
      }
      z[i] = (StY[i][o] - sum) / StS[i][i];
    }

    float w[AEON_RESERVOIR_SIZE];
    for (int i = AEON_RESERVOIR_SIZE - 1; i >= 0; i--) {
      float sum = 0.0f;
      for (int k = i + 1; k < AEON_RESERVOIR_SIZE; k++) {
        sum += StS[k][i] * w[k];
      }
      w[i] = (z[i] - sum) / StS[i][i];

      /* Limitar magnitud dentro del rango seguro de representación Q8.8 */
      if (w[i] > AEON_WEIGHT_MAX)
        w[i] = AEON_WEIGHT_MAX;
      if (w[i] < -AEON_WEIGHT_MAX)
        w[i] = -AEON_WEIGHT_MAX;

#if AEON_USE_FIXED_POINT
      core->W_out[o * AEON_RESERVOIR_SIZE + i] =
          (aeon_weight_t)roundf(w[i] * AEON_SCALE);
#else
      core->W_out[o * AEON_RESERVOIR_SIZE + i] = w[i];
#endif
    }
  }

  core->is_trained = true;
  core->learning_sessions++;

  /* Calcular MSE ejecutando correctamente el washout t = 0 .. n_samples - 1
   * para que la trayectoria del estado coincida exactamente con la fase de ajuste. */
  float mse = 0.0f;
  aeon_reset(core);

  for (uint16_t t = 0; t < n_samples; t++) {
    aeon_update(core, &inputs[t * AEON_INPUT_SIZE]);

    if (t >= washout) {
      aeon_state_t pred[AEON_OUTPUT_SIZE];
      aeon_predict(core, pred);

      for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
#if AEON_USE_FIXED_POINT
        float p = (float)pred[o] / AEON_SCALE;
        float y = (float)targets[t * AEON_OUTPUT_SIZE + o] / AEON_SCALE;
#else
        float p = pred[o];
        float y = targets[t * AEON_OUTPUT_SIZE + o];
#endif
        float diff = p - y;
        mse += diff * diff;
      }
    }
  }

  return mse / (float)(train_samples * AEON_OUTPUT_SIZE);
}

float aeon_online_train_step(aeon_core_t *core, const aeon_state_t *target, float learning_rate) {
  if (core == NULL || target == NULL)
    return -1.0f;

  /* Predicción previa al paso adaptativo */
  aeon_state_t pred[AEON_OUTPUT_SIZE];
  aeon_predict(core, pred);

  /* Calcular norma euclídea del estado actual: ||state||^2 */
  float state_norm_sq = 0.0f;
  float state_f[AEON_RESERVOIR_SIZE];
  for (int j = 0; j < AEON_RESERVOIR_SIZE; j++) {
#if AEON_USE_FIXED_POINT
    state_f[j] = (float)core->state[j] / AEON_SCALE;
#else
    state_f[j] = core->state[j];
#endif
    state_norm_sq += state_f[j] * state_f[j];
  }

  /* Regularizador para evitar división por cero cuando el estado es nulo */
  const float epsilon = 1e-4f;
  float denom = state_norm_sq + epsilon;
  float total_mse = 0.0f;

  for (int o = 0; o < AEON_OUTPUT_SIZE; o++) {
#if AEON_USE_FIXED_POINT
    float t_val = (float)target[o] / AEON_SCALE;
    float p_val = (float)pred[o] / AEON_SCALE;
#else
    float t_val = target[o];
    float p_val = pred[o];
#endif
    float error = t_val - p_val;
    total_mse += error * error;

    /* Factor de escala normalizado: eta * error / (||state||^2 + eps) */
    float delta_factor = (learning_rate * error) / denom;

    for (int j = 0; j < AEON_RESERVOIR_SIZE; j++) {
      int idx = o * AEON_RESERVOIR_SIZE + j;
#if AEON_USE_FIXED_POINT
      float current_w = (float)core->W_out[idx] / AEON_SCALE;
      float new_w = current_w + delta_factor * state_f[j];
      if (new_w > AEON_WEIGHT_MAX)
        new_w = AEON_WEIGHT_MAX;
      if (new_w < -AEON_WEIGHT_MAX)
        new_w = -AEON_WEIGHT_MAX;
      core->W_out[idx] = (aeon_weight_t)roundf(new_w * AEON_SCALE);
#else
      float new_w = core->W_out[idx] + delta_factor * state_f[j];
      if (new_w > AEON_WEIGHT_MAX)
        new_w = AEON_WEIGHT_MAX;
      if (new_w < -AEON_WEIGHT_MAX)
        new_w = -AEON_WEIGHT_MAX;
      core->W_out[idx] = new_w;
#endif
    }
  }

  core->is_trained = true;
  core->learning_sessions++;
  return total_mse / (float)AEON_OUTPUT_SIZE;
}

int aeon_prune(aeon_core_t *core, float threshold) {
  if (core == NULL)
    return -1;

  int pruned_count = 0;
  int total_weights = AEON_OUTPUT_SIZE * AEON_RESERVOIR_SIZE;

#if AEON_USE_FIXED_POINT
  aeon_weight_t fixed_threshold = (aeon_weight_t)(threshold * AEON_SCALE);
#endif

  for (int i = 0; i < total_weights; i++) {
    aeon_weight_t w = core->W_out[i];

#if AEON_USE_FIXED_POINT
    if (abs(w) < fixed_threshold) {
      core->W_out[i] = 0;
      pruned_count++;
    }
#else
    if (fabs(w) < threshold) {
      core->W_out[i] = 0.0f;
      pruned_count++;
    }
#endif
  }

  return pruned_count;
}

bool aeon_check_stability(const aeon_core_t *core, uint8_t max_saturation_pct) {
  if (core == NULL)
    return false;

  int saturated_count = 0;
#if AEON_USE_FIXED_POINT
  /* En Q8.8, 1.0 = 256. Umbral de saturacion: 254 (0xFE) */
  const aeon_state_t sat_thresh = 254;
#else
  const aeon_state_t sat_thresh = 0.995f;
#endif

  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
    aeon_state_t val = core->state[i];
#if AEON_USE_FIXED_POINT
    if (abs(val) >= sat_thresh) {
      saturated_count++;
    }
#else
    if (fabs(val) >= sat_thresh) {
      saturated_count++;
    }
#endif
  }

  uint8_t current_pct = (uint8_t)((saturated_count * 100) / AEON_RESERVOIR_SIZE);
  return (current_pct <= max_saturation_pct);
}

void aeon_stabilize_state(aeon_core_t *core, int16_t damping_factor_q8) {
  if (core == NULL)
    return;

  for (int i = 0; i < AEON_RESERVOIR_SIZE; i++) {
#if AEON_USE_FIXED_POINT
    core->state[i] = ((int32_t)core->state[i] * damping_factor_q8) >> AEON_SCALE_BITS;
#else
    core->state[i] = core->state[i] * ((float)damping_factor_q8 / 256.0f);
#endif
  }
}

/* ============================================================
 * UTILIDADES
 * ============================================================ */

uint32_t aeon_memory_usage(const aeon_core_t *core) {
  if (core == NULL)
    return 0;
  return sizeof(aeon_core_t);
}

uint32_t aeon_age_seconds(const aeon_core_t *core) {
  if (core == NULL)
    return 0;
  return (uint32_t)(time(NULL) - core->certificate.birth_time);
}

void aeon_hash_to_string(const aeon_hash_t *hash, char *buffer, size_t buffer_size) {
  if (hash == NULL || buffer == NULL)
    return;
  
  /* Necesitamos al menos 33 bytes (32 hex + null terminator) */
  if (buffer_size < 33) {
    if (buffer_size > 0) {
      buffer[0] = '\0';  /* Devolver string vacío si buffer muy pequeño */
    }
    return;
  }

  for (int i = 0; i < 16; i++) {
    snprintf(buffer + i * 2, 3, "%02x", hash->bytes[i]);
  }
  buffer[32] = '\0';
}
