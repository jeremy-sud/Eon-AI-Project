"""
Proyecto Eón - Cuantización Extrema Simétrica con Preservación de Cero y ESP
Reduce la precisión de los pesos para demostrar que la inteligencia
reside en la estructura, no en la precisión numérica.

"Menos es Más" - La mayoría de bits son ruido, no información.

Mejoras matemáticas:
- Cuantización simétrica con preservación exacta del cero (0 -> 0): evita
  destruir la dispersión (sparsity) de W_reservoir en 4-bit y 2-bit.
- Escalado óptimo L1 sobre pesos no nulos para 1-bit (XNOR-Net / TWN):
  alpha* = argmin_alpha ||W - alpha * sign(W)||_F^2 = mean(|W[W != 0]|).
- Recalibración espectral post-cuantización para preservar la Echo State
  Property rho(W_hat) = rho(W).
- Integración leaky completa (preserva leak_rate del ESN original).
"""

import numpy as np
from typing import Tuple, Dict

from esn.esn import EchoStateNetwork, generate_mackey_glass
from utils.matrix_init import compute_spectral_radius


class QuantizedESN:
    """
    ESN con pesos cuantizados a precisión reducida.
    
    Soporta:
    - 8-bit: Rango [-127, 127] (simétrico, 0 exacto)
    - 4-bit: Rango [-7, 7] (simétrico, 0 exacto)
    - 2-bit: Rango [-1, 1] (ternario simétrico, 0 exacto)
    - Binario (1-bit): {-1, 0, +1} con escala óptima L1 sobre elementos no nulos
    """
    
    def __init__(
        self,
        esn: EchoStateNetwork,
        bits: int = 8,
        preserve_spectral_radius: bool = True
    ):
        """
        Crea una versión cuantizada de una ESN entrenada.
        
        Args:
            esn: ESN entrenada original
            bits: Bits de precisión (8, 4, 2, o 1)
            preserve_spectral_radius: Recalibra la escala de W_reservoir para
                mantener el radio espectral exacto tras cuantización (ESP).
        """
        if esn.W_out is None:
            raise ValueError("La ESN debe estar entrenada antes de cuantizar")
            
        self.original_esn = esn
        self.bits = bits
        self.preserve_spectral_radius = preserve_spectral_radius
        self.n_reservoir = esn.n_reservoir
        self.n_inputs = esn.n_inputs
        self.n_outputs = esn.n_outputs
        self.leak_rate = getattr(esn, 'leak_rate', 1.0)
        
        # Diccionario para parámetros de cuantización
        self.quant_params: Dict[str, dict] = {}
        
        # Cuantizar matrices
        self.W_in_q = self._quantize(esn.W_in, 'W_in')
        self.W_reservoir_q = self._quantize(esn.W_reservoir, 'W_reservoir')
        self.W_out_q = self._quantize(esn.W_out, 'W_out')

        # Recalibración espectral post-cuantización para preservar ESP
        if preserve_spectral_radius and np.any(self.W_reservoir_q != 0):
            orig_rho = compute_spectral_radius(esn.W_reservoir, method='auto')
            deq_res = self._dequantize(self.W_reservoir_q, 'W_reservoir')
            quant_rho = compute_spectral_radius(deq_res, method='auto')
            if orig_rho > 1e-10 and quant_rho > 1e-10:
                self.quant_params['W_reservoir']['scale'] *= (orig_rho / quant_rho)

        # Caché de matrices decuantizadas para inferencia rápida O(1) overhead
        self._W_in_f = self._dequantize(self.W_in_q, 'W_in')
        self._W_res_f = self._dequantize(self.W_reservoir_q, 'W_reservoir')
        self._W_out_f = self._dequantize(self.W_out_q, 'W_out')
        
        # Estado (mantiene precisión float para operaciones)
        self.state = np.zeros(self.n_reservoir)
        
    def _quantize(self, weights: np.ndarray, name: str) -> np.ndarray:
        """
        Cuantiza una matriz de pesos con mapeo simétrico que preserva el cero exacto.
        
        Args:
            weights: Matriz de pesos float
            name: Nombre de la matriz (para guardar params)
            
        Returns:
            Pesos cuantizados (int8)
        """
        if self.bits == 1:
            # Escala óptima en norma L2 sobre pesos no nulos: alpha* = mean(|w_i|, w_i != 0)
            nz = weights[weights != 0]
            scale = float(np.abs(nz).mean()) if len(nz) > 0 else 1.0
            if scale < 1e-12:
                scale = 1.0
            self.quant_params[name] = {'scale': scale, 'offset': 0.0}
            return np.sign(weights).astype(np.int8)
        
        # Rango simétrico alrededor de 0 (garantiza que 0.0 -> 0 exacto sin ruido de offset)
        if self.bits == 8:
            q_max = 127
            dtype = np.int8
        elif self.bits == 4:
            q_max = 7
            dtype = np.int8
        elif self.bits == 2:
            q_max = 1
            dtype = np.int8
        else:
            raise ValueError(f"Bits no soportados: {self.bits}")
        
        w_abs_max = float(np.max(np.abs(weights)))
        
        if w_abs_max < 1e-12:
            self.quant_params[name] = {'scale': 1.0, 'offset': 0.0}
            return np.zeros_like(weights, dtype=dtype)
        
        # Búsqueda MSE-óptima del umbral de recorte c* (Banner et al., ACIQ):
        # Evita que un único outlier en W_out aplaste el resto de pesos a cero
        # en cuantización de baja precisión (4-bit y 2-bit).
        if self.bits <= 4 and weights.size >= 8:
            abs_w = np.abs(weights)
            nz_abs = abs_w[abs_w > 0.0]
            if nz_abs.size >= 8:
                cand_pcts = np.linspace(80.0, 100.0, 17)
                candidates = np.unique(np.percentile(nz_abs, cand_pcts))
                best_scale = w_abs_max / q_max
                best_mse = float('inf')
                for clip_val in candidates:
                    if clip_val <= 1e-12:
                        continue
                    sc = float(clip_val) / q_max
                    q_try = np.clip(np.round(weights / sc), -q_max, q_max)
                    err = float(np.mean((weights - q_try * sc) ** 2))
                    if err < best_mse:
                        best_mse = err
                        best_scale = sc
                scale = best_scale
            else:
                scale = w_abs_max / q_max
        else:
            scale = w_abs_max / q_max

        offset = 0.0
        
        # Guardar parámetros
        self.quant_params[name] = {'scale': scale, 'offset': offset}
        
        # Cuantizar simétricamente en [-q_max, q_max]
        quantized = np.round(weights / scale)
        quantized = np.clip(quantized, -q_max, q_max).astype(dtype)
        
        return quantized
    
    def _dequantize(self, weights_q: np.ndarray, name: str) -> np.ndarray:
        """Convierte pesos cuantizados a float para operaciones."""
        params = self.quant_params[name]
        
        if self.bits == 1:
            return weights_q.astype(np.float32) * params['scale']
        
        return weights_q.astype(np.float32) * params['scale'] + params['offset']
    
    def _update_state(self, input_vector: np.ndarray) -> np.ndarray:
        """Actualiza el estado usando pesos cuantizados preservando leak_rate."""
        input_contribution = np.dot(self._W_in_f, input_vector)
        reservoir_contribution = np.dot(self._W_res_f, self.state)
        
        new_h = np.tanh(input_contribution + reservoir_contribution)
        if self.leak_rate < 1.0:
            self.state = (1.0 - self.leak_rate) * self.state + self.leak_rate * new_h
        else:
            self.state = new_h
        return self.state
    
    def predict(self, inputs: np.ndarray, reset_state: bool = False) -> np.ndarray:
        """Genera predicciones con el modelo cuantizado."""
        T = inputs.shape[0]
        
        if inputs.ndim == 1:
            inputs = inputs.reshape(-1, 1)
            
        if reset_state:
            self.state = np.zeros(self.n_reservoir)
            
        predictions = np.zeros((T, self.n_outputs))
        
        for t in range(T):
            state = self._update_state(inputs[t])
            predictions[t] = np.dot(state, self._W_out_f)
            
        return predictions
    
    def reset(self):
        """Resetea el estado."""
        self.state = np.zeros(self.n_reservoir)
    
    def get_memory_footprint(self) -> dict:
        """Calcula uso de memoria del modelo cuantizado (incluye empaquetamiento de 2-bit)."""
        W_in_bytes = self.W_in_q.nbytes
        W_reservoir_bytes = self.W_reservoir_q.nbytes
        W_out_bytes = self.W_out_q.nbytes
        total_elements = W_in_bytes + W_reservoir_bytes + W_out_bytes
        
        # Memoria teórica con empaquetamiento exacto + 12 bytes de escalas float32 (3 matrices)
        packed_weight_bytes = (total_elements * self.bits + 7) // 8
        theoretical_bytes = packed_weight_bytes + 12
        
        return {
            'W_in': W_in_bytes,
            'W_reservoir': W_reservoir_bytes,
            'W_out': W_out_bytes,
            'actual_bytes': total_elements,
            'theoretical_bytes': theoretical_bytes,
            'actual_kb': total_elements / 1024,
            'theoretical_kb': theoretical_bytes / 1024,
            'compression_ratio': (self.original_esn.get_memory_footprint()['total_bytes'] / 
                                 max(1, theoretical_bytes))
        }


