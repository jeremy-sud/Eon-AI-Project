"""
Tests Matemáticos de Regresión del Núcleo — Proyecto Eón (v2.5)
================================================================

Verifica rigurosamente las propiedades, invariantes y teoremas matemáticos
de las mejoras implementadas en el núcleo:
- Iteración de Arnoldi en subespacios de Krylov para eigenvalores complejos
- Cota superior espectral de Gershgorin / Schur
- Radio espectral efectivo para Leaky-Integrator ESN (Jaeger et al., 2007)
- Selección automática Tikhonov GCV-SVD (Golub, Heath & Wahba, 1979)
- Exponente Máximo y Espectro de Lyapunov exactos (Benettin QR)
- Capacidad de Memoria insesgada (Jaeger) y autocorrelación FFT Wiener-Khinchin
- Anti-windup en U-D Factorized RLS y estabilidad SPD en StreamingESN
- STDP con trazas exponenciales (Bi & Poo) e Intrinsic Plasticity (Schrauwen)
- Cuantización simétrica con cero exacto y preservación de ESP
- Detección causal de anomalías sin envenenamiento de baseline
- Filtro de Kalman forma Joseph + suavizador retrospectivo RTS fase cero
"""

import numpy as np
import pytest

from utils.matrix_init import (
    compute_spectral_radius,
    compute_effective_spectral_radius,
    spectral_radius_upper_bound,
    create_orthogonal_reservoir,
    ridge_regression,
    select_optimal_ridge_lambda,
)
from esn.esn import EchoStateNetwork, generate_mackey_glass
from esn.stability_guard import StabilityGuard, compute_lyapunov_spectrum
from esn.memory_tuner import compute_memory_capacity, analyze_signal_autocorrelation
from esn.streaming_esn import StreamingESN
from learning.ud_rls import UDFactorizedRLS
from plasticity.hebbian import HebbianESN
from plasticity.hebbian_tzimtzum import HebbianTzimtzumESN
from quantization.quantizer import QuantizedESN
from quantization.adaptive_quantizer import AdaptiveQuantizer
from core.anomaly_detector import AnomalyDetector
from core.alchemy import KalmanFilter, AlchemicalPipeline, AlchemicalConfig


class TestSpectralAnalysisAndGCV:
    def test_arnoldi_complex_conjugate_dominant_pair(self):
        """
        Matriz no normal con eigenvalores dominantes estrictamente imaginarios (+-i):
        Power Iteration clásico oscila entre 0.5 y 2.0; Arnoldi debe converger a 1.0.
        """
        n = 60
        W = np.zeros((n, n))
        # Bloque 2x2 no normal con autovalores +-i (radio espectral exacto = 1.0)
        W[0, 1] = -2.0
        W[1, 0] = 0.5
        # Resto subdominante con radio < 0.6
        rng = np.random.default_rng(7)
        W[2:, 2:] = rng.standard_normal((n - 2, n - 2)) * 0.05

        rho_exact = compute_spectral_radius(W, method="exact")
        rho_arnoldi = compute_spectral_radius(W, method="arnoldi", rng=np.random.default_rng(1))
        assert np.isclose(rho_exact, 1.0, atol=1e-6)
        assert np.isclose(rho_arnoldi, rho_exact, rtol=1e-4)

    def test_gershgorin_schur_upper_bound(self):
        rng = np.random.default_rng(42)
        for _ in range(10):
            W = rng.standard_normal((30, 30)) * (rng.random((30, 30)) < 0.2)
            rho = compute_spectral_radius(W, method="exact")
            bound = spectral_radius_upper_bound(W)
            assert bound + 1e-12 >= rho

    def test_effective_leaky_spectral_radius(self):
        W = np.diag([-1.0, 0.5, 0.9])
        # Con alpha = 0.5: W_eff = diag(0.5 - 0.5, 0.5 + 0.25, 0.5 + 0.45) = diag(0.0, 0.75, 0.95)
        rho_eff = compute_effective_spectral_radius(W, leak_rate=0.5, method="exact")
        assert np.isclose(rho_eff, 0.95, atol=1e-10)

    def test_gcv_svd_matches_direct_formula(self):
        rng = np.random.default_rng(123)
        T, M = 120, 15
        S = rng.standard_normal((T, M))
        w_true = rng.standard_normal((M, 1))
        Y = S @ w_true + 0.2 * rng.standard_normal((T, 1))
        candidates = np.array([1e-6, 1e-3, 1e-1, 1.0, 10.0])

        best_lam, best_gcv = select_optimal_ridge_lambda(S, Y, candidates=candidates)

        # Comparar contra cálculo explícito de H_lambda = S (S^T S + lam I)^-1 S^T
        direct_scores = []
        for lam in candidates:
            W_hat = ridge_regression(S, Y, regularization=float(lam))
            H = S @ np.linalg.solve(S.T @ S + lam * np.eye(M), S.T)
            rss = float(np.sum((Y - S @ W_hat) ** 2))
            df = float(np.trace(H))
            gcv = (rss / T) / ((1.0 - df / T) ** 2)
            direct_scores.append(gcv)

        expected_idx = int(np.argmin(direct_scores))
        assert np.isclose(best_lam, candidates[expected_idx])
        assert np.isclose(best_gcv, direct_scores[expected_idx], rtol=1e-6)

    def test_esn_fit_auto_regularization(self):
        data = generate_mackey_glass(600)
        X = data[:-1].reshape(-1, 1)
        y = data[1:].reshape(-1, 1)
        esn = EchoStateNetwork(n_inputs=1, n_reservoir=40, n_outputs=1, random_state=42)
        esn.fit(X[:400], y[:400], washout=50, regularization=None)
        preds = esn.predict(X[400:], reset_state=True)
        mse = float(np.mean((preds - y[400:]) ** 2))
        assert np.isfinite(mse) and mse < 0.05


