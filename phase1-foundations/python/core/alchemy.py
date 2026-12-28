"""
Proyecto Eón - Pipeline de Acondicionamiento de Señales y Filtrado Kalman Multinivel
====================================================================================

Pipeline de preprocesamiento, acondicionamiento y predicción para sensores Edge / IoT.

Arquitectura por Fases (Pipeline Stages):
  1. RAW / INGESTION (Nigredo) ──▶ Ingesta de datos crudos del sensor con ruido.
  2. FILTERING / KALMAN (Albedo) ──▶ Filtrado Kalman y remoción de anomalías estadísticas.
  3. PROJECTION (Citrinitas) ──▶ Normalización y proyección de características.
  4. INFERENCE (Rubedo) ──▶ Inferencia y predicción mediante reservoir ESN.

[Nota Histórica / Metafórica]:
El proyecto exploró inicialmente esta arquitectura bajo la metáfora de la transmutación
alquímica ("de plomo en oro"), conservando aliases para compatibilidad con código legacy.
"""

import numpy as np
import logging
from typing import Optional, Dict, List, Callable, Tuple, Any
from dataclasses import dataclass, field
from enum import Enum, auto
import time
import sys
import os

# Configuración de logging
logger = logging.getLogger(__name__)


class AlchemicalPhase(Enum):
    """
    Fases de la Gran Obra Alquímica.
    
    Cada fase representa un nivel de purificación de los datos.
    """
    MATERIA_PRIMA = auto()  # Estado inicial, sin procesar
    NIGREDO = auto()         # Putrefacción: Datos crudos ingresados
    ALBEDO = auto()          # Purificación: Datos filtrados/limpios
    CITRINITAS = auto()      # Amarilleamiento: Preparación pre-inferencia (opcional)
    RUBEDO = auto()          # Iluminación: Inferencia completada
    OPUS_COMPLETE = auto()   # Piedra Filosofal: Resultado final listo

# Production Technical Aliases
AlchemicalPhase.RAW_INGESTION = AlchemicalPhase.NIGREDO
AlchemicalPhase.FILTERING = AlchemicalPhase.ALBEDO
AlchemicalPhase.FEATURE_PROJECTION = AlchemicalPhase.CITRINITAS
AlchemicalPhase.INFERENCE = AlchemicalPhase.RUBEDO
AlchemicalPhase.COMPLETE = AlchemicalPhase.OPUS_COMPLETE


@dataclass
class TransmutationState:
    """
    Estado actual de la transmutación alquímica.
    
    Rastrea el progreso a través de las fases del Opus Magnum.
    """
    current_phase: AlchemicalPhase = AlchemicalPhase.MATERIA_PRIMA
    
    # Métricas por fase
    nigredo_samples: int = 0          # Muestras crudas ingresadas
    albedo_samples: int = 0           # Muestras purificadas
    rubedo_predictions: int = 0       # Predicciones generadas
    
    # Calidad de transmutación
    noise_removed_percent: float = 0.0  # Ruido eliminado en Albedo
    prediction_confidence: float = 0.0   # Confianza del Rubedo
    
    # Tiempos
    phase_start_time: float = field(default_factory=time.time)
    nigredo_duration: float = 0.0
    albedo_duration: float = 0.0
    rubedo_duration: float = 0.0
    
    # Historial
    transmutation_count: int = 0  # Ciclos completos
    
    def to_dict(self) -> dict:
        """Serializa estado a diccionario."""
        return {
            'phase': self.current_phase.name,
            'nigredo_samples': self.nigredo_samples,
            'albedo_samples': self.albedo_samples,
            'rubedo_predictions': self.rubedo_predictions,
            'noise_removed_percent': round(self.noise_removed_percent, 2),
            'prediction_confidence': round(self.prediction_confidence, 2),
            'transmutation_count': self.transmutation_count,
            'durations': {
                'nigredo_ms': round(self.nigredo_duration * 1000, 1),
                'albedo_ms': round(self.albedo_duration * 1000, 1),
                'rubedo_ms': round(self.rubedo_duration * 1000, 1)
            }
        }


