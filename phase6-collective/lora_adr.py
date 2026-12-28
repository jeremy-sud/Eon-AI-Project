"""
Proyecto Eón - Controlador LoRa Adaptive Data Rate (ADR) y Modelo Energético
=============================================================================
(Roadmap Fase 15.4)

Implementa:
1. Cálculo exacto de Time-on-Air (ToA) según Semtech Application Note AN1200.22
   para modulaciones LoRa SF7..SF12, BW 125/250/500 kHz, CR 4/5..4/8.
2. Modelo energético físicamente consistente (mW * ms -> uJ / mJ) basado en
   transceptores SX1262/SX1276 a 3.3V y verificación de ciclo de trabajo EU868 (1%).
3. Controlador ADR (Adaptive Data Rate) conforme a LoRaWAN 1.0.4: ajusta
   dinámicamente Spreading Factor (SF7..SF12) y potencia TX (2..20 dBm) a partir
   del margen de SNR y pérdida de paquetes para minimizar energía de transmisión.

(c) 2024-2026 SenseLab - Build with Sense
"""

from collections import deque
from dataclasses import dataclass
import math
from typing import Deque, Dict, Optional

# SNR mínimo de demodulación por Spreading Factor (Semtech SX1262/SX1276 datasheet)
LORA_REQUIRED_SNR_DB: Dict[int, float] = {
    7: -7.5,
    8: -10.0,
    9: -12.5,
    10: -15.0,
    11: -17.5,
    12: -20.0,
}

# Consumo típico de corriente TX (mA @ 3.3V, SX1262 con regulador DC-DC)
# Interpolado linealmente entre puntos de hoja de datos
_TX_POWER_CURRENT_MA: Dict[int, float] = {
    2: 22.0,
    5: 27.0,
    8: 34.0,
    11: 42.0,
    14: 55.0,
    17: 82.0,
    20: 118.0,
}


@dataclass(frozen=True)
class LoRaLinkConfig:
    """Configuración física de un enlace LoRa."""

    spreading_factor: int = 7        # SF7 .. SF12
    bandwidth_hz: int = 125_000      # 125000, 250000 o 500000 Hz
    coding_rate: int = 1             # 1 -> 4/5, 2 -> 4/6, 3 -> 4/7, 4 -> 4/8
    tx_power_dbm: int = 14           # 2 .. 20 dBm
    preamble_symbols: int = 8
    crc_enabled: bool = True
    implicit_header: bool = False


def compute_lora_airtime_ms(payload_bytes: int, config: LoRaLinkConfig) -> float:
    """
    Calcula el Time-on-Air (ms) exacto según Semtech AN1200.22.

    Args:
        payload_bytes: Tamaño del payload PHY en bytes (>= 0).
        config: Parámetros de modulación LoRa.

    Returns:
        Duración total de la trama en el aire en milisegundos.
    """
    sf = config.spreading_factor
    if sf < 7 or sf > 12:
        raise ValueError(f"spreading_factor debe estar en [7, 12], recibido {sf}")
    if config.bandwidth_hz not in (125_000, 250_000, 500_000):
        raise ValueError(f"bandwidth_hz no estándar: {config.bandwidth_hz}")
    if config.coding_rate not in (1, 2, 3, 4):
        raise ValueError(f"coding_rate debe estar en 1..4 (4/5..4/8), recibido {config.coding_rate}")
    if payload_bytes < 0:
        raise ValueError("payload_bytes debe ser >= 0")

    t_sym_ms = (2 ** sf) / float(config.bandwidth_hz) * 1000.0
    t_preamble_ms = (config.preamble_symbols + 4.25) * t_sym_ms

    # Low Data Rate Optimization obligatorio cuando T_sym >= 16 ms (SF11/12 @ 125 kHz)
    de = 1 if t_sym_ms >= 16.0 else 0
    ih = 1 if config.implicit_header else 0
    crc = 1 if config.crc_enabled else 0

    num = 8 * payload_bytes - 4 * sf + 28 + 16 * crc - 20 * ih
    den = 4 * (sf - 2 * de)
    blocks = max(math.ceil(num / den), 0)
    n_payload_sym = 8 + blocks * (config.coding_rate + 4)

    return t_preamble_ms + n_payload_sym * t_sym_ms


