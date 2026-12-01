"""端到端与单元测试，仅使用标准库 unittest。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from legal_reorder.cli import main
from legal_reorder.config import CONNECTIVE_PRIORITY
from legal_reorder.errors import (
    AnchorOutOfRangeError,
    DuplicateIdError,
    EmptyInputError,
    TermNotFoundError,
)
from legal_reorder.evaluation import evaluate_samples
from legal_reorder.graph import build_graph
from legal_reorder.io_utils import (
    build_surface_index,
    load_citations,
    load_fragments,
    load_terms,
)
from legal_reorder.persistence import Store
from legal_reorder.pipeline import run_pipeline
from legal_reorder.preprocess import build_sentences, cn_to_int, split_sentences
from legal_reorder.reorder import EXACT_LIMIT, solve
from legal_reorder.revision import apply_revision
from legal_reorder.scoring import baseline_report, confidence_report

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


class PreprocessTest(unittest.TestCase):
    def test_cn_to_int(self):
        self.assertEqual(cn_to_int("二"), 2)
        self.assertEqual(cn_to_int("十"), 10)
        self.assertEqual(cn_to_int("二十三"), 23)
        self.assertEqual(cn_to_int("105"), 105)

    def test_split_sentences(self):
        pieces = split_sentences("第一句。第二句；第三句！")
        self.assertEqual(pieces, ["第一句。", "第二句；", "第三句！"])

    def test_term_normalization_and_oov(self):
        fragments = load_fragments(DATA / "fragments_v1.json")
        index = build_surface_index(load_terms(DATA / "terms.json"))
        sentences = build_sentences(fragments, index)
        s1 = next(s for s in sentences if s.sent_id == "S1")
        self.assertIn("申请人", s1.terms)
        self.assertIn("行政许可", s1.terms)
        self.assertTrue(all(not t.is_oov or t.term is None for t in s1.tokens))

    def test_anchor_extraction(self):
        fragments = load_fragments(DATA / "fragments_v1.json")
        index = build_surface_index(load_terms(DATA / "terms.json"))
        sentences = build_sentences(fragments, index)
        s8 = next(s for s in sentences if s.sent_id == "S8")
        surfaces = {anchor.surface for anchor in s8.anchors}
        self.assertIn("本条第二项", surfaces)
        self.assertIn("该款", surfaces)


class GraphTest(unittest.TestCase):
    def _graph(self, version="v1"):
        fragments = load_fragments(DATA / f"fragments_{version}.json")
        index = build_surface_index(load_terms(DATA / "terms.json"))
        sentences = build_sentences(fragments, index)
        return build_graph(sentences, load_citations(DATA / "citations.json"))

    def test_three_clue_types_present(self):
        graph = self._graph()
        types = {clue.clue_type for clue in graph.clues}
        self.assertIn("anaphora", types)
        self.assertIn("connective", types)
        self.assertIn("shared_term", types)

    def test_cross_item_anaphora_is_weak(self):
        graph = self._graph()
        for edge in graph.edges:
            if edge.weak:
                self.assertTrue(edge.cross_item)

    def test_demonstrative_resolves_within_item(self):
        graph = self._graph("v2")
        s8 = next(s for s in graph.sentences if s.sent_id == "S8")
        demonstrative = next(
            anchor for anchor in s8.anchors if anchor.kind == "demonstrative_item"
        )
        self.assertEqual(demonstrative.resolved_sentence, "S7")
        self.assertTrue(demonstrative.reliable)


class ReorderTest(unittest.TestCase):
    def test_v1_matches_reference(self):
        result = run_pipeline(
            DATA / "fragments_v1.json",
            DATA / "terms.json",
            DATA / "citations.json",
        )
        self.assertEqual(
            result["reorder"]["order"],
            ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"],
        )
        self.assertEqual(result["reorder"]["method"], "exact_held_karp")

    def test_v2_matches_reference(self):
        result = run_pipeline(
            DATA / "fragments_v2.json",
            DATA / "terms.json",
            DATA / "citations.json",
        )
        self.assertEqual(
            result["reorder"]["order"],
            ["S1", "S2", "S3", "S5", "S6", "S7", "S9", "S8", "S4"],
        )

    def test_coherence_analytic_and_baseline(self):
        result = run_pipeline(
            DATA / "fragments_v1.json",
            DATA / "terms.json",
            DATA / "citations.json",
        )
        graph = result["_graph"]
        confidence, coherence = confidence_report(
            graph, result["reorder"]["order"]
        )
        self.assertEqual(len(confidence), len(graph.sentences))
        self.assertGreater(coherence["coherence_score"], 0)
        _, baseline = baseline_report(graph)
        self.assertIn("coherence_score", baseline)
        self.assertGreater(
            coherence["coherence_score"], baseline["coherence_score"]
        )

    def test_deterministic_tiebreak(self):
        self.assertLess(
            CONNECTIVE_PRIORITY["condition"], CONNECTIVE_PRIORITY["causal"]
        )

    def test_greedy_fallback_covers_all_sentences(self):
        from legal_reorder.config import EXACT_LIMIT

        fragments = {
            "version_id": "synthetic-large",
            "fragments": [
                {
                    "sent_id": f"T{index}",
                    "item_no": (index % 4) + 1,
                    "text": "行政机关应当依法处理申请材料。",
                }
                for index in range(1, EXACT_LIMIT + 3)
            ],
        }
        import tempfile

        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as handle:
            json.dump(fragments, handle, ensure_ascii=False)
            temp_path = handle.name
        result = run_pipeline(temp_path, DATA / "terms.json")
        order = result["reorder"]["order"]
        self.assertEqual(result["reorder"]["method"], "greedy_fallback")
        self.assertEqual(len(order), len(set(order)))
        self.assertEqual(len(order), EXACT_LIMIT + 2)
        Path(temp_path).unlink(missing_ok=True)


class EvaluationTest(unittest.TestCase):
    def test_full_score(self):
        report = evaluate_samples(
            DATA / "annotations.json",
            DATA / "terms.json",
            DATA / "citations.json",
        )
        self.assertEqual(report["summary"]["failure_count"], 0)
        self.assertEqual(
            report["summary"]["mean_position_agreement"], 1.0
        )
        self.assertEqual(report["summary"]["mean_label_hit_rate"], 1.0)


class RevisionTest(unittest.TestCase):
    def test_local_recompute_consistency(self):
        with tempfile.TemporaryDirectory() as tmp:
            revision_path = Path(tmp) / "rev.json"
            revision_path.write_text(
                json.dumps({"text": "申请者提交的申报材料齐全的，主管机关予以受理。"}),
                encoding="utf-8",
            )
            result = apply_revision(
                str(DATA / "fragments_v1.json"),
                str(DATA / "terms.json"),
                str(DATA / "citations.json"),
                "S2",
                json.loads(revision_path.read_text(encoding="utf-8")),
            )
        self.assertTrue(result["consistent"])
        self.assertIsNone(result["first_divergence"])
        closure = set(result["dependency_closure"])
        full_closure_subsequence = [
            sent_id
            for sent_id in result["full_recompute"]["order"]
            if sent_id in closure
        ]
        self.assertEqual(
            result["local"]["order"], full_closure_subsequence
        )
        self.assertEqual(result["merged_order"], result["full_recompute"]["order"])
        self.assertLess(
            len(result["dependency_closure"]),
            len(result["full_recompute"]["order"]),
        )
        self.assertIn("S2", result["dependency_closure"])


class PersistenceTest(unittest.TestCase):
    def test_save_and_lookback(self):
        result = run_pipeline(
            DATA / "fragments_v1.json",
            DATA / "terms.json",
            DATA / "citations.json",
        )
        graph = result["_graph"]
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "store.sqlite"
            with Store(db) as store:
                from legal_reorder.review import build_review_list

                reviews = build_review_list(
                    graph, result["reorder"]["order"]
                )
                store.save_run(
                    run_id="run-x",
                    version_id=result["version_id"],
                    content_hash=result["content_hash"],
                    created_at="2026-01-01T00:00:00+00:00",
                    graph=graph,
                    reorder_result=result["reorder"],
                    confidence=result["confidence"],
                    coherence=result["coherence"],
                    baseline_coherence=result["baseline"]["coherence"],
                    reviews=reviews,
                    payload=result,
                )
                row = store.require_run(run_id="run-x")
                self.assertEqual(row["version_id"], "reg-demo-v1")
                evidence = store.evidence_for_sentence("run-x", "S6")
                self.assertTrue(evidence["edges"])
                clue_id = graph.clues[0].clue_id
                clue_evidence = store.evidence_for_clue("run-x", clue_id)
                self.assertEqual(clue_evidence["clue"]["clue_id"], clue_id)


class ErrorInputTest(unittest.TestCase):
    def test_empty_fragments(self):
        with self.assertRaises(EmptyInputError):
            run_pipeline(
                DATA / "bad_empty.json",
                DATA / "terms.json",
            )

    def test_duplicate_ids(self):
        with self.assertRaises(DuplicateIdError):
            run_pipeline(
                DATA / "bad_duplicate.json",
                DATA / "terms.json",
            )

    def test_anchor_out_of_range(self):
        with self.assertRaises(AnchorOutOfRangeError):
            run_pipeline(
                DATA / "bad_anchor.json",
                DATA / "terms.json",
            )

    def test_strict_missing_terms(self):
        with self.assertRaises(TermNotFoundError):
            run_pipeline(
                DATA / "fragments_v1.json",
                DATA / "terms_empty.json",
                strict_terms=True,
            )

    def test_cli_exit_codes(self):
        cases = [
            (
                ["reorder", "--fragments", str(DATA / "bad_empty.json"),
                 "--terms", str(DATA / "terms.json"),
                 "--db", str(ROOT / "artifacts" / "cli_tmp.sqlite")],
                2,
            ),
            (
                ["reorder", "--fragments", str(DATA / "bad_duplicate.json"),
                 "--terms", str(DATA / "terms.json"),
                 "--db", str(ROOT / "artifacts" / "cli_tmp.sqlite")],
                3,
            ),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                self.assertEqual(main(argv), expected)


if __name__ == "__main__":
    unittest.main()