@dataclass
class AlchemicalConfig:
    """
    Configuración del pipeline alquímico.
    """
    # Filtro Kalman (Albedo)
    kalman_process_noise: float = 0.01
    kalman_measurement_noise: float = 0.1
    use_rts_smoother: bool = True
    
    # Limpieza de datos
    remove_outliers: bool = True
    outlier_threshold: float = 3.0  # Desviaciones estándar
    
    # Suavizado
    use_moving_average: bool = True
    window_size: int = 5
    
    # Normalización
    normalize: bool = True
    
    # Callbacks de fase
    on_phase_change: Optional[Callable[[AlchemicalPhase], None]] = None


class KalmanFilter:
    """
    Filtro de Kalman escalar con actualización de covarianza en forma de Joseph
    y suavizador retrospectivo Rauch-Tung-Striebel (RTS) de fase cero.
    
    Garantías matemáticas:
    - Forma de Joseph: P = (1 - K)² P_pred + K² R > 0 (inmune a pérdida de positividad).
    - Inicialización sin sesgo DC en secuencias (x_0 = y_0, P_0 = R).
    - Suavizador RTS opcional para eliminar el retardo de fase en procesamiento por bloques.
    """
    
    def __init__(self, process_noise: float = 0.01, measurement_noise: float = 0.1):
        """
        Args:
            process_noise: Q - Varianza del proceso
            measurement_noise: R - Varianza de la medición
        """
        self.Q = max(float(process_noise), 1e-12)
        self.R = max(float(measurement_noise), 1e-12)
        
        # Estado inicial
        self.x = 0.0  # Estimación del estado
        self.P = 1.0  # Covarianza del error
        
    def update(self, measurement: float) -> float:
        """
        Actualiza el filtro con una nueva medición usando forma de Joseph.
        
        Args:
            measurement: Valor medido (ruidoso)
            
        Returns:
            Valor filtrado (purificado)
        """
        # Predicción (modelo random-walk)
        x_pred = self.x
        P_pred = self.P + self.Q
        
        # Actualización con ganancia óptima y covarianza en forma de Joseph
        K = P_pred / (P_pred + self.R)
        self.x = x_pred + K * (measurement - x_pred)
        one_minus_k = 1.0 - K
        self.P = one_minus_k * one_minus_k * P_pred + K * K * self.R
        
        return self.x
    
    def filter_sequence(self, data: np.ndarray, use_rts: bool = False) -> np.ndarray:
        """
        Filtra una secuencia completa (opcionalmente con suavizado RTS fase cero).
        
        Inicializa el estado en el primer valor de la serie para eliminar el
        transitorio de arranque cuando la señal tiene offset DC no nulo.
        
        Args:
            data: Array de datos crudos
            use_rts: Si True aplica pase hacia atrás Rauch-Tung-Striebel (fase cero)
            
        Returns:
            Array de datos filtrados
        """
        arr = np.asarray(data, dtype=np.float64)
        n = len(arr)
        if n == 0:
            return arr.copy()

        self.reset()
        # Inicialización sin sesgo DC en la primera muestra
        self.x = float(arr[0])
        self.P = self.R

        filtered = np.empty(n, dtype=np.float64)
        p_filt = np.empty(n, dtype=np.float64)
        p_pred_arr = np.empty(n, dtype=np.float64)

        filtered[0] = self.x
        p_filt[0] = self.P
        p_pred_arr[0] = self.P + self.Q

        for i in range(1, n):
            p_pred_arr[i] = self.P + self.Q
            filtered[i] = self.update(float(arr[i]))
            p_filt[i] = self.P

        if not use_rts or n < 2:
            return filtered

        # Pase hacia atrás Rauch-Tung-Striebel (RTS): estimador MMSE de fase cero
        smoothed = filtered.copy()
        for i in range(n - 2, -1, -1):
            c_i = p_filt[i] / max(p_pred_arr[i + 1], 1e-12)
            smoothed[i] = filtered[i] + c_i * (smoothed[i + 1] - filtered[i])

        return smoothed

    def smooth_sequence(self, data: np.ndarray) -> np.ndarray:
        """Ejecuta filtrado Kalman + suavizado retrospectivo RTS de fase cero."""
        return self.filter_sequence(data, use_rts=True)
    
    def reset(self):
        """Reinicia el filtro a estado inicial."""
        self.x = 0.0
        self.P = 1.0