def tx_power_dc_mw(tx_power_dbm: int, supply_voltage_v: float = 3.3) -> float:
    """Estima la potencia DC consumida por el transceptor (mW) para un nivel dBm."""
    pts = sorted(_TX_POWER_CURRENT_MA.items())
    if tx_power_dbm <= pts[0][0]:
        current_ma = pts[0][1]
    elif tx_power_dbm >= pts[-1][0]:
        current_ma = pts[-1][1]
    else:
        current_ma = pts[-1][1]
        for (p0, c0), (p1, c1) in zip(pts[:-1], pts[1:]):
            if p0 <= tx_power_dbm <= p1:
                t = (tx_power_dbm - p0) / float(p1 - p0)
                current_ma = c0 + t * (c1 - c0)
                break
    return current_ma * supply_voltage_v


def compute_tx_energy_mj(
    payload_bytes: int,
    config: LoRaLinkConfig,
    supply_voltage_v: float = 3.3,
) -> Dict[str, float]:
    """
    Calcula energía de transmisión por paquete en mJ y uJ con verificación dimensional:
        E (uJ) = P (mW) * t (ms)
        E (mJ) = P (mW) * t (ms) / 1000
    """
    toa_ms = compute_lora_airtime_ms(payload_bytes, config)
    power_mw = tx_power_dc_mw(config.tx_power_dbm, supply_voltage_v=supply_voltage_v)
    energy_uj = power_mw * toa_ms
    energy_mj = energy_uj / 1000.0
    # Intervalo mínimo bajo restricción EU868 de 1% duty cycle
    min_interval_s = (toa_ms / 1000.0) / 0.01

    return {
        "payload_bytes": float(payload_bytes),
        "airtime_ms": float(toa_ms),
        "tx_power_dc_mw": float(power_mw),
        "energy_uj": float(energy_uj),
        "energy_mj": float(energy_mj),
        "eu868_min_interval_s": float(min_interval_s),
    }


