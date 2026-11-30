"""Chemical geometry targets, deterministic embedding, and validation reports."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections import deque
from typing import Any

import numpy as np

from .conditions import ConditionBundle, sha256_bytes, sha256_text
from .structure import Atom, Bond, Molecule


BOND_LENGTHS: dict[tuple[str, str, float], tuple[float, float, float]] = {
    ("C", "C", 1.0): (1.54, 1.45, 1.65),
    ("C", "C", 1.5): (1.39, 1.32, 1.47),
    ("C", "C", 2.0): (1.34, 1.27, 1.43),
    ("C", "C", 3.0): (1.20, 1.13, 1.30),
    ("C", "N", 1.0): (1.47, 1.36, 1.59),
    ("C", "N", 1.5): (1.34, 1.27, 1.44),
    ("C", "N", 2.0): (1.29, 1.20, 1.39),
    ("C", "N", 3.0): (1.16, 1.10, 1.25),
    ("C", "O", 1.0): (1.43, 1.32, 1.55),
    ("C", "O", 2.0): (1.23, 1.15, 1.32),
    ("C", "O", 3.0): (1.13, 1.08, 1.21),
    ("C", "S", 1.0): (1.82, 1.70, 1.94),
    ("C", "S", 2.0): (1.63, 1.54, 1.75),
    ("C", "F", 1.0): (1.35, 1.28, 1.44),
    ("C", "Cl", 1.0): (1.77, 1.67, 1.89),
    ("C", "Br", 1.0): (1.94, 1.84, 2.06),
    ("C", "I", 1.0): (2.14, 2.02, 2.28),
    ("C", "H", 1.0): (1.09, 1.02, 1.16),
    ("N", "N", 1.0): (1.45, 1.33, 1.57),
    ("N", "N", 2.0): (1.25, 1.17, 1.35),
    ("N", "O", 1.0): (1.40, 1.28, 1.52),
    ("N", "O", 2.0): (1.21, 1.13, 1.31),
    ("N", "H", 1.0): (1.01, 0.94, 1.08),
    ("O", "O", 1.0): (1.48, 1.36, 1.60),
    ("O", "H", 1.0): (0.96, 0.89, 1.03),
    ("S", "H", 1.0): (1.34, 1.25, 1.44),
    ("P", "O", 1.0): (1.62, 1.50, 1.75),
    ("P", "O", 2.0): (1.48, 1.39, 1.59),
    ("P", "H", 1.0): (1.42, 1.34, 1.51),
}

BOND_LENGTH_LOOKUP: dict[tuple[str, str, float], tuple[float, float, float]] = {
    (tuple(sorted((left, right)))[0], tuple(sorted((left, right)))[1], order): spec
    for (left, right, order), spec in BOND_LENGTHS.items()
}


def angle_spec(molecule: Molecule, central: Atom, neighbor_a: Atom, neighbor_b: Atom) -> tuple[float, float, float, str]:
    bonds = [
        molecule.bond_between(central.id, neighbor_a.id),
        molecule.bond_between(central.id, neighbor_b.id),
    ]
    has_triple = any(b is not None and b.order >= 2.9 for b in bonds)
    has_double_or_aromatic = any(
        b is not None and (b.order >= 1.9 or b.aromatic) for b in bonds
    )
    if has_triple:
        return 180.0, 165.0, 195.0, "sp"
    if molecule.is_aromatic(central.id) or has_double_or_aromatic:
        return 120.0, 106.0, 134.0, "sp2"
    if central.element == "O":
        return 109.5, 90.0, 125.0, "sp3"
    if central.element == "S":
        return 103.0, 88.0, 120.0, "sp3"
    if central.element == "P":
        return 109.5, 92.0, 126.0, "sp3"
    return 109.5, 94.0, 126.0, "sp3"


def bond_spec(left: Atom, right: Atom, bond: Bond) -> tuple[float, float, float]:
    pair = tuple(sorted((left.element, right.element)))
    order = 1.5 if bond.aromatic and bond.order == 1.5 else bond.order
    for key_order in (order, float(int(order)) if order == int(order) else order):
        spec = BOND_LENGTH_LOOKUP.get((pair[0], pair[1], float(key_order)))
        if spec is not None:
            return spec
    single_target = left.radius + right.radius
    if order == 1.5:
        target = single_target - 0.12
    elif order == 2.0:
        target = single_target - 0.20
    elif order == 3.0:
        target = single_target - 0.30
    else:
        target = single_target
    half_width = 0.10 if order == 1.0 else 0.08
    if left.element == "H" or right.element == "H":
        half_width = 0.07
    return target, target - half_width, target + half_width


def _angle_triples(molecule: Molecule) -> list[tuple[Atom, Atom, Atom, float, float, float, str]]:
    triples = []
    for central in molecule.atoms:
        neighbor_ids = [nbr for nbr, _ in molecule.neighbors(central.id)]
        for id_a, id_b in itertools.combinations(neighbor_ids, 2):
            atom_a = molecule.atoms[molecule.atom_index[id_a]]
            atom_b = molecule.atoms[molecule.atom_index[id_b]]
            target, lower, upper, hybrid = angle_spec(molecule, central, atom_a, atom_b)
            triples.append((atom_a, central, atom_b, target, lower, upper, hybrid))
    return triples


def _topological_distances(molecule: Molecule) -> dict[tuple[int, int], int]:
    distances: dict[tuple[int, int], int] = {}
    for atom in molecule.atoms:
        queue = deque([(atom.id, 0)])
        seen = {atom.id}
        while queue:
            current, distance = queue.popleft()
            distances[(atom.id, current)] = distance
            for nbr, _ in molecule.neighbors(current):
                if nbr not in seen:
                    seen.add(nbr)
                    queue.append((nbr, distance + 1))
    return distances


def _random_unit_vectors(count: int, rng: np.random.Generator) -> np.ndarray:
    values = rng.normal(size=(count, 3))
    norms = np.linalg.norm(values, axis=1)
    norms[norms < 1e-12] = 1.0
    return values / norms[:, None]


def _initial_latent(bundle: ConditionBundle, seed: int, attempt: int) -> tuple[np.ndarray, np.ndarray]:
    n_atoms = len(bundle.molecule.atoms)
    dimension = bundle.vector.size
    material = (
        bundle.vector_sha256
        + f":{seed}:{attempt}:{bundle.candidate_id}"
    ).encode("utf-8")
    digest = hashlib.sha256(material).digest()
    rng = np.random.default_rng(int.from_bytes(digest[:8], "little", signed=False))
    projection = rng.standard_normal((3 * n_atoms, dimension))
    drive = projection @ bundle.vector / math.sqrt(max(1, dimension))
    latent = np.tanh(drive).reshape(n_atoms, 3) * 1.6
    if all(atom.x2d is not None and atom.y2d is not None for atom in bundle.molecule.atoms):
        xy = np.asarray([[atom.x2d, atom.y2d] for atom in bundle.molecule.atoms], dtype=float)
        xy -= xy.mean(axis=0, keepdims=True)
        bond_lengths = [
            bond_spec(
                bundle.molecule.atoms[bundle.molecule.atom_index[bond.a]],
                bundle.molecule.atoms[bundle.molecule.atom_index[bond.b]],
                bond,
            )[0]
            for bond in bundle.molecule.bonds
        ]
        target_scale = float(np.median(bond_lengths)) if bond_lengths else 1.5
        pairwise = np.linalg.norm(xy[:, None, :] - xy[None, :, :], axis=2)
        positive = pairwise[pairwise > 1e-6]
        source_scale = float(np.median(positive)) if positive.size else 1.0
        xy *= target_scale / max(source_scale, 1e-6)
        coords = np.column_stack([xy, np.zeros(n_atoms, dtype=float)])
        coords[:, 2] = rng.normal(scale=0.25, size=n_atoms)
        latent = coords / 1.6
    return latent, rng


def _bond_angle_energy_grad(
    coords: np.ndarray,
    molecule: Molecule,
    bond_indices: list[int],
    angles: list[tuple[Atom, Atom, Atom, float, float, float, str]],
    nonbonded: list[tuple[int, int, float]],
) -> tuple[float, np.ndarray]:
    grad = np.zeros_like(coords)
    energy = 0.0
    bond_k = 420.0
    for bond_idx in bond_indices:
        bond = molecule.bonds[bond_idx]
        left = molecule.atoms[molecule.atom_index[bond.a]]
        right = molecule.atoms[molecule.atom_index[bond.b]]
        target, _, _ = bond_spec(left, right, bond)
        i = molecule.atom_index[bond.a]
        j = molecule.atom_index[bond.b]
        delta = coords[i] - coords[j]
        distance = float(np.linalg.norm(delta))
        if distance < 1e-9:
            delta = np.array([1e-4, 0.0, 0.0])
            distance = 1e-4
        error = distance - target
        energy += 0.5 * bond_k * error * error
        force = bond_k * error * delta / distance
        grad[i] += force
        grad[j] -= force

    angle_k = 32.0
    for atom_a, central, atom_b, target, _, _, _ in angles:
        i = molecule.atom_index[central.id]
        j = molecule.atom_index[atom_a.id]
        k = molecule.atom_index[atom_b.id]
        u_vec = coords[j] - coords[i]
        v_vec = coords[k] - coords[i]
        rj = float(np.linalg.norm(u_vec))
        rk = float(np.linalg.norm(v_vec))
        if rj < 1e-9 or rk < 1e-9:
            continue
        u = u_vec / rj
        v = v_vec / rk
        cosine = float(np.clip(np.dot(u, v), -0.999999, 0.999999))
        theta = math.degrees(math.acos(cosine))
        sine = math.sin(math.radians(theta))
        if sine < 1e-7:
            continue
        error_rad = math.radians(theta - target)
        energy += 0.5 * angle_k * error_rad * error_rad
        common = -angle_k * error_rad / sine
        grad_j = common * (v - cosine * u) / rj
        grad_k = common * (u - cosine * v) / rk
        grad[j] += grad_j
        grad[k] += grad_k
        grad[i] -= grad_j + grad_k

    repulsion_k = 4.0
    for i, j, minimum in nonbonded:
        delta = coords[i] - coords[j]
        distance = float(np.linalg.norm(delta))
        if distance < 1e-9:
            delta = np.array([1e-4, 0.0, 0.0])
            distance = 1e-4
        if distance < minimum:
            error = distance - minimum
            energy += 0.5 * repulsion_k * error * error
            force = repulsion_k * error * delta / distance
            grad[i] += force
            grad[j] -= force
    return energy, grad


def _planarize(coords: np.ndarray, indices: list[int], alpha: float) -> np.ndarray:
    if len(indices) < 4 or alpha <= 0:
        return coords
    subset = coords[indices]
    center = subset.mean(axis=0)
    centered = subset - center
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    if vt.shape[0] < 2:
        return coords
    projected = (centered @ vt[:2].T) @ vt[:2]
    out = coords.copy()
    out[indices] = subset + alpha * (projected - centered)
    return out


def _stretch_polar_atoms(coords: np.ndarray, molecule: Molecule, alpha: float) -> np.ndarray:
    if alpha <= 0:
        return coords
    heavy_indices = [
        molecule.atom_index[atom.id] for atom in molecule.atoms if atom.element != "H"
    ]
    polar_indices = [
        molecule.atom_index[atom.id]
        for atom in molecule.atoms
        if atom.element in {"N", "O", "S", "P"}
    ]
    if not heavy_indices or not polar_indices:
        return coords
    center = coords[heavy_indices].mean(axis=0)
    radii = np.linalg.norm(coords[heavy_indices] - center, axis=1)
    if radii.size == 0 or float(radii.max()) < 1e-9:
        return coords
    desired = 0.82 * float(radii.max())
    out = coords.copy()
    for idx in polar_indices:
        vector = out[idx] - center
        radius = float(np.linalg.norm(vector))
        if radius < 1e-8:
            vector = np.array([1.0, 0.0, 0.0])
            radius = 1.0
        if radius < desired:
            out[idx] += alpha * (desired - radius) * vector / radius
    return out


def _active_weight(bundle: ConditionBundle, kind: str) -> float:
    return max(
        (constraint.applied_weight for constraint in bundle.constraints if constraint.kind == kind),
        default=0.0,
    )


def _rigidity_indices(molecule: Molecule) -> list[int]:
    aromatic = [
        molecule.atom_index[atom.id]
        for atom in molecule.atoms
        if atom.element != "H" and molecule.is_aromatic(atom.id)
    ]
    if len(aromatic) >= 4:
        return aromatic
    return [
        molecule.atom_index[atom.id] for atom in molecule.atoms if atom.element != "H"
    ]


def _optimize(
    coords: np.ndarray,
    bundle: ConditionBundle,
    bond_indices: list[int],
    angles: list[tuple[Atom, Atom, Atom, float, float, float, str]],
    nonbonded: list[tuple[int, int, float]],
    iterations: int,
    learning_rate: float,
) -> np.ndarray:
    coords = coords.copy()
    m = np.zeros_like(coords)
    v = np.zeros_like(coords)
    beta1, beta2, epsilon = 0.9, 0.999, 1e-8
    for step in range(1, iterations + 1):
        _, grad = _bond_angle_energy_grad(coords, bundle.molecule, bond_indices, angles, nonbonded)
        gradient_norm = float(np.linalg.norm(grad))
        if gradient_norm > 500.0:
            grad *= 500.0 / gradient_norm
        m = beta1 * m + (1.0 - beta1) * grad
        v = beta2 * v + (1.0 - beta2) * grad * grad
        m_hat = m / (1.0 - beta1**step)
        v_hat = v / (1.0 - beta2**step)
        lr = learning_rate * (0.45 + 0.55 * (1.0 - step / max(1, iterations)))
        coords -= lr * m_hat / (np.sqrt(v_hat) + epsilon)
        if step % 12 == 0:
            coords -= coords.mean(axis=0, keepdims=True)
    return _repair_bond_lengths(coords, bundle.molecule, bond_indices, cycles=3)


def _repair_bond_lengths(
    coords: np.ndarray,
    molecule: Molecule,
    bond_indices: list[int],
    cycles: int,
) -> np.ndarray:
    out = coords.copy()
    for _ in range(cycles):
        for bond_idx in bond_indices:
            bond = molecule.bonds[bond_idx]
            left = molecule.atoms[molecule.atom_index[bond.a]]
            right = molecule.atoms[molecule.atom_index[bond.b]]
            target, _, _ = bond_spec(left, right, bond)
            i = molecule.atom_index[bond.a]
            j = molecule.atom_index[bond.b]
            delta = out[i] - out[j]
            distance = float(np.linalg.norm(delta))
            if distance < 1e-9:
                continue
            correction = 0.5 * (distance - target) * delta / distance
            out[i] -= correction
            out[j] += correction
    out -= out.mean(axis=0, keepdims=True)
    return out


def _geometry_quality(coords: np.ndarray, molecule: Molecule) -> dict[str, Any]:
    report = validate_geometry(coords, molecule)
    return {
        "passed": report["summary"]["passed"],
        "bond_violations": report["summary"]["bond_violations"],
        "angle_violations": report["summary"]["angle_violations"],
        "max_bond_excess": report["summary"]["max_bond_excess"],
        "max_angle_excess": report["summary"]["max_angle_excess"],
    }


def _quality_tuple(quality: dict[str, Any]) -> tuple[float, float, float]:
    return (
        0.0 if quality["passed"] else 1.0,
        float(quality["bond_violations"]) * 10.0 + float(quality["angle_violations"]),
        float(quality["max_bond_excess"]) + float(quality["max_angle_excess"]) / 10.0,
    )


def generate_coordinates(
    bundle: ConditionBundle,
    seed: int,
    steps: int,
    inner_iterations: int = 80,
    max_attempts: int = 3,
) -> dict[str, Any]:
    if steps <= 0:
        raise ValueError("steps must be positive")
    molecule = bundle.molecule
    bond_indices = list(range(len(molecule.bonds)))
    angles = _angle_triples(molecule)
    topo = _topological_distances(molecule)
    nonbonded: list[tuple[int, int, float]] = []
    for i, left in enumerate(molecule.atoms):
        for j in range(i + 1, len(molecule.atoms)):
            right = molecule.atoms[j]
            if topo[(left.id, right.id)] <= 2:
                continue
            minimum = 1.75 if "H" in {left.element, right.element} else 2.10
            nonbonded.append((i, j, minimum))
    rigidity_indices = _rigidity_indices(molecule)
    rigidity_weight = _active_weight(bundle, "rigidity")
    extension_weight = max(
        _active_weight(bundle, "solubility"),
        _active_weight(bundle, "polar_extension"),
    )
    attempts: list[dict[str, Any]] = []
    best: tuple[tuple[float, float, float], np.ndarray, dict[str, Any]] | None = None
    for attempt in range(max_attempts):
        latent, rng = _initial_latent(bundle, seed, attempt)
        initial_latent = latent.copy()
        rng_state_sha256 = sha256_text(
            json.dumps(rng.bit_generator.state, sort_keys=True, separators=(",", ":"))
        )
        coords = latent * 1.6
        step_logs: list[dict[str, Any]] = []
        coordinate_hash = ""
        for macro_step in range(steps):
            drive = np.resize(bundle.vector, latent.size).reshape(latent.shape)
            latent = np.tanh(0.88 * latent + 0.12 * drive)
            coords += 0.02 * latent
            coords = _optimize(
                coords,
                bundle,
                bond_indices,
                angles,
                nonbonded,
                inner_iterations,
                learning_rate=0.055,
            )
            if rigidity_weight > 0:
                coords = _planarize(
                    coords,
                    rigidity_indices,
                    alpha=min(0.65, 0.20 + 0.40 * min(1.0, rigidity_weight)),
                )
                coords = _optimize(
                    coords,
                    bundle,
                    bond_indices,
                    angles,
                    nonbonded,
                    max(18, inner_iterations // 2),
                    learning_rate=0.035,
                )
            if extension_weight > 0 and rigidity_weight == 0:
                coords = _stretch_polar_atoms(
                    coords,
                    molecule,
                    alpha=min(0.45, 0.15 + 0.30 * min(1.0, extension_weight)),
                )
                coords = _optimize(
                    coords,
                    bundle,
                    bond_indices,
                    angles,
                    nonbonded,
                    max(10, inner_iterations // 4),
                    learning_rate=0.030,
                )
            coords -= coords.mean(axis=0, keepdims=True)
            rounded = np.round(coords, 10)
            coordinate_hash = sha256_bytes(rounded.astype("<f8").tobytes(order="C"))
            step_logs.append(
                {
                    "step": macro_step + 1,
                    "coordinate_sha256": coordinate_hash,
                    "latent_sha256": sha256_bytes(latent.astype("<f8").tobytes(order="C")),
                    "atom_types": [atom.element for atom in molecule.atoms],
                    "valence_ok": not bool(molecule.valence_issues()),
                }
            )
        coords = np.round(coords, 10)
        quality = _geometry_quality(coords, molecule)
        attempt_log = {
            "attempt": attempt + 1,
            "initial_latent_sha256": sha256_bytes(
                initial_latent.astype("<f8").tobytes(order="C")
            ),
            "rng_state_sha256": rng_state_sha256,
            "seed_digest": sha256_text(bundle.vector_sha256 + f":{seed}:{attempt}"),
            "quality": quality,
            "steps": step_logs,
        }
        attempts.append(attempt_log)
        candidate = (_quality_tuple(quality), coords, attempt_log)
        if best is None or candidate[0] < best[0]:
            best = candidate
        if quality["passed"]:
            break
    assert best is not None
    best_quality = best[2]["quality"]
    return {
        "coordinates": best[1],
        "geometry_quality": best_quality,
        "attempts": attempts,
        "selected_attempt": best[2]["attempt"],
        "steps": steps,
        "seed": seed,
        "inner_iterations": inner_iterations,
        "latent_seed_sha256": best[2]["seed_digest"],
        "coordinate_sha256": sha256_bytes(best[1].astype("<f8").tobytes(order="C")),
        "rng_initial_state_sha256": best[2]["rng_state_sha256"],
    }


def _angle_degrees(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    left = a - b
    right = c - b
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator < 1e-12:
        return 0.0
    cosine = float(np.dot(left, right) / denominator)
    return math.degrees(math.acos(float(np.clip(cosine, -1.0, 1.0))))


def _bucket_update(bucket: dict[str, Any], signed: float, absolute: float, within: bool) -> None:
    bucket["count"] += 1
    bucket["_sum_signed"] += signed
    bucket["_sum_abs"] += absolute
    bucket["max_abs_deviation"] = max(bucket["max_abs_deviation"], absolute)
    if not within:
        bucket["out_of_range_count"] += 1


def _finalize_bucket(bucket: dict[str, Any]) -> None:
    count = max(1, bucket.pop("count"))
    bucket["count"] = count
    bucket["mean_signed_deviation"] = round(bucket.pop("_sum_signed") / count, 4)
    bucket["mean_abs_deviation"] = round(bucket.pop("_sum_abs") / count, 4)
    bucket["max_abs_deviation"] = round(bucket["max_abs_deviation"], 4)


def validate_geometry(coords: np.ndarray, molecule: Molecule) -> dict[str, Any]:
    coords = np.asarray(coords, dtype=float)
    if coords.shape != (len(molecule.atoms), 3):
        raise ValueError("coordinate shape does not match molecule")
    bond_buckets: dict[str, dict[str, Any]] = {}
    angle_buckets: dict[str, dict[str, Any]] = {}
    bond_records: list[dict[str, Any]] = []
    angle_records: list[dict[str, Any]] = []
    bond_violations: list[dict[str, Any]] = []
    angle_violations: list[dict[str, Any]] = []
    max_bond_excess = 0.0
    max_angle_excess = 0.0

    for bond_idx, bond in enumerate(molecule.bonds):
        left = molecule.atoms[molecule.atom_index[bond.a]]
        right = molecule.atoms[molecule.atom_index[bond.b]]
        target, lower, upper = bond_spec(left, right, bond)
        i = molecule.atom_index[bond.a]
        j = molecule.atom_index[bond.b]
        actual = float(np.linalg.norm(coords[i] - coords[j]))
        signed = actual - target
        absolute = abs(signed)
        within = lower <= actual <= upper
        if actual < lower:
            excess = lower - actual
        elif actual > upper:
            excess = actual - upper
        else:
            excess = 0.0
        max_bond_excess = max(max_bond_excess, excess)
        pair = "-".join(sorted((left.element, right.element)))
        order_label = "aromatic" if bond.aromatic and bond.order == 1.5 else f"{bond.order:g}"
        bucket_key = f"{pair}:{order_label}"
        bucket = bond_buckets.setdefault(
            bucket_key,
            {
                "pair": pair,
                "bond_order": order_label,
                "count": 0,
                "_sum_signed": 0.0,
                "_sum_abs": 0.0,
                "max_abs_deviation": 0.0,
                "out_of_range_count": 0,
            },
        )
        _bucket_update(bucket, signed, absolute, within)
        record = {
            "bond_index": bond_idx,
            "atom_ids": [left.id, right.id],
            "elements": [left.element, right.element],
            "bond_order": bond.order,
            "target_length": round(target, 4),
            "allowed_range": [round(lower, 4), round(upper, 4)],
            "actual_length": round(actual, 4),
            "signed_deviation": round(signed, 4),
            "absolute_deviation": round(absolute, 4),
            "within_range": within,
        }
        bond_records.append(record)
        if not within:
            violation = dict(record)
            violation["excess_angstrom"] = round(excess, 4)
            violation["message"] = (
                f"键 {left.id}-{right.id} 长度 {actual:.4f} Å 超出 "
                f"[{lower:.4f}, {upper:.4f}] Å，超出 {excess:.4f} Å"
            )
            bond_violations.append(violation)

    for atom_a, central, atom_b, target, lower, upper, hybrid in _angle_triples(molecule):
        i = molecule.atom_index[central.id]
        j = molecule.atom_index[atom_a.id]
        k = molecule.atom_index[atom_b.id]
        actual = _angle_degrees(coords[j], coords[i], coords[k])
        signed = actual - target
        absolute = abs(signed)
        within = lower <= actual <= upper
        if actual < lower:
            excess = lower - actual
        elif actual > upper:
            excess = actual - upper
        else:
            excess = 0.0
        max_angle_excess = max(max_angle_excess, excess)
        neighbor_elements = "-".join(sorted((atom_a.element, atom_b.element)))
        bucket_key = f"{neighbor_elements}-{central.element}:{hybrid}"
        bucket = angle_buckets.setdefault(
            bucket_key,
            {
                "neighbor_central_elements": bucket_key.split(":")[0],
                "hybridization": hybrid,
                "count": 0,
                "_sum_signed": 0.0,
                "_sum_abs": 0.0,
                "max_abs_deviation": 0.0,
                "out_of_range_count": 0,
            },
        )
        _bucket_update(bucket, signed, absolute, within)
        record = {
            "atom_ids": [atom_a.id, central.id, atom_b.id],
            "central_atom_id": central.id,
            "hybridization": hybrid,
            "target_angle_deg": round(target, 4),
            "allowed_range_deg": [round(lower, 4), round(upper, 4)],
            "actual_angle_deg": round(actual, 4),
            "signed_deviation_deg": round(signed, 4),
            "absolute_deviation_deg": round(absolute, 4),
            "within_range": within,
        }
        angle_records.append(record)
        if not within:
            violation = dict(record)
            violation["excess_deg"] = round(excess, 4)
            violation["message"] = (
                f"键角 {atom_a.id}-{central.id}-{atom_b.id} 为 {actual:.4f}°，"
                f"超出 [{lower:.4f}, {upper:.4f}]°，超出 {excess:.4f}°"
            )
            angle_violations.append(violation)

    for bucket in bond_buckets.values():
        _finalize_bucket(bucket)
    for bucket in angle_buckets.values():
        _finalize_bucket(bucket)
    passed = not bond_violations and not angle_violations
    return {
        "summary": {
            "passed": passed,
            "bond_count": len(bond_records),
            "angle_count": len(angle_records),
            "bond_violations": len(bond_violations),
            "angle_violations": len(angle_violations),
            "max_bond_excess": round(max_bond_excess, 4),
            "max_angle_excess": round(max_angle_excess, 4),
            "bond_length_range_angstrom": "element-pair and bond-order specific",
            "bond_angle_range_deg": "hybridization specific",
        },
        "bond_type_buckets": dict(sorted(bond_buckets.items())),
        "angle_type_buckets": dict(sorted(angle_buckets.items())),
        "bonds": bond_records,
        "angles": angle_records,
        "bond_violations": bond_violations,
        "angle_violations": angle_violations,
    }


def geometry_report_for_batch(candidate_reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    total_bonds = sum(report["summary"]["bond_count"] for report in candidate_reports.values())
    total_angles = sum(report["summary"]["angle_count"] for report in candidate_reports.values())
    bond_violations = sum(
        report["summary"]["bond_violations"] for report in candidate_reports.values()
    )
    angle_violations = sum(
        report["summary"]["angle_violations"] for report in candidate_reports.values()
    )
    generated_reports = [
        report
        for report in candidate_reports.values()
        if report.get("status") in {"passed", "failed"}
    ]
    return {
        "summary": {
            "candidates": len(candidate_reports),
            "generated_candidates": len(generated_reports),
            "bond_count": total_bonds,
            "angle_count": total_angles,
            "bond_violations": bond_violations,
            "angle_violations": angle_violations,
            "passed": bool(generated_reports)
            and bond_violations == 0
            and angle_violations == 0,
        },
        "candidates": candidate_reports,
    }