class AlchemicalPipeline:
    """
    Pipeline de Transmutación Alquímica para Proyecto Eón.
    
    Implementa la Gran Obra (Opus Magnum) como un sistema de
    procesamiento de datos en tres fases:
    
    1. NIGREDO (Putrefacción) ⚫
       - Ingesta de datos crudos y ruidosos
       - "La materia prima debe primero descomponerse"
       
    2. ALBEDO (Purificación) ⚪
       - Filtrado de ruido (Kalman Filter)
       - Eliminación de outliers
       - Normalización
       - "El mercurio filosófico purifica"
       
    3. RUBEDO (Iluminación) 🔴
       - Inferencia con ESN
       - Predicción final
       - "La Piedra Filosofal emerge"
    
    Ejemplo:
        >>> from alchemy import AlchemicalPipeline
        >>> from esn.esn import EchoStateNetwork
        >>> 
        >>> # Crear pipeline
        >>> pipeline = AlchemicalPipeline()
        >>> 
        >>> # Datos crudos del sensor
        >>> raw_data = sensor.read_batch(100)
        >>> 
        >>> # Transmutación completa
        >>> result = pipeline.transmute(raw_data, esn_model)
        >>> print(f"Predicción: {result['gold']}")
        >>> print(f"Fase: {pipeline.state.current_phase.name}")
    """
    
    def __init__(self, config: Optional[AlchemicalConfig] = None):
        """
        Inicializa el pipeline alquímico.
        
        Args:
            config: Configuración del pipeline
        """
        self.config = config or AlchemicalConfig()
        self.state = TransmutationState()
        
        # Componentes de purificación
        self.kalman = KalmanFilter(
            process_noise=self.config.kalman_process_noise,
            measurement_noise=self.config.kalman_measurement_noise
        )
        
        # Datos intermedios
        self._materia_prima: Optional[np.ndarray] = None
        self._albedo_result: Optional[np.ndarray] = None
        self._rubedo_result: Optional[np.ndarray] = None
        
        # Historial de transmutaciones
        self._history: List[Dict] = []
    
    def _change_phase(self, new_phase: AlchemicalPhase):
        """Cambia la fase actual y notifica."""
        previous_phase = self.state.current_phase
        self.state.current_phase = new_phase
        self.state.phase_start_time = time.time()
        
        if self.config.on_phase_change:
            # Pasar la fase anterior al callback para contexto
            self.config.on_phase_change(new_phase, previous_phase)
    
    def nigredo(self, raw_data: np.ndarray) -> np.ndarray:
        """
        NIGREDO - Fase de Putrefacción ⚫
        
        "Lo que no se descompone, no puede ser reconstruido."
        
        Acepta los datos crudos tal como vienen del sensor.
        Esta fase representa la aceptación de la impureza inicial.
        
        Args:
            raw_data: Datos crudos del sensor (1D o 2D array)
            
        Returns:
            Los mismos datos, marcados como ingresados al sistema
        """
        start = time.time()
        self._change_phase(AlchemicalPhase.NIGREDO)
        
        # Asegurar formato numpy
        if not isinstance(raw_data, np.ndarray):
            raw_data = np.array(raw_data)
        
        # Flatten si es necesario para pipeline
        if raw_data.ndim > 1:
            raw_data = raw_data.flatten()
        
        self._materia_prima = raw_data.copy()
        
        # Métricas
        self.state.nigredo_samples = len(raw_data)
        self.state.nigredo_duration = time.time() - start
        
        return raw_data
    
    def albedo(self, data: Optional[np.ndarray] = None) -> np.ndarray:
        """
        ALBEDO - Fase de Purificación ⚪
        
        "El mercurio filosófico separa lo puro de lo impuro."
        
        Aplica filtrado y limpieza a los datos:
        1. Filtro de Kalman para suavizar ruido
        2. Eliminación de outliers
        3. Normalización opcional
        
        Args:
            data: Datos a purificar (usa materia_prima si None)
            
        Returns:
            Datos purificados
        """
        start = time.time()
        self._change_phase(AlchemicalPhase.ALBEDO)
        
        # Usar materia prima si no se proporciona data
        if data is None:
            if self._materia_prima is None:
                raise ValueError("No hay materia prima. Ejecuta nigredo() primero.")
            data = self._materia_prima.copy()
        
        original_variance = np.var(data) if len(data) > 1 else 0
        
        # Paso 1: Filtro de Kalman (con suavizador RTS fase cero si está habilitado)
        self.kalman.reset()
        filtered = self.kalman.filter_sequence(data, use_rts=self.config.use_rts_smoother)
        
        # Paso 2: Eliminar outliers
        if self.config.remove_outliers and len(filtered) > 1:
            mean = np.mean(filtered)
            std = np.std(filtered)
            if std > 0:
                z_scores = np.abs((filtered - mean) / std)
                mask = z_scores < self.config.outlier_threshold
                # Verificar que hay suficientes puntos válidos para interpolar
                valid_indices = np.where(mask)[0]
                if len(valid_indices) >= 2:
                    filtered = np.interp(
                        np.arange(len(filtered)),
                        valid_indices,
                        filtered[mask]
                    )
                elif len(valid_indices) == 1:
                    # Solo un punto válido: usar su valor para todo
                    filtered = np.full_like(filtered, filtered[mask][0])
                # Si todos son outliers (valid_indices vacío), mantener datos originales
        
        # Paso 3: Suavizado adicional (media móvil)
        if self.config.use_moving_average and len(filtered) > self.config.window_size:
            kernel = np.ones(self.config.window_size) / self.config.window_size
            # Pad para mantener longitud
            padded = np.pad(filtered, (self.config.window_size//2, self.config.window_size//2), mode='edge')
            filtered = np.convolve(padded, kernel, mode='valid')[:len(filtered)]
        
        # Paso 4: Normalización
        if self.config.normalize:
            min_val = np.min(filtered)
            max_val = np.max(filtered)
            if max_val - min_val > 1e-6:
                filtered = (filtered - min_val) / (max_val - min_val) * 2 - 1
        
        self._albedo_result = filtered
        
        # Métricas
        new_variance = np.var(filtered) if len(filtered) > 1 else 0
        if original_variance > 0:
            self.state.noise_removed_percent = (1 - new_variance / original_variance) * 100
        
        self.state.albedo_samples = len(filtered)
        self.state.albedo_duration = time.time() - start
        
        return filtered
    
    def rubedo(
        self, 
        data: Optional[np.ndarray] = None,
        esn: Optional[Any] = None,
        prediction_horizon: int = 1
    ) -> Dict[str, Any]:
        """
        RUBEDO - Fase de Iluminación 🔴
        
        "La Piedra Filosofal transforma el plomo en oro."
        
        Ejecuta la inferencia final usando el ESN entrenado.
        Soporta inferencia de 1 paso o pronóstico multi-paso autoregresivo
        cuando `prediction_horizon > 1`.
        
        Args:
            data: Datos purificados (usa albedo_result si None)
            esn: EchoStateNetwork entrenado para inferencia
            prediction_horizon: Pasos a predecir hacia adelante (>= 1)
            
        Returns:
            Diccionario con:
            - 'gold': La predicción/inferencia (escalar/vector o secuencia multi-paso)
            - 'confidence': Nivel de confianza
            - 'transmutation_complete': bool
        """
        horizon = max(1, int(prediction_horizon))
        start = time.time()
        self._change_phase(AlchemicalPhase.RUBEDO)
        
        # Usar resultado de albedo si no se proporciona
        if data is None:
            if self._albedo_result is None:
                raise ValueError("No hay datos purificados. Ejecuta albedo() primero.")
            data = self._albedo_result
        
        result = {
            'gold': None,
            'confidence': 0.0,
            'transmutation_complete': False,
            'phase': 'RUBEDO'
        }
        
        if esn is not None:
            try:
                # Preparar datos para ESN
                X = data.reshape(-1, 1) if data.ndim == 1 else data
                
                # Predicción sobre la secuencia purificada
                esn.reset()
                predictions = esn.predict(X)
                
                if horizon == 1 or len(predictions) == 0:
                    result['gold'] = predictions[-1] if len(predictions) > 0 else predictions
                else:
                    # Pronóstico multi-paso autoregresivo desde el último estado del reservoir
                    first_step = predictions[-1]
                    if hasattr(esn, 'predict_generative'):
                        future_steps = esn.predict_generative(horizon - 1, first_step)
                        forecast = np.vstack([np.atleast_1d(first_step), future_steps])
                    else:
                        forecast = np.repeat(np.atleast_2d(first_step), horizon, axis=0)
                    result['gold'] = forecast
                    result['forecast'] = forecast
                    result['horizon'] = horizon
                
                # Calcular confianza basada en estabilidad de predicciones
                if len(predictions) > 1:
                    pred_std = np.std(predictions[-10:]) if len(predictions) > 10 else np.std(predictions)
                    result['confidence'] = max(0.0, min(1.0, float(1.0 - pred_std)))
                else:
                    result['confidence'] = 0.5
                    
                result['transmutation_complete'] = True
                
            except (ValueError, RuntimeError, np.linalg.LinAlgError) as e:
                logger.error(f"Error en inferencia ESN durante RUBEDO: {e}")
                result['error'] = str(e)
                result['confidence'] = 0.0
        else:
            # Sin ESN, la "predicción" es simplemente el dato purificado
            result['gold'] = data[-1] if len(data) > 0 else data
            result['confidence'] = 0.5
            result['note'] = "Sin ESN - usando valor purificado como resultado"
        
        self._rubedo_result = result['gold']
        result['prediction'] = result['gold']
        
        # Actualizar estado
        self.state.rubedo_predictions += 1
        self.state.prediction_confidence = result['confidence']
        self.state.rubedo_duration = time.time() - start
        
        # Completar opus
        if result['transmutation_complete']:
            self._change_phase(AlchemicalPhase.OPUS_COMPLETE)
            self.state.transmutation_count += 1
            
            # Guardar en historial
            self._history.append({
                'timestamp': time.time(),
                'samples': self.state.nigredo_samples,
                'noise_removed': self.state.noise_removed_percent,
                'confidence': result['confidence'],
                'durations': {
                    'nigredo': self.state.nigredo_duration,
                    'albedo': self.state.albedo_duration,
                    'rubedo': self.state.rubedo_duration
                }
            })
        
        return result
    
    def transmute(
        self, 
        raw_data: np.ndarray, 
        esn: Optional[Any] = None
    ) -> Dict[str, Any]:
        """
        Ejecuta la transmutación completa en un solo paso.
        
        MATERIA PRIMA → NIGREDO → ALBEDO → RUBEDO → OPUS COMPLETE
        
        Args:
            raw_data: Datos crudos del sensor
            esn: EchoStateNetwork para inferencia
            
        Returns:
            Resultado de la transmutación con el "oro" (predicción)
        """
        # Opus Magnum
        self.nigredo(raw_data)
        self.albedo()
        result = self.rubedo(esn=esn)
        
        # Agregar información de las fases anteriores
        result['phases'] = {
            'nigredo': {
                'samples': self.state.nigredo_samples,
                'duration_ms': self.state.nigredo_duration * 1000
            },
            'albedo': {
                'samples': self.state.albedo_samples,
                'noise_removed_percent': self.state.noise_removed_percent,
                'duration_ms': self.state.albedo_duration * 1000
            },
            'rubedo': {
                'predictions': self.state.rubedo_predictions,
                'confidence': self.state.prediction_confidence,
                'duration_ms': self.state.rubedo_duration * 1000
            }
        }
        
        return result

    # Production Engineering Aliases
    ingest_raw = nigredo
    filter_signal = albedo
    infer = rubedo
    process = transmute
    
    def get_visualization_state(self) -> Dict:
        """
        Obtiene estado formateado para visualización en dashboard.
        
        Returns:
            Diccionario con información de visualización
        """
        phase = self.state.current_phase
        
        # Símbolos y colores por fase
        phase_info = {
            AlchemicalPhase.MATERIA_PRIMA: {'symbol': '🪨', 'color': '#666666', 'name': 'Materia Prima'},
            AlchemicalPhase.NIGREDO: {'symbol': '⚫', 'color': '#1a1a1a', 'name': 'Nigredo'},
            AlchemicalPhase.ALBEDO: {'symbol': '⚪', 'color': '#f0f0f0', 'name': 'Albedo'},
            AlchemicalPhase.CITRINITAS: {'symbol': '🟡', 'color': '#ffd700', 'name': 'Citrinitas'},
            AlchemicalPhase.RUBEDO: {'symbol': '🔴', 'color': '#dc143c', 'name': 'Rubedo'},
            AlchemicalPhase.OPUS_COMPLETE: {'symbol': '✨', 'color': '#ffd700', 'name': 'Opus Complete'}
        }
        
        info = phase_info.get(phase, phase_info[AlchemicalPhase.MATERIA_PRIMA])
        
        # Progreso basado en fase
        progress_map = {
            AlchemicalPhase.MATERIA_PRIMA: 0,
            AlchemicalPhase.NIGREDO: 25,
            AlchemicalPhase.ALBEDO: 50,
            AlchemicalPhase.CITRINITAS: 75,
            AlchemicalPhase.RUBEDO: 90,
            AlchemicalPhase.OPUS_COMPLETE: 100
        }
        
        return {
            'phase': phase.name,
            'symbol': info['symbol'],
            'color': info['color'],
            'display_name': info['name'],
            'progress': progress_map.get(phase, 0),
            'state': self.state.to_dict(),
            'is_complete': phase == AlchemicalPhase.OPUS_COMPLETE
        }
    
    def visualize_ascii(self) -> str:
        """
        Genera visualización ASCII del estado actual.
        
        Returns:
            String con arte ASCII del estado
        """
        phase = self.state.current_phase
        progress = self.get_visualization_state()['progress']
        
        # Barra de progreso
        bar_width = 40
        filled = int(progress / 100 * bar_width)
        bar = '█' * filled + '░' * (bar_width - filled)
        
        # Indicadores de fase
        phases = [
            ('⚫', 'NIGREDO', AlchemicalPhase.NIGREDO),
            ('⚪', 'ALBEDO', AlchemicalPhase.ALBEDO),
            ('🔴', 'RUBEDO', AlchemicalPhase.RUBEDO),
            ('✨', 'OPUS', AlchemicalPhase.OPUS_COMPLETE)
        ]
        
        phase_line = "  "
        for symbol, name, p in phases:
            if phase.value >= p.value:
                phase_line += f"[{symbol}]───"
            else:
                phase_line += f" {symbol} ───"
        
        viz = f"""
╔════════════════════════════════════════════════════════╗
║            ⚗️  TRANSMUTACIÓN ALQUÍMICA  ⚗️              ║
╠════════════════════════════════════════════════════════╣
║                                                        ║
║  {phase_line}                                          ║
║                                                        ║
║  Progreso: [{bar}] {progress}%                         ║
║                                                        ║
║  Fase Actual: {self.get_visualization_state()['display_name']:20s}   ║
║                                                        ║
║  📊 Métricas:                                          ║
║     • Muestras ingresadas: {self.state.nigredo_samples:,}                    ║
║     • Ruido eliminado: {self.state.noise_removed_percent:.1f}%                      ║
║     • Confianza: {self.state.prediction_confidence:.1%}                          ║
║     • Transmutaciones: {self.state.transmutation_count}                         ║
║                                                        ║
╚════════════════════════════════════════════════════════╝
"""
        return viz
    
    def reset(self):
        """Reinicia el pipeline para nueva transmutación."""
        self.state = TransmutationState()
        self.kalman.reset()
        self._materia_prima = None
        self._albedo_result = None
        self._rubedo_result = None
        self._change_phase(AlchemicalPhase.MATERIA_PRIMA)


def demonstrate_alchemy():
    """
    Demostración del Pipeline de Transmutación Alquímica.
    """
    print("=" * 60)
    print("   ⚗️  DEMOSTRACIÓN: TRANSMUTACIÓN ALQUÍMICA  ⚗️")
    print("   'De Plomo en Oro - Opus Magnum'")
    print("=" * 60)
    
    # Crear datos ruidosos simulando sensor (usando API moderna de NumPy)
    rng = np.random.default_rng(42)
    T = 500
    t = np.linspace(0, 10 * np.pi, T)
    
    # Señal limpia subyacente
    clean_signal = np.sin(t) + 0.3 * np.sin(3 * t)
    
    # Agregar "plomo" (ruido pesado)
    noise = rng.standard_normal(T) * 0.5
    outliers = np.zeros(T)
    outlier_indices = rng.choice(T, size=20, replace=False)
    outliers[outlier_indices] = rng.standard_normal(20) * 3
    
    raw_data = clean_signal + noise + outliers
    
    print("\n🪨 MATERIA PRIMA (Datos Crudos):")
    print(f"   Muestras: {len(raw_data)}")
    print(f"   Varianza del ruido: {np.var(noise + outliers):.4f}")
    print(f"   Outliers: {len(outlier_indices)}")
    
    # Crear pipeline
    config = AlchemicalConfig(
        kalman_process_noise=0.01,
        kalman_measurement_noise=0.2,
        remove_outliers=True,
        outlier_threshold=2.5,
        use_moving_average=True,
        window_size=5,
        normalize=True
    )
    
    pipeline = AlchemicalPipeline(config=config)
    
    # FASE 1: NIGREDO
    print("\n⚫ NIGREDO (Putrefacción)...")
    pipeline.nigredo(raw_data)
    print(f"   ✓ {pipeline.state.nigredo_samples} muestras ingresadas")
    print(f"   Tiempo: {pipeline.state.nigredo_duration*1000:.2f}ms")
    
    # FASE 2: ALBEDO
    print("\n⚪ ALBEDO (Purificación)...")
    purified = pipeline.albedo()
    print(f"   ✓ {pipeline.state.albedo_samples} muestras purificadas")
    print(f"   Ruido eliminado: {pipeline.state.noise_removed_percent:.1f}%")
    print(f"   Tiempo: {pipeline.state.albedo_duration*1000:.2f}ms")
    
    # Verificar calidad de purificación
    correlation = np.corrcoef(
        (clean_signal - clean_signal.min()) / (clean_signal.max() - clean_signal.min()) * 2 - 1,
        purified
    )[0, 1]
    print(f"   Correlación con señal original: {correlation:.4f}")
    
    # FASE 3: RUBEDO (sin ESN para demo simple)
    print("\n🔴 RUBEDO (Iluminación)...")
    result = pipeline.rubedo()
    print(f"   ✓ Piedra Filosofal: {result['gold']:.4f}")
    print(f"   Confianza: {result['confidence']:.1%}")
    print(f"   Tiempo: {pipeline.state.rubedo_duration*1000:.2f}ms")
    
    # Visualización
    print(pipeline.visualize_ascii())
    
    # Resumen
    total_time = (
        pipeline.state.nigredo_duration + 
        pipeline.state.albedo_duration + 
        pipeline.state.rubedo_duration
    )
    
    print("\n" + "=" * 60)
    print("   OPUS MAGNUM COMPLETADO")
    print("=" * 60)
    print(f"""
   📊 Resumen:
      • Tiempo total: {total_time*1000:.2f}ms
      • Muestras procesadas: {pipeline.state.nigredo_samples}
      • Ruido eliminado: {pipeline.state.noise_removed_percent:.1f}%
      • Correlación con verdad: {correlation:.4f}
      
   🔮 Interpretación:
      "El plomo (datos ruidosos) ha sido transmutado en oro
       (señal purificada lista para inferencia)."
    """)
    
    return pipeline


# Technical Production Standards (ETL & Sensor Conditioning Pipeline)
PipelinePhase = AlchemicalPhase
ConditioningState = TransmutationState
PipelineConfig = AlchemicalConfig
DataConditioningPipeline = AlchemicalPipeline
SignalConditioningPipeline = AlchemicalPipeline
SensorPipeline = AlchemicalPipeline

if __name__ == "__main__":
    pipeline = demonstrate_alchemy()