class LoRaADRController:
    """
    Controlador Adaptive Data Rate (ADR) para nodos Eón sobre LoRa/LoRaWAN.

    Mantiene una ventana deslizante de mediciones de enlace (SNR, ACK) y ajusta
    SF (7..12) y potencia TX (2..20 dBm) para lograr la mínima energía por paquete
    conservando un margen de seguridad configurable (`margin_db`, default 10 dB).
    """

    def __init__(
        self,
        initial_sf: int = 10,
        initial_tx_power_dbm: int = 14,
        bandwidth_hz: int = 125_000,
        coding_rate: int = 1,
        margin_db: float = 10.0,
        window_size: int = 8,
        min_sf: int = 7,
        max_sf: int = 12,
        min_tx_power_dbm: int = 2,
        max_tx_power_dbm: int = 20,
    ) -> None:
        if not (7 <= min_sf <= initial_sf <= max_sf <= 12):
            raise ValueError("Rango de SF inválido (debe cumplir 7 <= min <= init <= max <= 12)")
        if not (2 <= min_tx_power_dbm <= initial_tx_power_dbm <= max_tx_power_dbm <= 20):
            raise ValueError("Rango de potencia TX inválido (2..20 dBm)")

        self.sf = initial_sf
        self.tx_power_dbm = initial_tx_power_dbm
        self.bandwidth_hz = bandwidth_hz
        self.coding_rate = coding_rate
        self.margin_db = float(margin_db)
        self.window_size = int(window_size)
        self.min_sf = min_sf
        self.max_sf = max_sf
        self.min_tx_power_dbm = min_tx_power_dbm
        self.max_tx_power_dbm = max_tx_power_dbm

        self._snr_window: Deque[float] = deque(maxlen=window_size)
        self._consecutive_losses: int = 0
        self.adjustments: int = 0

    @property
    def current_config(self) -> LoRaLinkConfig:
        return LoRaLinkConfig(
            spreading_factor=self.sf,
            bandwidth_hz=self.bandwidth_hz,
            coding_rate=self.coding_rate,
            tx_power_dbm=self.tx_power_dbm,
        )

    def observe(
        self,
        snr_db: Optional[float],
        ack_received: bool = True,
    ) -> LoRaLinkConfig:
        """
        Registra el resultado de una transmisión y aplica control ADR.

        - Si se pierden >= 2 paquetes consecutivos: sube potencia TX y luego SF
          para recuperar el enlace inmediatamente (ADR_ACK_LIMIT recovery).
        - Si hay suficiente margen positivo de SNR: reduce SF primero (máximo
          ahorro de Time-on-Air), y una vez en min_sf reduce potencia TX en pasos de 3 dB.
        - Si el margen es negativo: incrementa potencia TX primero y luego SF.
        """
        if not ack_received or snr_db is None:
            self._consecutive_losses += 1
            if self._consecutive_losses >= 2:
                self._step_up_robustness()
                self._snr_window.clear()
            return self.current_config

        self._consecutive_losses = 0
        self._snr_window.append(float(snr_db))

        # Esperar al menos 3 muestras antes de optimizar hacia abajo (evita oscilación)
        if len(self._snr_window) < min(3, self.window_size):
            # Si el margen instantáneo ya es crítico, reaccionar sin esperar
            req = LORA_REQUIRED_SNR_DB[self.sf]
            if float(snr_db) - req < 2.0:
                self._step_up_robustness()
                self._snr_window.clear()
            return self.current_config

        # Margen conservador basado en el promedio de la ventana (más robusto que max)
        snr_ref = sum(self._snr_window) / len(self._snr_window)
        req_snr = LORA_REQUIRED_SNR_DB[self.sf]
        snr_margin = snr_ref - req_snr - self.margin_db

        # Pasos discretos (~3 dB por paso de SF o de potencia)
        n_steps = int(snr_margin // 3.0)

        if n_steps >= 1:
            self._step_down_energy(n_steps)
            self._snr_window.clear()
        elif snr_margin < -3.0:
            self._step_up_robustness()
            self._snr_window.clear()

        return self.current_config

    def _step_down_energy(self, steps: int) -> None:
        """Reduce SF primero (recorte exponencial de airtime), luego potencia TX."""
        changed = False
        remaining = steps
        while remaining > 0 and self.sf > self.min_sf:
            self.sf -= 1
            remaining -= 1
            changed = True
        while remaining > 0 and self.tx_power_dbm > self.min_tx_power_dbm:
            self.tx_power_dbm = max(self.min_tx_power_dbm, self.tx_power_dbm - 3)
            remaining -= 1
            changed = True
        if changed:
            self.adjustments += 1

    def _step_up_robustness(self) -> None:
        """Sube potencia TX primero (sin aumentar airtime), luego sube SF."""
        changed = False
        if self.tx_power_dbm < self.max_tx_power_dbm:
            self.tx_power_dbm = min(self.max_tx_power_dbm, self.tx_power_dbm + 3)
            changed = True
        elif self.sf < self.max_sf:
            self.sf += 1
            changed = True
        if changed:
            self.adjustments += 1

    def packet_metrics(self, payload_bytes: int) -> Dict[str, float]:
        """Retorna métricas de airtime y energía con la configuración ADR actual."""
        m = compute_tx_energy_mj(payload_bytes, self.current_config)
        m["sf"] = float(self.sf)
        m["tx_power_dbm"] = float(self.tx_power_dbm)
        return m
