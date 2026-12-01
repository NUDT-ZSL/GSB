"""Skill-adjacent candidate job recommendation over a typed heterogeneous graph.

Pipeline stages:

    generate_graph  -> fixed-seed skewed job/skill/resume graph
    validate_graph  -> locatable error objects + non-zero business exit code
    sample_for_target -> power-of-two degree buckets + down-weighted quota sampling
    aggregate_preference -> per-edge-type weighted means, concatenated preference
    rank_candidates -> normalized cosine ranking with stable secondary key
    build_contributions -> additive per-neighbor contribution ledger
    build_coverage -> explicit coverage / gap report
    run_pipeline / merge_bundles -> whole run and shard-and-merge equivalence
"""

__version__ = "1.0.0"

RESULT_FORMAT = "skillrec-result/v1"
GRAPH_FORMAT = "skill-assoc-graph/v1"
