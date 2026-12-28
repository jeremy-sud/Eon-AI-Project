"""
Proyecto Eón - Simulador Bit-Exacto de Punto Fijo (Python <-> C99)
==================================================================
(Roadmap Fase 16.2)

Replica con precisión exacta de 0 LSB la aritmética entera (int16/int32/int64)
del motor embebido generado por `eon2c` (y `libAeon` / `libAeon_bfp`):
- Punto fijo Q8.8 (`scale = 256`, Padé [5/4] `tanh`) y Q1.14 (`scale = 16384`,
  Padé [5/4] + reducción de rango exacta `tanh(2z) = 2t/(1+t^2)`).
- Exponentes de bloque compartidos (Block Floating Point) para `W_in`,
  `W_reservoir` (almacenada en formato disperso CSR) y `W_out`.
- Acumulación en `int64` con un único desplazamiento redondeado simétricamente
  (`round_shift`) idéntico al código C99 generado.

Garantía verificable:
    max_t |y_q_python(t) - y_q_c99(t)| == 0   (discrepancia estricta de 0 LSB)

(c) 2024-2026 SenseLab - Build with Sense
"""

from dataclasses import dataclass
import math
from typing import Dict, List, Optional, Tuple
import numpy as np


def _round_shift(acc: int, shift: int) -> int:
    """Desplazamiento aritmético simétrico bit-idéntico al C99 generado."""
    if shift == 0:
        return int(acc)
    if shift < 0:
        return int(acc) << (-shift)
    half = 1 << (shift - 1)
    if acc >= 0:
        return (int(acc) + half) >> shift
    return -(((-int(acc)) + half) >> shift)


