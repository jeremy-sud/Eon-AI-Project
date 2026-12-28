"""
Tests de Roadmap Fase 15 (Edge Mesh & Enjambre Descentralizado):
- 15.1 Compresión Delta-RLE sobre máscara XOR 1-bit (interoperabilidad bit-a-bit Python <-> C)
- 15.2 FedAvg Descentralizado P2P con Metropolis-Hastings + Error-Feedback
- 15.3 Autenticación Criptográfica Ed25519 para paquetes 1-bit y firmware OTA
- 15.4 Controlador LoRa Adaptive Data Rate (ADR) y Time-on-Air Semtech AN1200.22
"""

import os
import shutil
import subprocess
import numpy as np
import pytest

from protocol_1bit import (
    DELTA_MODE_RAW,
    DELTA_MODE_RLE,
    PACKET_TYPES,
    _pack_signs,
    compute_optimal_1bit_scale,
    decode_delta_rle_packet,
    decode_delta_rle_payload,
    encode_1bit_packet,
    encode_delta_rle_packet,
    encode_delta_rle_payload,
)
from crypto_auth import (
    Ed25519Authenticator,
    Ed25519KeyPair,
    OTAFirmwareSigner,
    PeerTrustStore,
    SIGNATURE_SIZE,
)
from mesh_consensus import (
    DecentralizedFedAvgMesh,
    build_mesh_topology,
    metropolis_hastings_weights,
)
from lora_adr import (
    LoRaADRController,
    LoRaLinkConfig,
    compute_lora_airtime_ms,
    compute_tx_energy_mj,
)


