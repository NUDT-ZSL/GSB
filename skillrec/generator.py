"""Fixed-seed generator for the skewed job-skill-resume association graph.

The generator runs entirely locally with NumPy's seeded ``default_rng``.
Skill popularity follows a heavy-tailed Zipf law so a small number of hot skill
nodes are reused by many jobs (the degree skew the sampling design targets).
A few deterministic scenario nodes are injected to exercise empty neighbourhood,
budget shortfall, missing relation type and degenerate preference markers.
"""

from __future__ import annotations

import argparse
from typing import Any

import numpy as np

from . import GRAPH_FORMAT
from .graph_io import dump_json
from .schema import DEFAULT_CHANNELS
from .sampling import build_pool


def _feature_vector(rng: np.random.Generator, dim: int) -> list[float]:
    return [round(float(value), 6) for value in rng.normal(0.0, 1.0, size=dim)]


def generate_graph(
    seed: int = 20261202,
    n_jobs: int = 44,
    n_skills: int = 64,
    n_resumes: int = 36,
    block_dim: int = 4,
    channels: list[str] | None = None,
) -> dict[str, Any]:
    channels = list(channels or DEFAULT_CHANNELS)
    feature_dim = len(channels) * block_dim
    rng = np.random.default_rng(seed)

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    def add_node(node_id: str, node_type: str, features: list[float]) -> None:
        nodes.append({"id": node_id, "type": node_type, "features": features})

    def add_edge(edge_type: str, source: str, target: str, weight: float) -> str:
        edge_id = f"e{len(edges):04d}"
        edges.append(
            {
                "id": edge_id,
                "type": edge_type,
                "source": source,
                "target": target,
                "weight": round(float(weight), 3),
            }
        )
        return edge_id

    job_ids = [f"job:j{index:03d}" for index in range(n_jobs)]
    skill_ids = [f"skill:s{index:03d}" for index in range(n_skills)]
    resume_ids = [f"resume:r{index:03d}" for index in range(n_resumes)]

    # Heavy-tailed skill popularity: hot skills get chosen far more often.
    hotness = rng.zipf(1.6, size=n_skills).astype(np.float64)
    hotness = hotness + rng.uniform(0.0, 0.5, size=n_skills)
    skill_probs = hotness / hotness.sum()

    for job_id in job_ids:
        add_node(job_id, "job", _feature_vector(rng, feature_dim))
    for index, skill_id in enumerate(skill_ids):
        vector = _feature_vector(rng, feature_dim)
        # Skill-statistics signal in the job_skill feature block (block 0).
        popularity_signal = 3.0 * (hotness[index] / hotness.max())
        for offset in range(block_dim):
            vector[offset] = round(vector[offset] + popularity_signal * rng.uniform(0.6, 1.2), 6)
        add_node(skill_id, "skill", vector)
    for resume_id in resume_ids:
        vector = _feature_vector(rng, feature_dim)
        # Resume experience signal in the resume_skill block (last block).
        experience = rng.uniform(2.0, 9.0)
        start = (len(channels) - 1) * block_dim
        for offset in range(block_dim):
            vector[start + offset] = round(vector[start + offset] + experience * rng.uniform(0.7, 1.1), 6)
        add_node(resume_id, "resume", vector)

    # job_skill edges: each job requires 3..8 distinct skills, popularity-biased.
    for job_id in job_ids:
        k = int(rng.integers(3, 9))
        chosen = rng.choice(n_skills, size=min(k, n_skills), replace=False, p=skill_probs)
        for skill_index in chosen:
            add_edge("job_skill", job_id, skill_ids[int(skill_index)], rng.uniform(0.6, 1.6))

    # skill_skill edges: canonical undirected pairs, preferentially hot skills.
    seen_skill_pairs: set[tuple[str, str]] = set()
    target_ss_edges = n_skills * 2
    attempts = 0
    while len(seen_skill_pairs) < target_ss_edges and attempts < target_ss_edges * 20:
        attempts += 1
        left = int(rng.choice(n_skills, p=skill_probs))
        right = int(rng.choice(n_skills, p=skill_probs))
        if left == right:
            continue
        pair = (min(left, right), max(left, right))
        if pair in seen_skill_pairs:
            continue
        seen_skill_pairs.add(pair)
        add_edge("skill_skill", skill_ids[pair[0]], skill_ids[pair[1]], rng.uniform(0.5, 1.5))

    # resume_skill edges: each resume evidences 2..7 skills, popularity-biased.
    for resume_id in resume_ids:
        k = int(rng.integers(2, 8))
        chosen = rng.choice(n_skills, size=min(k, n_skills), replace=False, p=skill_probs)
        for skill_index in chosen:
            add_edge("resume_skill", resume_id, skill_ids[int(skill_index)], rng.uniform(0.5, 2.0))

    # ---- Deterministic scenario nodes for coverage-marker acceptance ----
    unit = [1.0] * feature_dim
    add_node("job:special_empty", "job", list(unit))

    add_node("job:special_sparse", "job", list(unit))
    add_node(
        "skill:special_low1",
        "skill",
        [2.0, 1.0, 0.5, 0.25] + [0.0] * (feature_dim - block_dim),
    )
    add_node(
        "skill:special_low2",
        "skill",
        [1.5, 0.5, 0.5, 0.5] + [0.0] * (feature_dim - block_dim),
    )
    add_edge("job_skill", "job:special_sparse", "skill:special_low1", 1.0)
    add_edge("job_skill", "job:special_sparse", "skill:special_low2", 1.0)

    add_node("job:special_skillonly", "job", list(unit))
    add_node(
        "skill:special_ss1",
        "skill",
        [1.0, 1.0, 1.0, 1.0] + [3.0, 2.0, 1.0, 0.0] + [0.0] * (feature_dim - 2 * block_dim),
    )
    add_node(
        "skill:special_ss2",
        "skill",
        [1.0, 1.0, 1.0, 1.0] + [2.0, 3.0, 0.0, 1.0] + [0.0] * (feature_dim - 2 * block_dim),
    )
    add_edge("job_skill", "job:special_skillonly", "skill:special_ss1", 1.0)
    add_edge("job_skill", "job:special_skillonly", "skill:special_ss2", 1.0)
    add_edge("skill_skill", "skill:special_ss1", "skill:special_ss2", 1.0)

    add_node("job:special_degenerate", "job", list(unit))
    add_node("skill:special_zero", "skill", [0.0] * feature_dim)
    add_edge("job_skill", "job:special_degenerate", "skill:special_zero", 1.0)

    # ---- Job feature vectors are association statistics -----------------
    # Every job's fixed-dim feature vector is the block-concatenated weighted
    # mean of its FULL typed association pool (raw edge weights, no bucket
    # discount).  This keeps candidate job profiles in the same block-aligned
    # semantic space as the sampled target preference vectors, so cosine
    # ranking reflects genuine skill/resume/skill-network adjacency.
    partial_graph = {"nodes": nodes, "edges": edges, "degree_decl": {}}
    for node in nodes:
        if node.get("type") != "job":
            continue
        pool = build_pool(partial_graph, node["id"], channels, downweight=0.0)
        profile = np.zeros(feature_dim, dtype=np.float64)
        for block_index, edge_type in enumerate(channels):
            lo = block_index * block_dim
            hi = lo + block_dim
            items = [item for item in pool if item["edge_type"] == edge_type]
            if not items:
                continue
            weights = np.array([item["edge_weight"] for item in items], dtype=np.float64)
            rows = np.array(
                [next(n["features"] for n in nodes if n["id"] == item["neighbor_id"]) for item in items],
                dtype=np.float64,
            )[:, lo:hi]
            profile[lo:hi] = (weights[:, None] * rows).sum(axis=0) / weights.sum()
        node["features"] = [round(float(value), 6) for value in profile]

    # ---- adjacency + degree declarations (consistent by construction) --
    adjacency: dict[str, list[str]] = {node["id"]: [] for node in nodes}
    for edge in edges:
        adjacency.setdefault(edge["source"], []).append(edge["id"])
        adjacency.setdefault(edge["target"], []).append(edge["id"])
    degree_decl = {node_id: len(edge_ids) for node_id, edge_ids in adjacency.items()}

    graph = {
        "format": GRAPH_FORMAT,
        "meta": {
            "seed": seed,
            "generator": "skillrec.generator.generate_graph",
            "feature_dim": feature_dim,
            "block_dim": block_dim,
            "channels": channels,
            "counts": {
                "job": n_jobs + 4,
                "skill": n_skills + 5,
                "resume": n_resumes,
                "edges": len(edges),
            },
            "scenarios": [
                "job:special_empty",
                "job:special_sparse",
                "job:special_skillonly",
                "job:special_degenerate",
            ],
        },
        "nodes": nodes,
        "edges": edges,
        "adjacency": adjacency,
        "degree_decl": degree_decl,
    }
    return graph


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the fixed-seed skill association graph")
    parser.add_argument("--out", required=True, help="output JSON path")
    parser.add_argument("--seed", type=int, default=20261202)
    parser.add_argument("--jobs", type=int, default=44)
    parser.add_argument("--skills", type=int, default=64)
    parser.add_argument("--resumes", type=int, default=36)
    parser.add_argument("--block-dim", type=int, default=4)
    args = parser.parse_args(argv)
    graph = generate_graph(
        seed=args.seed,
        n_jobs=args.jobs,
        n_skills=args.skills,
        n_resumes=args.resumes,
        block_dim=args.block_dim,
    )
    dump_json(args.out, graph)
    print(f"generated graph: {args.out} "
          f"(nodes={len(graph['nodes'])}, edges={len(graph['edges'])}, seed={args.seed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