def _div_round(num: int, den: int) -> int:
    """División entera simétrica redondeada al entero más cercano (den > 0)."""
    half = den >> 1
    if num >= 0:
        return (num + half) // den
    return -(((-num) + half) // den)


def _clamp_i16(v: int) -> int:
    if v > 32767:
        return 32767
    if v < -32768:
        return -32768
    return int(v)


def _clamp_i32(v: int) -> int:
    if v > 2147483647:
        return 2147483647
    if v < -2147483648:
        return -2147483648
    return int(v)


def float_to_fixed_i16(x: float, frac_bits: int) -> int:
    """Convierte float -> int16 con redondeo simétrico al entero más cercano."""
    scale = float(1 << frac_bits)
    scaled = float(x) * scale
    if scaled >= 32767.0:
        return 32767
    if scaled <= -32768.0:
        return -32768
    q = int(scaled + 0.5) if scaled >= 0.0 else int(scaled - 0.5)
    return _clamp_i16(q)


def tanh_q88_exact(x_q8: int) -> int:
    """Padé [5/4] en Q8.8 idéntico bit-a-bit a libAeon.c / eon2c."""
    if x_q8 >= 896:
        return 256
    if x_q8 <= -896:
        return -256

    u = x_q8 * x_q8
    s2 = 65536
    s4 = 4294967296
    num = x_q8 * (945 * s4 + 105 * s2 * u + u * u)
    den = 945 * s4 + 420 * s2 * u + 15 * u * u
    res = _div_round(num, den)
    if res > 256:
        return 256
    if res < -256:
        return -256
    return res


def tanh_q14_exact(x_q14: int) -> int:
    """Padé [5/4] + reducción de rango en Q1.14 idéntico bit-a-bit a libAeon_bfp.c / eon2c."""
    if x_q14 >= 95027:
        return 16384
    if x_q14 <= -95027:
        return -16384

    halvings = 0
    z = int(x_q14)
    while z > 24576 or z < -24576:
        z = ((z + 1) >> 1) if z >= 0 else -(((-z) + 1) >> 1)
        halvings += 1

    s = 16384
    s2 = 268435456
    u = (z * z + 8192) >> 14
    num = z * (945 * s2 + 105 * s * u + u * u)
    den = 945 * s2 + 420 * s * u + 15 * u * u
    t = _div_round(num, den)

    for _ in range(halvings):
        d = s2 + t * t
        n = 2 * t * s2
        t = _div_round(n, d)

    if t > s:
        return s
    if t < -s:
        return -s
    return t


def compute_bfp_exponent(matrix: np.ndarray, frac_bits: int) -> int:
    """
    Calcula el exponente entero de bloque compartido `exp` tal que todos los
    elementos de `matrix * 2^(-exp)` caben en int16 Q(15-frac_bits).frac_bits
    aprovechando al máximo los bits de resolución sin saturación.
    """
    max_abs = float(np.max(np.abs(matrix))) if matrix.size > 0 else 0.0
    if max_abs <= 1e-12:
        return 0
    # Margen de seguridad del 97% sobre el máximo representable en int16
    max_repr = (32767.0 / float(1 << frac_bits)) * 0.97
    exp_val = math.ceil(math.log2(max_abs / max_repr))
    return max(-12, min(12, int(exp_val)))


@dataclass
class QuantizedESNModel:
    """Representación cuantizada determinista compartida entre simulador y eon2c."""

    precision: str  # 'q8.8' o 'q1.14'
    frac_bits: int
    n_inputs: int
    n_reservoir: int
    n_outputs: int
    leak_rate_q: int
    exp_in: int
    exp_res: int
    exp_out: int
    W_in_q: List[int]        # row-major (n_reservoir * n_inputs)
    W_res_row_ptr: List[int] # CSR (n_reservoir + 1)
    W_res_col_idx: List[int] # CSR (nnz,)
    W_res_val_q: List[int]   # CSR (nnz,)
    W_out_q: List[int]       # row-major (n_outputs * n_reservoir)

    @property
    def scale(self) -> int:
        return 1 << self.frac_bits

    @property
    def nnz(self) -> int:
        return len(self.W_res_val_q)

    def footprint_bytes(self) -> Dict[str, int]:
        """Calcula huella exacta en Flash ROM (const) y SRAM persistente."""
        w_in_bytes = len(self.W_in_q) * 2
        w_res_bytes = (
            len(self.W_res_row_ptr) * 2
            + max(1, len(self.W_res_col_idx)) * 2
            + max(1, len(self.W_res_val_q)) * 2
        )
        w_out_bytes = len(self.W_out_q) * 2
        flash_total = w_in_bytes + w_res_bytes + w_out_bytes
        sram_state = self.n_reservoir * 2
        sram_stack_scratch = self.n_reservoir * 2
        return {
            "flash_w_in_bytes": w_in_bytes,
            "flash_w_res_csr_bytes": w_res_bytes,
            "flash_w_out_bytes": w_out_bytes,
            "flash_total_bytes": flash_total,
            "sram_persistent_bytes": sram_state,
            "sram_peak_bytes": sram_state + sram_stack_scratch,
        }


def quantize_esn_for_c(
    esn,
    precision: str = "q1.14",
    zero_threshold: float = 0.0,
) -> QuantizedESNModel:
    """
    Cuantiza un `EchoStateNetwork` entrenado a `QuantizedESNModel` con formato
    CSR disperso para `W_reservoir` y exponentes de bloque BFP exactos.
    """
    if precision not in ("q8.8", "q1.14"):
        raise ValueError(f"precision debe ser 'q8.8' o 'q1.14', recibido '{precision}'")
    if getattr(esn, "W_out", None) is None:
        raise ValueError("El EchoStateNetwork debe estar entrenado (W_out != None)")

    frac_bits = 8 if precision == "q8.8" else 14
    scale = 1 << frac_bits

    W_in = np.asarray(esn.W_in, dtype=np.float64)
    W_res = np.asarray(esn.W_reservoir, dtype=np.float64)
    W_out_raw = np.asarray(esn.W_out, dtype=np.float64)

    n_reservoir, n_inputs = W_in.shape
    if W_out_raw.shape[0] == n_reservoir:
        # EchoStateNetwork guarda W_out como (n_reservoir, n_outputs) -> transponer a (n_outputs, n_reservoir)
        W_out = W_out_raw.T
    elif W_out_raw.shape[1] == n_reservoir:
        W_out = W_out_raw
    else:
        raise ValueError(
            f"Forma incompatible de W_out {W_out_raw.shape} para n_reservoir={n_reservoir}"
        )
    n_outputs = W_out.shape[0]

    exp_in = compute_bfp_exponent(W_in, frac_bits)
    exp_res = compute_bfp_exponent(W_res, frac_bits)
    exp_out = compute_bfp_exponent(W_out, frac_bits)

    inv_in = math.ldexp(1.0, -exp_in)
    inv_res = math.ldexp(1.0, -exp_res)
    inv_out = math.ldexp(1.0, -exp_out)

    W_in_q = [
        float_to_fixed_i16(float(W_in[i, j]) * inv_in, frac_bits)
        for i in range(n_reservoir)
        for j in range(n_inputs)
    ]

    row_ptr: List[int] = [0]
    col_idx: List[int] = []
    val_q: List[int] = []
    for i in range(n_reservoir):
        for j in range(n_reservoir):
            w = float(W_res[i, j])
            if abs(w) > zero_threshold:
                q = float_to_fixed_i16(w * inv_res, frac_bits)
                if q != 0:
                    col_idx.append(j)
                    val_q.append(q)
        row_ptr.append(len(val_q))

    W_out_q = [
        float_to_fixed_i16(float(W_out[o, i]) * inv_out, frac_bits)
        for o in range(n_outputs)
        for i in range(n_reservoir)
    ]

    leak = float(getattr(esn, "leak_rate", 1.0))
    leak = max(0.0, min(1.0, leak))
    leak_q = max(1, min(scale, int(round(leak * scale))))

    return QuantizedESNModel(
        precision=precision,
        frac_bits=frac_bits,
        n_inputs=n_inputs,
        n_reservoir=n_reservoir,
        n_outputs=n_outputs,
        leak_rate_q=leak_q,
        exp_in=exp_in,
        exp_res=exp_res,
        exp_out=exp_out,
        W_in_q=W_in_q,
        W_res_row_ptr=row_ptr,
        W_res_col_idx=col_idx,
        W_res_val_q=val_q,
        W_out_q=W_out_q,
    )


class BitExactESNSimulator:
    """
    Simulador entero bit-exacto en Python que reproduce instrucción por
    instrucción la ejecución en hardware del código C99 generado por `eon2c`.
    """

    def __init__(self, model: QuantizedESNModel) -> None:
        self.model = model
        self.state: List[int] = [0] * model.n_reservoir
        self._tanh = tanh_q88_exact if model.precision == "q8.8" else tanh_q14_exact

    @classmethod
    def from_esn(
        cls,
        esn,
        precision: str = "q1.14",
        zero_threshold: float = 0.0,
    ) -> "BitExactESNSimulator":
        model = quantize_esn_for_c(esn, precision=precision, zero_threshold=zero_threshold)
        return cls(model)

    def reset(self) -> None:
        self.state = [0] * self.model.n_reservoir

    def step_fixed(self, input_q: List[int]) -> List[int]:
        """
        Ejecuta un paso en aritmética entera exacta.

        Args:
            input_q: Lista de `n_inputs` enteros int16 en Q(15-F).F.

        Returns:
            Lista de `n_outputs` enteros int32 en unidades fijas de 1/SCALE.
        """
        m = self.model
        if len(input_q) != m.n_inputs:
            raise ValueError(f"Esperados {m.n_inputs} inputs, recibidos {len(input_q)}")

        u_q = [_clamp_i16(int(v)) for v in input_q]
        next_state = [0] * m.n_reservoir
        shift_in = m.frac_bits - m.exp_in
        shift_res = m.frac_bits - m.exp_res
        shift_out = m.frac_bits - m.exp_out
        scale = m.scale
        one_minus_leak = scale - m.leak_rate_q

        for i in range(m.n_reservoir):
            acc_in = 0
            in_base = i * m.n_inputs
            for j in range(m.n_inputs):
                acc_in += m.W_in_q[in_base + j] * u_q[j]
            pre_in = _clamp_i32(_round_shift(acc_in, shift_in))

            acc_res = 0
            start = m.W_res_row_ptr[i]
            end = m.W_res_row_ptr[i + 1]
            for k in range(start, end):
                acc_res += m.W_res_val_q[k] * self.state[m.W_res_col_idx[k]]
            pre_res = _clamp_i32(_round_shift(acc_res, shift_res))

            act = self._tanh(_clamp_i32(pre_in + pre_res))
            if m.leak_rate_q == scale:
                next_state[i] = act
            else:
                blend = one_minus_leak * self.state[i] + m.leak_rate_q * act
                next_state[i] = _clamp_i16(_round_shift(blend, m.frac_bits))

        self.state = next_state

        out_q: List[int] = []
        for o in range(m.n_outputs):
            acc_out = 0
            out_base = o * m.n_reservoir
            for i in range(m.n_reservoir):
                acc_out += m.W_out_q[out_base + i] * self.state[i]
            out_q.append(_clamp_i32(_round_shift(acc_out, shift_out)))

        return out_q

    def predict_fixed(
        self, inputs_float: np.ndarray, reset_state: bool = True
    ) -> Tuple[np.ndarray, np.ndarray]:
        """
        Cuantiza entradas float y ejecuta inferencia bit-exacta.

        Returns:
            Tuple (outputs_fixed_int32, outputs_float64) de forma (T, n_outputs).
        """
        X = np.asarray(inputs_float, dtype=np.float64)
        if X.ndim == 1:
            X = X.reshape(-1, 1)
        if reset_state:
            self.reset()

        T = X.shape[0]
        m = self.model
        out_q = np.zeros((T, m.n_outputs), dtype=np.int32)
        for t in range(T):
            u_q = [float_to_fixed_i16(float(X[t, j]), m.frac_bits) for j in range(m.n_inputs)]
            out_q[t] = self.step_fixed(u_q)

        out_f = out_q.astype(np.float64) / float(m.scale)
        return out_q, out_f

    def compare_with_float_esn(
        self, esn, inputs: np.ndarray, washout: int = 0
    ) -> Dict[str, float]:
        """Compara la salida del simulador bit-exacto contra el ESN float64 original."""
        X = np.asarray(inputs, dtype=np.float64)
        if X.ndim == 1:
            X = X.reshape(-1, 1)

        y_ref = esn.predict(X, reset_state=True)
        _, y_sim = self.predict_fixed(X, reset_state=True)

        diff = y_ref[washout:] - y_sim[washout:]
        mse = float(np.mean(diff ** 2))
        max_abs = float(np.max(np.abs(diff))) if diff.size > 0 else 0.0
        ref_var = float(np.var(y_ref[washout:]))
        nmse = mse / max(ref_var, 1e-12)
        return {
            "precision": self.model.precision,
            "mse_vs_float64": mse,
            "nmse_vs_float64": nmse,
            "max_abs_error": max_abs,
        }