def compare_quantization_levels(esn: EchoStateNetwork, X_test: np.ndarray, y_test: np.ndarray):
    """
    Compara el rendimiento en diferentes niveles de cuantización.
    """
    results = []
    
    # Rendimiento original (float64)
    esn.reset()
    pred_original = esn.predict(X_test)
    mse_original = np.mean((pred_original - y_test)**2)
    mem_original = esn.get_memory_footprint()
    
    results.append({
        'bits': 64,
        'name': 'Original (float64)',
        'mse': mse_original,
        'memory_kb': mem_original['total_kb'],
        'accuracy_retained': 100.0
    })
    
    # Cuantizaciones
    for bits in [8, 4, 1]:
        q_esn = QuantizedESN(esn, bits=bits)
        q_esn.reset()
        
        pred_q = q_esn.predict(X_test)
        mse_q = np.mean((pred_q - y_test)**2)
        mem_q = q_esn.get_memory_footprint()
        
        # Precisión retenida (1 - incremento relativo de MSE)
        if mse_original > 1e-10:
            accuracy_retained = max(0, min(100, (1 - (mse_q - mse_original) / mse_original) * 100))
        else:
            accuracy_retained = 100.0 if mse_q < 1e-10 else 0.0
        
        results.append({
            'bits': bits,
            'name': f'{bits}-bit' if bits > 1 else 'Binario (1-bit)',
            'mse': mse_q,
            'memory_kb': mem_q['theoretical_kb'],
            'accuracy_retained': accuracy_retained,
            'compression': mem_q['compression_ratio']
        })
    
    return results


