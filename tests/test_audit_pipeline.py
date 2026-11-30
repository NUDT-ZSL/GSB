from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from kg_audit.constraints import evaluate_constraints
from kg_audit.errors import ErrorCollector
from kg_audit.graph import EdgeKey, load_graph
from kg_audit.io_utils import load_json_file
from kg_audit.model import EmbeddingModel, TrainingConfig, train_model
from kg_audit.negatives import build_training_negatives
from kg_audit.ontology import Ontology
from kg_audit.pipeline import AuditPipeline, PipelineConfig, _score_all_candidates


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def load_ontology() -> Ontology:
    return Ontology.from_dict(load_json_file(DATA / "ontology.json"))


def load_sample_graph():
    ontology = load_ontology()
    errors = ErrorCollector()
    edges, entities, conflicts = load_graph(
        [str(DATA / "triples.jsonl")],
        ontology,
        errors,
    )
    return ontology, errors, edges, entities, conflicts


class GraphNormalizationTests(unittest.TestCase):
    def test_alias_merge_sources_and_conflict_groups(self) -> None:
        _, errors, edges, _, conflicts = load_sample_graph()
        self.assertEqual(errors.items, [])
        key = EdgeKey(
            "machine_learning",
            "is_a",
            "artificial_intelligence",
        )
        self.assertIn(key, edges)
        self.assertEqual(
            sorted(edges[key].sources),
            ["doc-a-v1", "doc-a-v2", "doc-synonym"],
        )
        self.assertAlmostEqual(edges[key].confidence, 0.92)
        self.assertEqual(
            sorted({group.kind for group in conflicts}),
            ["direction_conflict", "relation_mutex_conflict"],
        )
        reverse_group = next(
            group for group in conflicts if group.kind == "direction_conflict"
        )
        self.assertEqual(len(reverse_group.edges), 2)

    def test_type_constrained_negative_sampling_is_reproducible(self) -> None:
        ontology, _, edges, entities, _ = load_sample_graph()
        positives = sorted(edges)
        first = build_training_negatives(
            positives,
            edges=edges,
            entities=entities,
            ontology=ontology,
            count=3,
            seed=41,
        )
        second = build_training_negatives(
            positives,
            edges=edges,
            entities=entities,
            ontology=ontology,
            count=3,
            seed=41,
        )
        self.assertEqual(
            {
                key: [sample.to_dict() for sample in samples]
                for key, samples in first.items()
            },
            {
                key: [sample.to_dict() for sample in samples]
                for key, samples in second.items()
            },
        )
        truth = set(edges)
        for positive, samples in first.items():
            definition = ontology.relation_definition(positive.relation)
            assert definition is not None
            for sample in samples:
                self.assertNotIn(sample.key, truth)
                if sample.side == "head":
                    self.assertTrue(
                        set(entities[sample.replacement].types).intersection(
                            definition.domain
                        )
                    )
                else:
                    self.assertTrue(
                        set(entities[sample.replacement].types).intersection(
                            definition.range
                        )
                    )