class TestDeltaRLECompressionAndCInterop:
    def test_zero_flips_and_small_drift_compression(self):
        rng = np.random.default_rng(42)
        w0 = rng.standard_normal(128)

        # 0 flips -> payload RLE de exactamente 2 bytes: [0x01, 0x00]
        pkt0 = encode_delta_rle_packet(w0, w0, seed=137)
        dec0 = decode_delta_rle_packet(pkt0, w0)
        assert dec0 is not None
        assert dec0["mode"] == "RLE"
        assert dec0["flips"] == 0
        assert dec0["delta_payload_bytes"] == 2
        assert dec0["full_1bit_payload_bytes"] == 16

        # 4 flips (~3% deriva) -> payload de 6 bytes vs 16 bytes 1-bit completo
        w1 = w0.copy()
        for idx in (3, 29, 77, 120):
            w1[idx] = -w1[idx]
        pkt1 = encode_delta_rle_packet(w0, w1, seed=137)
        dec1 = decode_delta_rle_packet(pkt1, w0)
        assert dec1 is not None
        assert dec1["mode"] == "RLE"
        assert dec1["flips"] == 4
        assert dec1["delta_payload_bytes"] == 6
        assert np.all(np.sign(dec1["weights"]) == np.where(w1 >= 0, 1.0, -1.0))

    def test_high_flip_rate_falls_back_to_raw(self):
        rng = np.random.default_rng(7)
        w0 = rng.standard_normal(64)
        w_flip_all = -w0

        pkt = encode_delta_rle_packet(w0, w_flip_all, seed=99)
        dec = decode_delta_rle_packet(pkt, w0)
        assert dec is not None
        assert dec["mode"] == "RAW"
        assert dec["delta_payload_bytes"] == 1 + 8  # mode byte + 64/8 bytes
        assert dec["flips"] == 64

    def test_bit_exact_python_c_delta_rle_interop(self, tmp_path):
        if shutil.which("gcc") is None:
            pytest.skip("gcc no disponible")

        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        quant_c = os.path.join(repo_root, "src", "quantization.c")
        quant_inc = os.path.join(repo_root, "src")

        rng = np.random.default_rng(2026)
        w0 = rng.standard_normal(100)
        w1 = w0.copy()
        for idx in (0, 17, 55, 99):
            w1[idx] = -w1[idx]

        p0 = _pack_signs(w0)
        p1 = _pack_signs(w1)
        py_delta = encode_delta_rle_payload(p0, p1, 100)
        assert py_delta[0] == DELTA_MODE_RLE

        harness_c = os.path.join(tmp_path, "test_delta_c.c")
        bin_path = os.path.join(tmp_path, "test_delta_c")
        p0_arr = ", ".join(str(b) for b in p0)
        p1_arr = ", ".join(str(b) for b in p1)
        py_arr = ", ".join(str(b) for b in py_delta)

        with open(harness_c, "w", encoding="utf-8") as fh:
            fh.write(f"""#include <stdio.h>
#include <string.h>
#include "quantization.h"

int main(void) {{
  const uint8_t p0[{len(p0)}] = {{ {p0_arr} }};
  const uint8_t p1[{len(p1)}] = {{ {p1_arr} }};
  const uint8_t py_delta[{len(py_delta)}] = {{ {py_arr} }};
  uint8_t c_delta[64];
  uint8_t recon[64];

  int c_len = encode_delta_rle_1bit(p0, p1, 100, c_delta, sizeof(c_delta));
  if (c_len != {len(py_delta)} || memcmp(c_delta, py_delta, (size_t)c_len) != 0) {{
    fprintf(stderr, "Mismatch encode C (%d) vs Python (%d)\\n", c_len, {len(py_delta)});
    return 1;
  }}
  if (decode_delta_rle_1bit(p0, py_delta, {len(py_delta)}, 100, recon) != 0) {{
    fprintf(stderr, "C decode of Python payload failed\\n");
    return 2;
  }}
  if (memcmp(recon, p1, {len(p1)}) != 0) {{
    fprintf(stderr, "C decoded bits mismatch\\n");
    return 3;
  }}
  return 0;
}}
""")

        cmd = [
            "gcc", "-Wall", "-Wextra", "-Werror", "-O2", "-std=gnu99",
            f"-I{quant_inc}", harness_c, quant_c, "-lm", "-o", bin_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"gcc error: {res.stderr}"
        run = subprocess.run([bin_path], capture_output=True, text=True, check=False)
        assert run.returncode == 0, f"interop error: {run.stderr}"

        # Verificar también que Python decodifica exactamente p1
        assert decode_delta_rle_payload(p0, py_delta, 100) == p1


class TestEd25519Authentication:
    def test_packet_signing_and_tamper_rejection(self):
        kp = Ed25519KeyPair.generate()
        kp_reloaded = Ed25519KeyPair.from_private_bytes(kp.private_bytes())
        assert kp_reloaded.public_bytes() == kp.public_bytes()

        pkt = encode_1bit_packet([0.5, -0.3, 0.8, -0.1] * 8, seed=137, scale=0.425)
        signed = Ed25519Authenticator.sign_packet(pkt, kp)
        assert len(signed) == len(pkt) + SIGNATURE_SIZE

        verified = Ed25519Authenticator.verify_packet(signed, kp.public_bytes())
        assert verified == pkt

        # Alteración de 1 bit en el payload -> rechazo inmediato
        tampered = bytearray(signed)
        tampered[5] ^= 0x01
        assert Ed25519Authenticator.verify_packet(bytes(tampered), kp.public_bytes()) is None

        # Clave pública distinta -> rechazo
        other = Ed25519KeyPair.generate()
        assert Ed25519Authenticator.verify_packet(signed, other.public_bytes()) is None

    def test_trust_store_envelope_and_revocation(self):
        kp = Ed25519KeyPair.generate()
        store = PeerTrustStore()
        kid = store.register_peer(kp.public_bytes(), label="esp32-alpha")

        pkt = encode_1bit_packet([1.0, -1.0, 0.5, -0.5], seed=42)
        env = Ed25519Authenticator.sign_envelope(pkt, kp)

        res = store.verify_envelope(env)
        assert res is not None
        assert res["label"] == "esp32-alpha"
        assert res["payload"] == pkt

        assert store.revoke_peer(kid) is True
        assert store.verify_envelope(env) is None

    def test_ota_firmware_manifest_verification(self):
        kp = Ed25519KeyPair.generate()
        firmware = b"\xE9\x04\x02\x20" + bytes(range(256)) * 16

        manifest = OTAFirmwareSigner.create_ota_manifest(
            firmware, version="2.6.0", seed=137, keypair=kp, target_arch="esp32c3"
        )
        assert OTAFirmwareSigner.verify_ota_manifest(firmware, manifest, kp.public_bytes()) is True

        # Corrupción de 1 bit en el binario
        corrupted_fw = bytearray(firmware)
        corrupted_fw[100] ^= 0x80
        assert OTAFirmwareSigner.verify_ota_manifest(bytes(corrupted_fw), manifest, kp.public_bytes()) is False

        # Adulteración de versión en el manifiesto
        tampered_manifest = dict(manifest, version="2.6.1")
        assert OTAFirmwareSigner.verify_ota_manifest(firmware, tampered_manifest, kp.public_bytes()) is False


class TestDecentralizedFedAvgMesh:
    @pytest.mark.parametrize("topology", ["ring", "complete", "small_world", "random_geometric"])
    def test_metropolis_hastings_doubly_stochastic(self, topology):
        adj = build_mesh_topology(10, topology=topology, seed=42)
        A = metropolis_hastings_weights(adj)
        assert np.allclose(A, A.T, atol=1e-12)
        assert np.allclose(A.sum(axis=1), 1.0, atol=1e-12)
        assert np.allclose(A.sum(axis=0), 1.0, atol=1e-12)
        assert np.all(A >= -1e-12)

    def test_p2p_1bit_consensus_converges_and_saves_bandwidth(self):
        rng = np.random.default_rng(42)
        # 8 nodos heterogéneos con pesos de tamaño 128
        base = rng.standard_normal(128) * 0.5
        init_weights = [base + rng.standard_normal(128) * 0.4 for _ in range(8)]

        # 1) Consenso EF21 autenticado (alta precisión de convergencia hacia media global)
        mesh_ef = DecentralizedFedAvgMesh(
            init_weights,
            topology="small_world",
            seed=42,
            step_size=0.65,
            use_delta_rle=True,
            authenticate=True,
            error_feedback=True,
        )
        init_disagreement = mesh_ef.consensus_metrics()["disagreement_mse"]
        mesh_ef.run_rounds(35)
        final_metrics = mesh_ef.consensus_metrics()
        assert final_metrics["disagreement_mse"] < init_disagreement * 0.15
        assert mesh_ef.rejected_packets == 0

        # 2) Consenso Delta-RLE sin dithering vs 1-bit completo (máximo ahorro de radio)
        mesh_rle = DecentralizedFedAvgMesh(
            init_weights,
            topology="small_world",
            seed=42,
            step_size=0.65,
            use_delta_rle=True,
            authenticate=False,
            error_feedback=False,
        )
        mesh_full = DecentralizedFedAvgMesh(
            init_weights,
            topology="small_world",
            seed=42,
            step_size=0.65,
            use_delta_rle=False,
            authenticate=False,
            error_feedback=False,
        )
        mesh_rle.run_rounds(25)
        mesh_full.run_rounds(25)

        assert mesh_rle.consensus_metrics()["disagreement_mse"] < init_disagreement * 0.10
        # Delta-RLE ahorra ancho de banda significativo una vez estabilizados los signos
        assert mesh_rle.total_bytes_tx < mesh_full.total_bytes_tx * 0.75

    def test_forged_byzantine_packets_rejected(self):
        rng = np.random.default_rng(99)
        init_weights = [rng.standard_normal(32) for _ in range(5)]
        mesh = DecentralizedFedAvgMesh(
            init_weights, topology="complete", seed=99, authenticate=True
        )
        attacker_kp = Ed25519KeyPair.generate()
        poison = encode_1bit_packet([100.0] * 32, seed=99, scale=100.0)
        forged_env = Ed25519Authenticator.sign_envelope(poison, attacker_kp)

        # Inyectar paquete forjado en lugar del nodo 0
        res = mesh.run_round(forged_packets={0: forged_env})
        assert res["rejected_packets"] == 4  # Los otros 4 vecinos lo rechazan


class TestLoRaADRController:
    def test_semtech_an1200_22_airtime_and_energy_consistency(self):
        cfg_sf7 = LoRaLinkConfig(spreading_factor=7, bandwidth_hz=125_000, coding_rate=1, tx_power_dbm=14)
        cfg_sf12 = LoRaLinkConfig(spreading_factor=12, bandwidth_hz=125_000, coding_rate=1, tx_power_dbm=14)

        toa_sf7 = compute_lora_airtime_ms(10, cfg_sf7)
        toa_sf12 = compute_lora_airtime_ms(10, cfg_sf12)

        # Valores de referencia Semtech AN1200.22 (10B, BW125, CR4/5, CRC on, preamble 8)
        assert 40.0 < toa_sf7 < 43.0
        assert 980.0 < toa_sf12 < 1005.0
        assert toa_sf12 / toa_sf7 > 20.0

        e7 = compute_tx_energy_mj(18, cfg_sf7)
        assert np.isclose(e7["energy_uj"], e7["tx_power_dc_mw"] * e7["airtime_ms"], rtol=1e-9)
        assert np.isclose(e7["energy_mj"], e7["energy_uj"] / 1000.0, rtol=1e-9)

    def test_adr_optimizes_sf_and_recovers_from_losses(self):
        adr = LoRaADRController(initial_sf=11, initial_tx_power_dbm=14, margin_db=10.0)
        e_before = adr.packet_metrics(20)["energy_mj"]

        # Canal excelente (+8 dB SNR): debe bajar SF hacia SF7 y reducir potencia TX
        for _ in range(20):
            adr.observe(snr_db=8.0, ack_received=True)

        assert adr.sf == 7
        assert adr.tx_power_dbm < 14
        e_after = adr.packet_metrics(20)["energy_mj"]
        assert e_after < e_before * 0.10  # >90% reducción de energía TX

        # Degradación severa / pérdida de paquetes -> debe subir potencia y luego SF
        sf_low = adr.sf
        pwr_low = adr.tx_power_dbm
        for _ in range(16):
            adr.observe(snr_db=None, ack_received=False)

        assert adr.tx_power_dbm > pwr_low
        assert adr.sf > sf_low
