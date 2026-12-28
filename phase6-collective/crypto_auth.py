"""
Proyecto Eón - Autenticación Criptográfica Ed25519 para Enjambre 1-Bit y OTA
=============================================================================
(Roadmap Fase 15.3)

Protege la red colectiva contra envenenamiento de gradientes (Byzantine/Sybil
poisoning) y actualizaciones OTA no autorizadas utilizando firmas digitales
Ed25519 (Curva25519, claves públicas de 32 B, firmas de 64 B, verificación
determinista sin nonce aleatorio vulnerable).

Formatos soportados:
1. Firma directa sobre paquetes 1-bit / Delta-RLE:
      signed_packet = packet_bytes || signature_64B
2. Sobre autenticado multi-nodo (`ENVELOPE_MAGIC = b"ES1"`):
      b"ES1" (3 B) + key_id (8 B) + payload_len (uint16 BE) + packet + sig (64 B)
3. Manifiesto OTA firmado (firmware binario + SHA-256 + versión + semilla).

(c) 2024-2026 SenseLab - Build with Sense
"""

import hashlib
import json
import struct
from dataclasses import dataclass
from typing import Any, Dict, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

SIGNATURE_SIZE = 64
PUBLIC_KEY_SIZE = 32
KEY_ID_SIZE = 8
ENVELOPE_MAGIC = b"ES1"
ENVELOPE_HEADER_SIZE = 3 + KEY_ID_SIZE + 2  # 13 bytes


def compute_key_id(public_key_bytes: bytes) -> bytes:
    """Identificador compacto de 8 bytes derivado de SHA-256(pubkey)."""
    if len(public_key_bytes) != PUBLIC_KEY_SIZE:
        raise ValueError(f"Clave pública Ed25519 debe medir {PUBLIC_KEY_SIZE} bytes")
    return hashlib.sha256(public_key_bytes).digest()[:KEY_ID_SIZE]


@dataclass
class Ed25519KeyPair:
    """Par de claves Ed25519 para un nodo de la malla Eón."""

    _private: Ed25519PrivateKey
    _public: Ed25519PublicKey

    @classmethod
    def generate(cls) -> "Ed25519KeyPair":
        priv = Ed25519PrivateKey.generate()
        return cls(_private=priv, _public=priv.public_key())

    @classmethod
    def from_private_bytes(cls, raw_seed: bytes) -> "Ed25519KeyPair":
        if len(raw_seed) != 32:
            raise ValueError("La semilla privada Ed25519 debe medir exactamente 32 bytes")
        priv = Ed25519PrivateKey.from_private_bytes(raw_seed)
        return cls(_private=priv, _public=priv.public_key())

    def private_bytes(self) -> bytes:
        return self._private.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )

    def public_bytes(self) -> bytes:
        return self._public.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    @property
    def key_id(self) -> bytes:
        return compute_key_id(self.public_bytes())

    @property
    def node_fingerprint(self) -> str:
        return self.key_id.hex()

    def sign(self, message: bytes) -> bytes:
        """Firma un mensaje arbitrario retornando exactamente 64 bytes."""
        return self._private.sign(message)


class Ed25519Authenticator:
    """
    Autenticador ligero Ed25519 para paquetes 1-bit, sobres multi-nodo
    y validación de firmware OTA.
    """

    @staticmethod
    def sign_packet(packet: bytes, keypair: Ed25519KeyPair) -> bytes:
        """Adjunta una firma Ed25519 de 64 bytes al final del paquete."""
        if not packet:
            raise ValueError("No se puede firmar un paquete vacío")
        sig = keypair.sign(packet)
        return packet + sig

    @staticmethod
    def verify_packet(
        signed_packet: bytes, public_key_bytes: bytes
    ) -> Optional[bytes]:
        """
        Verifica la firma Ed25519 adjunta al paquete.

        Returns:
            Los bytes originales del paquete si la firma es válida; None si
            está adulterado, truncado o la clave pública no coincide.
        """
        if len(signed_packet) <= SIGNATURE_SIZE or len(public_key_bytes) != PUBLIC_KEY_SIZE:
            return None

        payload = signed_packet[:-SIGNATURE_SIZE]
        signature = signed_packet[-SIGNATURE_SIZE:]
        try:
            pub = Ed25519PublicKey.from_public_bytes(public_key_bytes)
            pub.verify(signature, payload)
            return payload
        except (InvalidSignature, ValueError):
            return None

    @staticmethod
    def sign_envelope(packet: bytes, keypair: Ed25519KeyPair) -> bytes:
        """
        Empaqueta `packet` en un sobre autenticado con key_id de 8 bytes:
            b"ES1" + key_id(8) + len(uint16 BE) + packet + Ed25519_sig(64)
        La firma cubre cabecera + payload para prevenir spoofing de key_id o longitud.
        """
        if len(packet) > 65535:
            raise ValueError("Tamaño de paquete excede uint16 (65535 B)")
        header = ENVELOPE_MAGIC + keypair.key_id + struct.pack(">H", len(packet))
        body = header + packet
        sig = keypair.sign(body)
        return body + sig

    @staticmethod
    def unpack_envelope_key_id(envelope: bytes) -> Optional[bytes]:
        """Extrae el key_id de 8 bytes de un sobre sin verificar la firma aún."""
        if len(envelope) < ENVELOPE_HEADER_SIZE + SIGNATURE_SIZE:
            return None
        if envelope[:3] != ENVELOPE_MAGIC:
            return None
        return envelope[3 : 3 + KEY_ID_SIZE]