class TestLyapunovAndMemoryCapacity:
    def test_benettin_lyapunov_distinguishes_stable_vs_chaotic(self):
        rng = np.random.default_rng(42)
        inputs = rng.uniform(-0.05, 0.05, size=(350, 1))

        # Subcrítico (rho = 0.5) => MLE estrictamente negativo
        esn_stable = EchoStateNetwork(
            n_inputs=1, n_reservoir=30, n_outputs=1,
            spectral_radius=0.5, noise=0.0, random_state=42
        )
        mle_stable = compute_lyapunov_spectrum(
            esn_stable.W_in, esn_stable.W_reservoir, inputs, n_exponents=3, washout=50
        )
        assert mle_stable[0] < -0.1
        assert mle_stable[0] >= mle_stable[1] >= mle_stable[2]

        # Supercrítico (rho = 2.0) => MLE estrictamente positivo
        esn_chaotic = EchoStateNetwork(
            n_inputs=1, n_reservoir=30, n_outputs=1,
            spectral_radius=2.0, sparsity=0.5, noise=0.0, random_state=42
        )
        mle_chaotic = compute_lyapunov_spectrum(
            esn_chaotic.W_in, esn_chaotic.W_reservoir, inputs, n_exponents=1, washout=50
        )
        assert mle_chaotic[0] > 0.0

    def test_stability_guard_jacobian_online(self):
        guard = StabilityGuard(spectral_radius_target=0.6)
        esn = EchoStateNetwork(
            n_inputs=1, n_reservoir=25, n_outputs=1,
            spectral_radius=0.6, noise=0.0, random_state=7
        )
        for t in range(80):
            u = np.array([0.05 * np.sin(t * 0.2)])
            x = esn._update_state(u)
            is_stable, metrics = guard.check_state(x, W=esn.W_reservoir, tanh_activation=x)
            assert is_stable
        assert metrics["lyapunov_exponent"] < 0.0

    def test_orthogonal_reservoir_higher_memory_capacity(self):
        N = 30
        esn_rand = EchoStateNetwork(
            n_inputs=1, n_reservoir=N, n_outputs=1,
            spectral_radius=0.9, sparsity=0.9, noise=0.0, random_state=42
        )
        esn_orth = EchoStateNetwork(
            n_inputs=1, n_reservoir=N, n_outputs=1,
            spectral_radius=0.9, noise=0.0, topology="orthogonal", random_state=42
        )
        mc_rand, _ = compute_memory_capacity(esn_rand, n_steps=1200, max_delay=N, washout=150)
        mc_orth, _ = compute_memory_capacity(esn_orth, n_steps=1200, max_delay=N, washout=150)

        assert 0.0 < mc_rand <= float(N)
        assert 0.0 < mc_orth <= float(N)
        assert mc_orth >= mc_rand

    def test_fft_autocorrelation_matches_direct(self):
        rng = np.random.default_rng(11)
        sig = np.cumsum(rng.standard_normal(400))
        res = analyze_signal_autocorrelation(sig, max_lags=20)
        sig_c = sig - np.mean(sig)
        var = np.var(sig_c)
        for lag in (1, 5, 10, 19):
            direct = float(np.mean(sig_c[:-lag] * sig_c[lag:]) / var)
            assert np.isclose(res["acf"][lag], direct, atol=1e-10)