def demo_quantization():
    """Demostración de cuantización extrema."""
    print("""
╔═══════════════════════════════════════════════════════════════╗
║          PROYECTO EÓN - Cuantización Extrema                  ║
║         "Menos es Más" - Los bits son ruido                   ║
╚═══════════════════════════════════════════════════════════════╝
    """)
    
    print("[1/4] Preparando datos...")
    data = generate_mackey_glass(3000)
    data = (data - data.mean()) / data.std()
    
    X = data[:-1].reshape(-1, 1)
    y = data[1:].reshape(-1, 1)
    
    train_size = 2000
    X_train, X_test = X[:train_size], X[train_size:]
    y_train, y_test = y[:train_size], y[train_size:]
    
    print("[2/4] Entrenando ESN original...")
    esn = EchoStateNetwork(
        n_inputs=1,
        n_reservoir=100,
        n_outputs=1,
        spectral_radius=0.9,
        random_state=42
    )
    esn.fit(X_train, y_train, washout=100)
    
    print("[3/4] Comparando niveles de cuantización...")
    results = compare_quantization_levels(esn, X_test, y_test)
    
    print("\n[4/4] Resultados:")
    print("-" * 70)
    print(f"{'Modelo':<20} {'MSE':<12} {'Memoria (KB)':<14} {'Precisión (%)':<14}")
    print("-" * 70)
    
    for r in results:
        print(f"{r['name']:<20} {r['mse']:<12.6f} {r['memory_kb']:<14.2f} {r['accuracy_retained']:<14.1f}")
    
    print("-" * 70)
    
    best_8bit = next(r for r in results if r['bits'] == 8)
    best_binary = next(r for r in results if r['bits'] == 1)
    
    print(f"""
╔═══════════════════════════════════════════════════════════════╗
║                      CONCLUSIONES                             ║
╠═══════════════════════════════════════════════════════════════╣
║  • 8-bit retiene {best_8bit['accuracy_retained']:.1f}% precisión con 8x menos memoria     ║
║  • Binario retiene {best_binary['accuracy_retained']:.1f}% precisión con 64x menos memoria   ║
╚═══════════════════════════════════════════════════════════════╝
    """)


if __name__ == "__main__":
    demo_quantization()