class PeerTrustStore:
    """Almacén de claves públicas confiables para nodos de la malla colectiva."""

    def __init__(self) -> None:
        self._keys: Dict[bytes, bytes] = {}
        self._labels: Dict[bytes, str] = {}

    def register_peer(self, public_key_bytes: bytes, label: str = "") -> bytes:
        """Registra una clave pública Ed25519 confiable y retorna su key_id."""
        kid = compute_key_id(public_key_bytes)
        self._keys[kid] = public_key_bytes
        self._labels[kid] = label or kid.hex()
        return kid

    def revoke_peer(self, key_id: bytes) -> bool:
        """Revoca la confianza de un nodo por su key_id."""
        removed = self._keys.pop(key_id, None) is not None
        self._labels.pop(key_id, None)
        return removed

    def is_trusted(self, key_id: bytes) -> bool:
        return key_id in self._keys

    def verify_envelope(self, envelope: bytes) -> Optional[Dict[str, Any]]:
        """
        Verifica un sobre autenticado contra el almacén de pares confiables.

        Returns:
            Dict con {'key_id', 'label', 'payload'} si la firma es válida y
            el nodo está autorizado; None en caso contrario.
        """
        if len(envelope) < ENVELOPE_HEADER_SIZE + SIGNATURE_SIZE:
            return None
        if envelope[:3] != ENVELOPE_MAGIC:
            return None

        key_id = envelope[3 : 3 + KEY_ID_SIZE]
        pub_bytes = self._keys.get(key_id)
        if pub_bytes is None:
            return None

        expected_len = struct.unpack(">H", envelope[11:13])[0]
        if len(envelope) != ENVELOPE_HEADER_SIZE + expected_len + SIGNATURE_SIZE:
            return None

        body = envelope[:-SIGNATURE_SIZE]
        sig = envelope[-SIGNATURE_SIZE:]
        try:
            pub = Ed25519PublicKey.from_public_bytes(pub_bytes)
            pub.verify(sig, body)
        except (InvalidSignature, ValueError):
            return None

        return {
            "key_id": key_id,
            "label": self._labels[key_id],
            "payload": envelope[ENVELOPE_HEADER_SIZE : ENVELOPE_HEADER_SIZE + expected_len],
        }


class OTAFirmwareSigner:
    """Firma y verificación criptográfica de paquetes OTA (firmware + semilla)."""

    @staticmethod
    def _canonical_metadata(
        version: str,
        seed: int,
        size_bytes: int,
        sha256_hex: str,
        target_arch: str,
    ) -> bytes:
        payload = {
            "seed": int(seed),
            "sha256": sha256_hex,
            "size_bytes": int(size_bytes),
            "target_arch": target_arch,
            "version": version,
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")

    @classmethod
    def create_ota_manifest(
        cls,
        firmware_bytes: bytes,
        version: str,
        seed: int,
        keypair: Ed25519KeyPair,
        target_arch: str = "esp32",
    ) -> Dict[str, Any]:
        """Genera un manifiesto OTA con digest SHA-256 y firma Ed25519."""
        sha256_hex = hashlib.sha256(firmware_bytes).hexdigest()
        canonical = cls._canonical_metadata(
            version=version,
            seed=seed,
            size_bytes=len(firmware_bytes),
            sha256_hex=sha256_hex,
            target_arch=target_arch,
        )
        sig = keypair.sign(canonical)
        return {
            "version": version,
            "seed": int(seed),
            "size_bytes": len(firmware_bytes),
            "target_arch": target_arch,
            "sha256": sha256_hex,
            "signer_key_id": keypair.node_fingerprint,
            "signature_hex": sig.hex(),
        }

    @classmethod
    def verify_ota_manifest(
        cls,
        firmware_bytes: bytes,
        manifest: Dict[str, Any],
        public_key_bytes: bytes,
    ) -> bool:
        """Verifica integridad SHA-256 y autenticidad Ed25519 del binario OTA."""
        if len(public_key_bytes) != PUBLIC_KEY_SIZE:
            return False

        try:
            actual_sha = hashlib.sha256(firmware_bytes).hexdigest()
            if actual_sha != manifest["sha256"]:
                return False
            if len(firmware_bytes) != int(manifest["size_bytes"]):
                return False

            canonical = cls._canonical_metadata(
                version=str(manifest["version"]),
                seed=int(manifest["seed"]),
                size_bytes=int(manifest["size_bytes"]),
                sha256_hex=str(manifest["sha256"]),
                target_arch=str(manifest["target_arch"]),
            )
            sig = bytes.fromhex(manifest["signature_hex"])
            if len(sig) != SIGNATURE_SIZE:
                return False

            pub = Ed25519PublicKey.from_public_bytes(public_key_bytes)
            pub.verify(sig, canonical)
            return True
        except (KeyError, ValueError, TypeError, InvalidSignature):
            return False