class TestUDRLSAntiWindupAndStreaming:
    def test_ud_rls_anti_windup_under_zero_excitation(self):
        rls = UDFactorizedRLS(
            n_features=6, n_outputs=1, forgetting_factor=0.95,
            initial_p_diag=10.0, d_max=1e4
        )
        zero_z = np.zeros(6)
        for _ in range(500):
            rls.update(zero_z, 0.0)
        assert np.all(np.isfinite(rls.D))
        assert np.all(rls.D > 0.0)
        assert np.all(rls.D <= 1e4 + 1e-9)

    def test_streaming_esn_preserves_spd_covariance(self):
        data = generate_mackey_glass(600)
        esn = StreamingESN(
            n_inputs=1, n_reservoir=30, n_outputs=1,
            forgetting_factor=0.98, use_ud_factorization=True, random_state=42
        )
        esn.init_online()
        for t in range(400):
            esn.update(data[t:t + 1], data[t + 1:t + 2])
        P = esn._P
        assert np.allclose(P, P.T, atol=1e-10)
        assert np.all(np.linalg.eigvalsh(P) > 0.0)


class TestPlasticityFixes:
    def test_stdp_produces_nonzero_causal_updates(self):
        esn = HebbianESN(
            n_inputs=1, n_reservoir=30, n_outputs=1,
            spectral_radius=0.9, sparsity=0.7,
            learning_rate=0.005, plasticity_type="stdp", random_state=42
        )
        W_before = esn.W_reservoir.copy()
        t = np.linspace(0, 10 * np.pi, 120)
        inputs = np.sin(t).reshape(-1, 1)
        esn.adapt_online(inputs)
        # Antes del fix, STDP devolvía delta_w == 0 idénticamente
        assert not np.allclose(esn.W_reservoir, W_before)
        assert np.all(np.isfinite(esn.W_reservoir))

    def test_intrinsic_plasticity_preserves_weights_and_adapts_gain_bias(self):
        esn = HebbianESN(
            n_inputs=1, n_reservoir=30, n_outputs=1,
            spectral_radius=0.9, learning_rate=0.002,
            plasticity_type="intrinsic", random_state=42
        )
        W_before = esn.W_reservoir.copy()
        inputs = np.sin(np.linspace(0, 8 * np.pi, 150)).reshape(-1, 1)
        esn.adapt_online(inputs)
        # Intrinsic plasticity no modifica W_reservoir, pero sí adapta ip_gain y ip_bias
        np.testing.assert_array_equal(esn.W_reservoir, W_before)
        assert not np.allclose(esn.ip_gain, 1.0)
        assert not np.allclose(esn.ip_bias, 0.0)

    def test_hebbian_tzimtzum_oja_and_preserved_ratio(self):
        esn = HebbianTzimtzumESN(
            n_inputs=1, n_reservoir=40, n_outputs=1,
            sparsity=0.6, learning_rate=0.001,
            plasticity_type="oja", random_state=42
        )
        inputs = np.sin(np.linspace(0, 6 * np.pi, 100)).reshape(-1, 1)
        esn.adapt_online(inputs)
        stats = esn.dark_night(fraction=0.5)
        assert stats["pruned_count"] > 0
        # Antes del fix, hebbian_contribution_preserved era siempre ~1.0
        assert 0.0 < stats["hebbian_contribution_preserved"] < 0.999


