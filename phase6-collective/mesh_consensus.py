"""
Proyecto Eón - Aprendizaje Federado Descentralizado (FedAvg P2P sobre 1-Bit)
=============================================================================
(Roadmap Fase 15.2)

Implementa consenso distribuido sin servidor central (zero single-point-of-failure)
entre nodos edge que solo intercambian paquetes 1-bit o Delta-RLE sobre topologías
mesh (anillo, grafo geométrico aleatorio, mundo pequeño o malla completa).

Fundamento Matemático:
1. Pesos de consenso doblemente estocásticos de Metropolis-Hastings:
       a_ij = 1 / (1 + max(deg(i), deg(j)))   para (i, j) in E
       a_ii = 1 - sum_{j in N_i} a_ij
   Garantiza A = A^T, A 1 = 1, 1^T A = 1^T y radio espectral de mezcla lambda_2 < 1.

2. Gossip con Error-Feedback 1-Bit (EF21 / Seide et al.):
   Cada nodo cuantiza z_i = W_i + e_i -> q_i = alpha_i* * sign(z_i),
   acumula el residuo e_i <- z_i - q_i, y actualiza con los vecinos:
       W_i(t+1) = W_i(t) + gamma * sum_{j in N_i} a_ij * (q_j(t) - W_i(t))
   De esta forma el error de cuantización de 1 bit se cancela en media temporal y
   todos los nodos convergen hacia el consenso global sin broker central.

3. Integración opcional con Ed25519 (Roadmap 15.3) y Delta-RLE (Roadmap 15.1)
   para tolerancia a paquetes forjados y mínimo consumo de ancho de banda radio.

(c) 2024-2026 SenseLab - Build with Sense
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import numpy as np

from protocol_1bit import (
    PACKET_TYPES,
    compute_optimal_1bit_scale,
    decode_1bit_packet,
    decode_delta_rle_packet,
    encode_1bit_packet,
    encode_delta_rle_packet,
)
from crypto_auth import Ed25519Authenticator, Ed25519KeyPair, PeerTrustStore


def build_mesh_topology(
    n_nodes: int,
    topology: str = "ring",
    seed: int = 42,
    radius: float = 0.55,
) -> Dict[int, List[int]]:
    """
    Construye una lista de adyacencia no dirigida y conexa para `n_nodes` nodos.

    Topologías soportadas: 'ring', 'complete', 'small_world', 'random_geometric'.
    """
    if n_nodes < 2:
        raise ValueError("n_nodes debe ser >= 2")

    rng = np.random.default_rng(seed)
    adj: Dict[int, set] = {i: set() for i in range(n_nodes)}

    if topology == "complete":
        for i in range(n_nodes):
            for j in range(n_nodes):
                if i != j:
                    adj[i].add(j)
    elif topology == "ring":
        for i in range(n_nodes):
            adj[i].add((i - 1) % n_nodes)
            adj[i].add((i + 1) % n_nodes)
    elif topology == "small_world":
        # Anillo base con vecinos a distancia 1 y 2 + atajos aleatorios
        for i in range(n_nodes):
            for step in (1, 2):
                if step < n_nodes:
                    j = (i + step) % n_nodes
                    adj[i].add(j)
                    adj[j].add(i)
        n_shortcuts = max(1, n_nodes // 3)
        for _ in range(n_shortcuts):
            u = int(rng.integers(0, n_nodes))
            v = int(rng.integers(0, n_nodes))
            if u != v:
                adj[u].add(v)
                adj[v].add(u)
    elif topology == "random_geometric":
        coords = rng.uniform(0.0, 1.0, size=(n_nodes, 2))
        for i in range(n_nodes):
            for j in range(i + 1, n_nodes):
                if float(np.linalg.norm(coords[i] - coords[j])) <= radius:
                    adj[i].add(j)
                    adj[j].add(i)
        # Garantizar conexidad uniendo componentes desconectados al vecino más cercano
        visited = set()
        components: List[List[int]] = []
        for start in range(n_nodes):
            if start in visited:
                continue
            comp = []
            stack = [start]
            while stack:
                node = stack.pop()
                if node in visited:
                    continue
                visited.add(node)
                comp.append(node)
                stack.extend(adj[node] - visited)
            components.append(comp)
        for c_idx in range(1, len(components)):
            best_pair = (components[0][0], components[c_idx][0])
            best_dist = float("inf")
            for u in components[0]:
                for v in components[c_idx]:
                    d = float(np.linalg.norm(coords[u] - coords[v]))
                    if d < best_dist:
                        best_dist = d
                        best_pair = (u, v)
            u, v = best_pair
            adj[u].add(v)
            adj[v].add(u)
            components[0].extend(components[c_idx])
    else:
        raise ValueError(f"Topología desconocida: {topology}")

    return {i: sorted(list(neighbors)) for i, neighbors in adj.items()}


def metropolis_hastings_weights(adjacency: Dict[int, List[int]]) -> np.ndarray:
    """
    Calcula la matriz doblemente estocástica simétrica A de Metropolis-Hastings.
    """
    n = len(adjacency)
    A = np.zeros((n, n), dtype=np.float64)
    degrees = {i: len(neigh) for i, neigh in adjacency.items()}

    for i, neighbors in adjacency.items():
        off_sum = 0.0
        for j in neighbors:
            w_ij = 1.0 / (1.0 + max(degrees[i], degrees[j]))
            A[i, j] = w_ij
            off_sum += w_ij
        A[i, i] = 1.0 - off_sum
    return A


@dataclass
class DecentralizedMeshNode:
    """Nodo autónomo de la malla colectiva P2P con compresión 1-bit/Delta-RLE."""

    node_id: int
    weights: np.ndarray
    seed: int = 137
    error_feedback: bool = True
    keypair: Optional[Ed25519KeyPair] = None
    _residual: np.ndarray = field(init=False)
    _last_tx_weights: Optional[np.ndarray] = field(default=None, init=False)
    _peer_last_rx: Dict[int, np.ndarray] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self.weights = np.asarray(self.weights, dtype=np.float64).ravel().copy()
        self._residual = np.zeros_like(self.weights)

    def prepare_packet(
        self,
        use_delta_rle: bool = True,
        authenticate: bool = False,
    ) -> bytes:
        """
        Cuantiza los pesos locales a 1-bit (con Error-Feedback opcional) y
        serializa en formato SYNC (primera ronda) o DELTA_SYNC (rondas sucesivas).
        """
        effective = self.weights + (self._residual if self.error_feedback else 0.0)
        alpha = compute_optimal_1bit_scale(effective)
        quantized = np.where(effective >= 0.0, alpha, -alpha)

        if self.error_feedback:
            # Acumular residuo con amortiguamiento leve para estabilidad acotada
            self._residual = 0.9 * (effective - quantized)

        full_pkt = encode_1bit_packet(
            effective, seed=self.seed, scale=alpha, ptype=PACKET_TYPES["SYNC"]
        )
        if use_delta_rle and self._last_tx_weights is not None:
            delta_pkt = encode_delta_rle_packet(
                self._last_tx_weights, effective, seed=self.seed, scale=alpha
            )
            # Dominancia estricta: enviar DELTA_SYNC solo si reduce bytes en el cable
            raw_pkt = delta_pkt if len(delta_pkt) < len(full_pkt) else full_pkt
        else:
            raw_pkt = full_pkt

        self._last_tx_weights = quantized.copy()

        if authenticate:
            if self.keypair is None:
                raise ValueError("Se requiere keypair Ed25519 para autenticar paquetes")
            return Ed25519Authenticator.sign_envelope(raw_pkt, self.keypair)
        return raw_pkt

    def decode_peer_packet(
        self,
        peer_id: int,
        packet: bytes,
        trust_store: Optional[PeerTrustStore] = None,
    ) -> Optional[np.ndarray]:
        """Decodifica (y opcionalmente autentica con Ed25519) un paquete recibido."""
        raw = packet
        if trust_store is not None:
            verified = trust_store.verify_envelope(packet)
            if verified is None:
                return None
            raw = verified["payload"]

        if len(raw) < 14:
            return None
        ptype = raw[3]
        if ptype == PACKET_TYPES["DELTA_SYNC"]:
            prev = self._peer_last_rx.get(peer_id)
            if prev is None:
                return None
            decoded = decode_delta_rle_packet(raw, prev)
        else:
            decoded = decode_1bit_packet(raw)

        if decoded is None:
            return None
        w_peer = np.asarray(decoded["weights"], dtype=np.float64)
        self._peer_last_rx[peer_id] = w_peer.copy()
        return w_peer


class DecentralizedFedAvgMesh:
    """
    Simulador / coordinador de consenso descentralizado P2P (sin broker)
    basado en Metropolis-Hastings + 1-Bit / Delta-RLE + Ed25519 opcional.
    """

    def __init__(
        self,
        initial_weights: List[np.ndarray],
        topology: str = "small_world",
        seed: int = 42,
        step_size: float = 0.65,
        use_delta_rle: bool = True,
        authenticate: bool = False,
        error_feedback: bool = True,
    ) -> None:
        if len(initial_weights) < 2:
            raise ValueError("Se requieren al menos 2 nodos para consenso mesh")

        self.n_nodes = len(initial_weights)
        self.topology = topology
        self.step_size = float(step_size)
        self.use_delta_rle = use_delta_rle
        self.authenticate = authenticate

        self.adjacency = build_mesh_topology(self.n_nodes, topology=topology, seed=seed)
        self.mix_matrix = metropolis_hastings_weights(self.adjacency)

        self.trust_store: Optional[PeerTrustStore] = PeerTrustStore() if authenticate else None
        self.nodes: List[DecentralizedMeshNode] = []

        for i, w in enumerate(initial_weights):
            kp = Ed25519KeyPair.generate() if authenticate else None
            if kp is not None and self.trust_store is not None:
                self.trust_store.register_peer(kp.public_bytes(), label=f"node-{i}")
            self.nodes.append(
                DecentralizedMeshNode(
                    node_id=i,
                    weights=w,
                    seed=seed,
                    error_feedback=error_feedback,
                    keypair=kp,
                )
            )

        self.initial_global_mean = np.mean(
            np.stack([n.weights for n in self.nodes], axis=0), axis=0
        )
        self.total_bytes_tx: int = 0
        self.rejected_packets: int = 0
        self.history: List[Dict[str, float]] = []

    def consensus_metrics(self) -> Dict[str, float]:
        """Calcula dispersión entre nodos y distancia al promedio global inicial."""
        W = np.stack([n.weights for n in self.nodes], axis=0)
        curr_mean = np.mean(W, axis=0)
        disagreement = float(np.mean(np.sum((W - curr_mean) ** 2, axis=1)))
        mean_error = float(np.mean((curr_mean - self.initial_global_mean) ** 2))
        node_to_target = float(np.mean((W - self.initial_global_mean) ** 2))
        return {
            "disagreement_mse": disagreement,
            "mean_drift_mse": mean_error,
            "target_mse": node_to_target,
        }

    def run_round(
        self,
        forged_packets: Optional[Dict[int, bytes]] = None,
    ) -> Dict[str, float]:
        """
        Ejecuta una ronda síncrona de gossip P2P entre vecinos adyacentes.

        Args:
            forged_packets: Mapa opcional {node_id: bytes_maliciosos} para probar
                            resistencia bizantina bajo autenticación Ed25519.
        """
        packets: Dict[int, bytes] = {}
        round_bytes = 0
        for node in self.nodes:
            pkt = node.prepare_packet(
                use_delta_rle=self.use_delta_rle,
                authenticate=self.authenticate,
            )
            packets[node.node_id] = pkt
            round_bytes += len(pkt) * len(self.adjacency[node.node_id])

        if forged_packets:
            for nid, bad_pkt in forged_packets.items():
                packets[nid] = bad_pkt

        self.total_bytes_tx += round_bytes

        # Actualización paralela de consenso usando matriz de Metropolis-Hastings
        new_weights: List[np.ndarray] = []
        for i, node in enumerate(self.nodes):
            delta = np.zeros_like(node.weights)
            for j in self.adjacency[i]:
                w_peer = node.decode_peer_packet(
                    j, packets[j], trust_store=self.trust_store
                )
                if w_peer is None:
                    self.rejected_packets += 1
                    continue
                delta += self.mix_matrix[i, j] * (w_peer - node.weights)
            new_weights.append(node.weights + self.step_size * delta)

        for i, w_next in enumerate(new_weights):
            self.nodes[i].weights = w_next

        metrics = self.consensus_metrics()
        metrics["round_bytes"] = float(round_bytes)
        metrics["rejected_packets"] = float(self.rejected_packets)
        self.history.append(metrics)
        return metrics

    def run_rounds(self, n_rounds: int) -> List[Dict[str, float]]:
        """Ejecuta múltiples rondas de consenso descentralizado."""
        for _ in range(n_rounds):
            self.run_round()
        return self.history
