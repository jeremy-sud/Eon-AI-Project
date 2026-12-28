"""Módulo común para el protocolo Eón 1-Bit.

Este módulo define el formato del paquete, la codificación y la decodificación
que deben ser usados por los nodos Python, el bridge WebSocket/MQTT y los
clientes de hardware.
"""

import struct
from typing import Any, Dict, Iterable, List, Optional

PACKET_MAGIC = b"EON"
HEADER_SIZE = 14

PACKET_TYPES = {
    'SYNC': 1,
    'REQ': 2,
    'ACK': 3,
    'PING': 4,
    'STATUS': 5,
    'DELTA_SYNC': 6,
}
PACKET_TYPE_NAMES = {v: k for k, v in PACKET_TYPES.items()}

DELTA_MODE_RAW = 0x00
DELTA_MODE_RLE = 0x01


def compute_optimal_1bit_scale(weights: Iterable[float]) -> float:
    """
    Calcula la escala óptima L1/MSE para cuantización binaria 1-bit:
        alpha* = argmin_alpha ||w - alpha * sign(w)||_2^2 = (1 / N) * sum(|w_i|).
    """
    vals = [abs(float(w)) for w in weights]
    if not vals:
        return 0.0
    return sum(vals) / len(vals)


def _encode_varint(value: int, out: bytearray) -> None:
    """Codifica un entero no negativo en LEB128 sin signo."""
    v = int(value)
    while True:
        byte = v & 0x7F
        v >>= 7
        if v:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break


def _decode_varint(buf: bytes, offset: int) -> Optional[tuple]:
    """Decodifica LEB128 sin signo. Retorna (value, next_offset) o None si truncado."""
    result = 0
    shift = 0
    pos = offset
    n = len(buf)
    while pos < n:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return result, pos
        shift += 7
        if shift > 35:
            return None
    return None


def _payload_size_for_count(count: int) -> int:
    return (count + 7) // 8


def _pack_signs(weights: Iterable[float]) -> bytes:
    values = list(weights)
    count = len(values)
    payload = bytearray(_payload_size_for_count(count))

    for i, value in enumerate(values):
        if value >= 0:
            byte_idx = i // 8
            bit_idx = 7 - (i % 8)
            payload[byte_idx] |= 1 << bit_idx

    return bytes(payload)


def _unpack_signs(payload: bytes, count: int) -> List[int]:
    signs: List[int] = []
    total_bits = count
    for byte in payload:
        for bit_position in range(7, -1, -1):
            if len(signs) >= total_bits:
                break
            signs.append((byte >> bit_position) & 1)
    return signs


def encode_1bit_packet(
    weights: Iterable[float],
    seed: int,
    scale: float = 0.5,
    ptype: int = PACKET_TYPES['SYNC'],
) -> bytes:
    """Codifica un paquete binario del protocolo 1-bit."""
    values = list(weights)
    payload = _pack_signs(values)
    count = len(values)

    header = bytearray()
    header.extend(PACKET_MAGIC)
    header.append(ptype)
    header.extend(struct.pack(">I", seed))
    header.extend(struct.pack(">H", count))
    header.extend(struct.pack(">f", float(scale)))
    return bytes(header) + payload


def decode_1bit_packet(data: bytes) -> Optional[Dict[str, Any]]:
    """Decodifica un paquete binario del protocolo 1-bit."""
    if len(data) < HEADER_SIZE:
        return None

    try:
        magic = data[0:3]
        if magic != PACKET_MAGIC:
            return None

        ptype = data[3]
        seed = struct.unpack(">I", data[4:8])[0]
        count = struct.unpack(">H", data[8:10])[0]
        scale = struct.unpack(">f", data[10:14])[0]
        payload = data[HEADER_SIZE:]

        expected_payload_len = _payload_size_for_count(count)
        if len(payload) != expected_payload_len:
            return None

        signs = _unpack_signs(payload, count)
        weights = [scale if bit else -scale for bit in signs]

        return {
            'magic': magic.decode('ascii'),
            'type': ptype,
            'type_name': PACKET_TYPE_NAMES.get(ptype, 'UNKNOWN'),
            'seed': seed,
            'count': count,
            'scale': scale,
            'payload': payload,
            'weights': weights,
            'original_size': count * 4,
            'compressed_size': len(data),
            'compression_ratio': round((count * 4) / len(data), 2),
        }

    except (struct.error, UnicodeDecodeError, ValueError):
        return None