class ModelTests(unittest.TestCase):
    def test_snapshot_roundtrip_reproduces_scores(self) -> None:
        ontology, _, edges, entities, _ = load_sample_graph()
        positives = sorted(edges)
        negatives = build_training_negatives(
            positives,
            edges=edges,
            entities=entities,
            ontology=ontology,
            count=2,
            seed=99,
        )
        config = TrainingConfig(
            dimension=8,
            epochs=25,
            learning_rate=0.05,
            margin=1.0,
            regularization=0.0001,
            seed=99,
            negatives_per_positive=2,
        )
        model = train_model(
            positives,
            negatives,
            entity_ids=sorted(entities),
            relation_ids=sorted(ontology.relations),
            config=config,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "snapshot.npz"
            model.save(snapshot)
            restored = EmbeddingModel.load(snapshot)
        self.assertEqual(restored.entity_ids, model.entity_ids)
        self.assertEqual(restored.relation_ids, model.relation_ids)
        self.assertEqual(restored.hyperparameters, model.hyperparameters)
        np.testing.assert_allclose(restored.entity_vectors, model.entity_vectors)
        for key in positives:
            self.assertAlmostEqual(
                restored.score_key(key),
                model.score_key(key),
                places=15,
            )
        self.assertIn("evaluated_by", restored.relation_ids)

    def test_equal_scores_use_lexical_tie_break_independent_of_insertion(self) -> None:
        ontology = Ontology.from_dict(
            {
                "name": "tie",
                "entity_types": ["method"],
                "entities": {
                    "a": {"types": ["method"]},
                    "b": {"types": ["method"]},
                    "c": {"types": ["method"]},
                },
                "relations": {
                    "r": {"domain": ["method"], "range": ["method"]}
                },
            }
        )
        entities = ontology.entities
        model = EmbeddingModel(
            entity_ids=["a", "b", "c"],
            relation_ids=["r"],
            entity_vectors=np.zeros((3, 4), dtype=np.float64),
            relation_vectors=np.zeros((1, 4), dtype=np.float64),
            hyperparameters={"seed": 1},
        )
        keys = [
            EdgeKey("b", "r", "a"),
            EdgeKey("a", "r", "c"),
            EdgeKey("a", "r", "b"),
        ]
        from kg_audit.candidates import Candidate

        forward = {key: Candidate(key=key) for key in keys}
        backward = {key: Candidate(key=key) for key in reversed(keys)}
        config = PipelineConfig(
            ontology_file="unused",
            triple_files=[],
            candidate_files=[],
            incremental_triple_files=[],
            output_dir="unused",
            seed=1,
            negatives_per_positive=1,
        )
        first = _score_all_candidates(
            forward,
            model=model,
            edges={},
            entities=entities,
            ontology=ontology,
            config=config,
        )
        second = _score_all_candidates(
            backward,
            model=model,
            edges={},
            entities=entities,
            ontology=ontology,
            config=config,
        )
        expected = [
            EdgeKey("a", "r", "b"),
            EdgeKey("a", "r", "c"),
            EdgeKey("b", "r", "a"),
        ]
        self.assertEqual([item[0] for item in first], expected)
        self.assertEqual([item[0] for item in second], expected)
        self.assertEqual(
            len({round(item[2]["score"], 15) for item in first}),
            1,
        )


class ConstraintTests(unittest.TestCase):
    def test_cardinality_mutex_hierarchy_and_direction(self) -> None:
        ontology, _, edges, _, conflicts = load_sample_graph()

        cardinality = evaluate_constraints(
            EdgeKey(
                "machine_learning",
                "is_a",
                "natural_language_processing",
            ),
            edges=edges,
            conflict_groups=conflicts,
            ontology=ontology,
        )
        self.assertIn(
            "CARD:is_a:max_per_head",
            [item["constraint_id"] for item in cardinality],
        )

        mutex = evaluate_constraints(
            EdgeKey("deep_learning", "part_of", "artificial_intelligence"),
            edges=edges,
            conflict_groups=conflicts,
            ontology=ontology,
        )
        self.assertIn(
            "MUTEX:is_a:part_of",
            [item["constraint_id"] for item in mutex],
        )

        hierarchy = evaluate_constraints(
            EdgeKey(
                "natural_language_processing",
                "narrower_than",
                "artificial_intelligence",
            ),
            edges=edges,
            conflict_groups=conflicts,
            ontology=ontology,
        )
        self.assertIn(
            "HIER:narrower_than:broader_than",
            [item["constraint_id"] for item in hierarchy],
        )

        direction = evaluate_constraints(
            EdgeKey(
                "artificial_intelligence",
                "related_to",
                "natural_language_processing",
            ),
            edges=edges,
            conflict_groups=conflicts,
            ontology=ontology,
        )
        self.assertIn(
            "DIRECTION-REVERSE:related_to",
            [item["constraint_id"] for item in direction],
        )

        passed = evaluate_constraints(
            EdgeKey(
                "computer_vision",
                "narrower_than",
                "artificial_intelligence",
            ),
            edges=edges,
            conflict_groups=conflicts,
            ontology=ontology,
        )
        self.assertEqual(passed, [])


class EndToEndTests(unittest.TestCase):
    def test_pipeline_outputs_review_evidence_errors_and_incremental_consistency(
        self,
    ) -> None:
        base_config = PipelineConfig.from_file(DATA / "config.json", cwd=ROOT)
        with tempfile.TemporaryDirectory() as temp_dir:
            config = replace(base_config, output_dir=temp_dir)
            report = AuditPipeline(config).run()
            output = Path(temp_dir)

            self.assertEqual(report["graph"]["edge_count"], 11)
            self.assertEqual(len(report["graph"]["conflict_groups"]), 2)
            self.assertGreater(report["training"]["negative_count"], 0)
            self.assertEqual(report["candidates"]["stats"]["ranked_count"], 11)
            self.assertEqual(
                report["candidates"]["stats"]["evidence_pending_count"], 1
            )

            codes = {item["code"] for item in report["errors"]["items"]}
            self.assertTrue({"E1001", "E1002", "E1003", "E1004"}.issubset(codes))
            self.assertEqual(report["errors"]["raw_occurrences"], 16)

            top = report["candidates"]["top_k"]
            scores = [item["final_score"] for item in top]
            self.assertEqual(scores, sorted(scores, reverse=True))
            self.assertEqual([item["rank"] for item in top], list(range(1, 11)))

            violation_ids = {
                constraint_id
                for item in report["candidates"]["review_list"]
                for constraint_id in item["violation_constraint_ids"]
            }
            self.assertIn("CARD:is_a:max_per_head", violation_ids)
            self.assertIn("MUTEX:is_a:part_of", violation_ids)
            self.assertIn("HIER:narrower_than:broader_than", violation_ids)
            self.assertIn("DIRECTION-REVERSE:related_to", violation_ids)

            self.assertTrue(report["candidates"]["review_list"])
            for item in report["candidates"]["review_list"]:
                self.assertTrue(item["source_doc_ids"])
            for item in report["candidates"]["evidence_pending"]:
                self.assertEqual(item["source_doc_ids"], [])

            incremental = report["incremental"]
            self.assertTrue(incremental["enabled"])
            self.assertTrue(incremental["comparison"]["consistent"])
            self.assertEqual(
                incremental["comparison"]["difference_count"],
                0,
            )
            self.assertTrue(incremental["affected_entities"])

            snapshot = EmbeddingModel.load(output / "embedding_snapshot.npz")
            sample = top[0]
            key = EdgeKey(**sample["candidate"])
            self.assertAlmostEqual(
                snapshot.score_key(key),
                sample["score_decomposition"]["positive_term"]["embedding_score"],
                places=12,
            )
            for name in (
                "run_report.json",
                "review_list.json",
                "top_candidates.json",
                "evidence_pending.json",
                "error_summary.json",
                "graph_summary.json",
                "embedding_snapshot.npz",
                "negative_samples.jsonl",
                "incremental_report.json",
            ):
                self.assertTrue((output / name).exists(), name)

            second_dir = output / "second"
            second_report = AuditPipeline(
                replace(config, output_dir=str(second_dir))
            ).run()
            self.assertEqual(
                [item["final_score"] for item in top],
                [
                    item["final_score"]
                    for item in second_report["candidates"]["top_k"]
                ],
            )


if __name__ == "__main__":
    unittest.main()