class TestQuantizationSymmetryAndTiers:
    def test_symmetric_quantization_preserves_exact_zeros_and_4bit_accuracy(self):
        data = generate_mackey_glass(1500)
        data = (data - data.mean()) / data.std()
        X, y = data[:-1].reshape(-1, 1), data[1:].reshape(-1, 1)

        # 1. Estándar (leak_rate=1.0): 4-bit simétrico con ACIQ debe lograr MSE < 0.05 (vs 0.69 antes)
        esn_std = EchoStateNetwork(
            n_inputs=1, n_reservoir=100, n_outputs=1,
            spectral_radius=0.9, sparsity=0.9, leak_rate=1.0, random_state=42
        )
        esn_std.fit(X[:1000], y[:1000], washout=100)
        q4_std = QuantizedESN(esn_std, bits=4, preserve_spectral_radius=True)
        zero_mask = (esn_std.W_reservoir == 0.0)
        assert np.all(q4_std.W_reservoir_q[zero_mask] == 0)
        q4_std.reset()
        mse_4_std = float(np.mean((q4_std.predict(X[1000:]) - y[1000:]) ** 2))
        assert mse_4_std < 0.05

        # 2. Leaky ESN (leak_rate=0.5): QuantizedESN debe preservar leak_rate y mantener precisión 8-bit
        esn_leaky = EchoStateNetwork(
            n_inputs=1, n_reservoir=60, n_outputs=1,
            spectral_radius=0.9, sparsity=0.9, leak_rate=0.5, random_state=42
        )
        esn_leaky.fit(X[:1000], y[:1000], washout=100)
        q8_leaky = QuantizedESN(esn_leaky, bits=8, preserve_spectral_radius=True)
        assert q8_leaky.leak_rate == 0.5
        q8_leaky.reset()
        mse_8_leaky = float(np.mean((q8_leaky.predict(X[1000:]) - y[1000:]) ** 2))
        assert mse_8_leaky < 0.02

    def test_adaptive_quantizer_uses_shared_tier_scales(self):
        data = generate_mackey_glass(800)
        X, y = data[:-1].reshape(-1, 1), data[1:].reshape(-1, 1)
        esn = EchoStateNetwork(
            n_inputs=1, n_reservoir=40, n_outputs=1,
            leak_rate=0.4, random_state=42
        )
        esn.fit(X[:500], y[:500], washout=50)

        aq = AdaptiveQuantizer(esn)
        aq.compute_importance(X[500:])
        aq_esn = aq.quantize_adaptive()

        # Máximo 4 escalas únicas (una por tier 8/4/2/1-bit), NO una por peso
        assert len(np.unique(aq_esn._W_res.scales)) <= 4
        assert aq_esn.leak_rate == 0.4
        assert aq.stats.compression_ratio > 2.0


class TestAnomalyAndKalmanRTS:
    def test_anomaly_detector_no_poisoning_and_state_continuity(self):
        data = generate_mackey_glass(1000)
        X, y = data[:-1].reshape(-1, 1), data[1:].reshape(-1, 1)
        esn = EchoStateNetwork(n_inputs=1, n_reservoir=40, n_outputs=1, random_state=42)
        esn.fit(X[:600], y[:600], washout=50)

        det = AnomalyDetector(esn, threshold_sigma=3.0, adaptive=True)
        det.fit_baseline(data[:600].reshape(-1, 1))
        mean_before = det.mean_error
        std_before = det.std_error

        # Inyectar pico masivo: no debe contaminar el baseline adaptativo
        is_anom, z_score, event = det.detect(np.array([100.0]))
        assert is_anom is True
        assert z_score > 10.0
        assert event is not None
        assert det.mean_error == mean_before
        assert det.std_error == std_before

    def test_kalman_rts_no_dc_bias_and_multistep_rubedo(self):
        rng = np.random.default_rng(42)
        t = np.linspace(0, 6 * np.pi, 200)
        clean = 25.0 + np.sin(t)
        noisy = clean + rng.normal(0, 0.3, size=len(t))

        kf = KalmanFilter(process_noise=0.02, measurement_noise=0.09)
        fwd = kf.filter_sequence(noisy, use_rts=False)
        rts = kf.smooth_sequence(noisy)

        # Sin transitorio de arranque desde 0 hacia 25
        assert abs(fwd[0] - 25.0) < 1.5
        # Suavizado RTS fase cero logra menor MSE que el pase solo hacia adelante
        mse_fwd = float(np.mean((fwd - clean) ** 2))
        mse_rts = float(np.mean((rts - clean) ** 2))
        assert mse_rts < mse_fwd

        # Pronóstico multi-paso real en rubedo()
        esn = EchoStateNetwork(n_inputs=1, n_reservoir=30, n_outputs=1, random_state=42)
        norm_clean = (clean - clean.mean()) / clean.std()
        esn.fit(norm_clean[:-1].reshape(-1, 1), norm_clean[1:].reshape(-1, 1), washout=20)
        pipeline = AlchemicalPipeline(AlchemicalConfig(use_rts_smoother=True))
        pipeline.nigredo(noisy)
        pipeline.albedo()
        res = pipeline.rubedo(esn=esn, prediction_horizon=5)
        assert res["transmutation_complete"] is True
        assert res["horizon"] == 5
        assert res["forecast"].shape == (5, 1)