def validate_packet(data: bytes) -> bool:
    """Valida un paquete 1-bit sin necesidad de decodificarlo por completo."""
    if len(data) < HEADER_SIZE:
        return False
    if data[0:3] != PACKET_MAGIC:
        return False
    try:
        count = struct.unpack(">H", data[8:10])[0]
    except struct.error:
        return False
    payload_len = len(data) - HEADER_SIZE
    return payload_len == _payload_size_for_count(count)


def merge_weights(local: 'numpy.ndarray', external: Iterable[float], ratio: float = 0.5):
    """Mezcla pesos locales y externos con un ratio ponderado."""
    import numpy as np

    external_arr = np.array(external, dtype=float)
    if external_arr.shape != local.shape:
        external_arr = external_arr.reshape(local.shape)
    return local * (1 - ratio) + external_arr * ratio


# ============================================================
# COMPRESIÓN DELTA-RLE SOBRE MÁSCARA XOR 1-BIT (ROADMAP 15.1)
# ============================================================

def encode_delta_rle_payload(
    prev_packed: bytes,
    new_packed: bytes,
    count: int,
) -> bytes:
    """
    Codifica la diferencia entre dos payloads 1-bit MSB-first mediante
    máscara XOR + Run-Length / Gap Varint (LEB128).

    Formato compatible bit-a-bit con `encode_delta_rle_1bit()` en C:
    - Modo DELTA_MODE_RLE (0x01):
        [0x01][varint(k)][varint(gap_0)]...[varint(gap_{k-1})]
      donde gap_0 = idx_0 y gap_m = idx_m - idx_{m-1} - 1.
    - Modo DELTA_MODE_RAW (0x00) (fallback automático si RLE no reduce tamaño):
        [0x00][new_packed]
    """
    expected_bytes = _payload_size_for_count(count)
    if len(prev_packed) != expected_bytes or len(new_packed) != expected_bytes:
        raise ValueError(
            f"Tamaño de payload inválido: esperado {expected_bytes} B para count={count}"
        )

    flipped_indices: List[int] = []
    for i in range(count):
        byte_idx = i // 8
        bit_mask = 1 << (7 - (i % 8))
        if (prev_packed[byte_idx] ^ new_packed[byte_idx]) & bit_mask:
            flipped_indices.append(i)

    rle_buf = bytearray([DELTA_MODE_RLE])
    _encode_varint(len(flipped_indices), rle_buf)
    prev_idx = -1
    for idx in flipped_indices:
        gap = idx - prev_idx - 1
        _encode_varint(gap, rle_buf)
        prev_idx = idx

    raw_size = 1 + expected_bytes
    if len(rle_buf) <= raw_size:
        return bytes(rle_buf)
    return bytes([DELTA_MODE_RAW]) + new_packed


def decode_delta_rle_payload(
    prev_packed: bytes,
    delta_payload: bytes,
    count: int,
) -> Optional[bytes]:
    """Reconstruye el payload 1-bit MSB-first a partir del previo y el delta RLE."""
    expected_bytes = _payload_size_for_count(count)
    if len(prev_packed) != expected_bytes or len(delta_payload) < 1:
        return None

    mode = delta_payload[0]
    if mode == DELTA_MODE_RAW:
        raw = delta_payload[1:]
        if len(raw) != expected_bytes:
            return None
        return bytes(raw)

    if mode != DELTA_MODE_RLE:
        return None

    parsed = _decode_varint(delta_payload, 1)
    if parsed is None:
        return None
    k, pos = parsed
    if k > count:
        return None

    out = bytearray(prev_packed)
    idx = -1
    for _ in range(k):
        gap_parsed = _decode_varint(delta_payload, pos)
        if gap_parsed is None:
            return None
        gap, pos = gap_parsed
        idx += gap + 1
        if idx < 0 or idx >= count:
            return None
        byte_idx = idx // 8
        bit_mask = 1 << (7 - (idx % 8))
        out[byte_idx] ^= bit_mask

    if pos != len(delta_payload):
        return None
    return bytes(out)


def encode_delta_rle_packet(
    prev_weights: Iterable[float],
    new_weights: Iterable[float],
    seed: int,
    scale: Optional[float] = None,
) -> bytes:
    """
    Empaqueta un delta 1-bit RLE con la cabecera canónica de 14 bytes (ptype=DELTA_SYNC).
    Si `scale` es None, calcula automáticamente alpha* = (1/N) * sum(|w_i|).
    """
    prev_list = list(prev_weights)
    new_list = list(new_weights)
    if len(prev_list) != len(new_list):
        raise ValueError("prev_weights y new_weights deben tener la misma longitud")

    count = len(new_list)
    eff_scale = compute_optimal_1bit_scale(new_list) if scale is None else float(scale)

    prev_packed = _pack_signs(prev_list)
    new_packed = _pack_signs(new_list)
    delta_payload = encode_delta_rle_payload(prev_packed, new_packed, count)

    header = bytearray()
    header.extend(PACKET_MAGIC)
    header.append(PACKET_TYPES['DELTA_SYNC'])
    header.extend(struct.pack(">I", seed))
    header.extend(struct.pack(">H", count))
    header.extend(struct.pack(">f", eff_scale))
    return bytes(header) + delta_payload


def decode_delta_rle_packet(
    data: bytes,
    prev_weights: Iterable[float],
) -> Optional[Dict[str, Any]]:
    """Decodifica un paquete DELTA_SYNC usando los pesos previos del par."""
    if len(data) < HEADER_SIZE + 1:
        return None

    try:
        magic = data[0:3]
        if magic != PACKET_MAGIC:
            return None
        ptype = data[3]
        if ptype != PACKET_TYPES['DELTA_SYNC']:
            return None

        seed = struct.unpack(">I", data[4:8])[0]
        count = struct.unpack(">H", data[8:10])[0]
        scale = struct.unpack(">f", data[10:14])[0]
        delta_payload = data[HEADER_SIZE:]

        prev_list = list(prev_weights)
        if len(prev_list) != count:
            return None

        prev_packed = _pack_signs(prev_list)
        new_packed = decode_delta_rle_payload(prev_packed, delta_payload, count)
        if new_packed is None:
            return None

        signs = _unpack_signs(new_packed, count)
        weights = [scale if bit else -scale for bit in signs]

        flips = sum(
            bin(a ^ b).count("1") for a, b in zip(prev_packed, new_packed)
        )
        full_1bit_payload = _payload_size_for_count(count)
        return {
            'magic': magic.decode('ascii'),
            'type': ptype,
            'type_name': PACKET_TYPE_NAMES.get(ptype, 'UNKNOWN'),
            'seed': seed,
            'count': count,
            'scale': scale,
            'mode': 'RLE' if delta_payload[0] == DELTA_MODE_RLE else 'RAW',
            'flips': flips,
            'payload': delta_payload,
            'packed_bits': new_packed,
            'weights': weights,
            'delta_payload_bytes': len(delta_payload),
            'full_1bit_payload_bytes': full_1bit_payload,
            'compressed_size': len(data),
            'original_size': count * 4,
            'compression_ratio': round((count * 4) / len(data), 2),
        }
    except (struct.error, UnicodeDecodeError, ValueError):
        return None
