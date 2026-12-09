import json
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fabric_stream.boundary import run_boundary_suite
from fabric_stream.generator import FABRIC_NAMES, build_document, generate_corpus
from fabric_stream.parser import StreamParser
from fabric_stream.reference import compare_events, reference_corpus
from fabric_stream.schemes import SCHEME_NAMES, iter_scheme_chunks
from fabric_stream.verify import verify_event_coordinates


def run_scheme(data, scheme, seed=20261209, coalesce=1):
    parser = StreamParser(
        coalesce_bytes=coalesce,
        collect_events=True,
        collect_documents=True,
    )
    for chunk in iter_scheme_chunks(data, scheme, seed):
        parser.feed(chunk)
    parser.close()
    return parser


class FiveSchemeCorrectnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = generate_corpus(docs=24, seed=20261209, fault_rate=0.25)
        cls.reference = reference_corpus(cls.corpus)

    def test_all_five_schemes_match_whole_reference(self):
        for scheme in SCHEME_NAMES:
            with self.subTest(scheme=scheme):
                parser = run_scheme(self.corpus.data, scheme, self.corpus.seed)
                differences = compare_events(parser.events, self.reference["events"])
                self.assertEqual(differences, [], json.dumps(differences[:2], ensure_ascii=False)[:4000])
                self.assertEqual(
                    [doc["status"] for doc in parser.documents],
                    [doc["status"] for doc in self.reference["documents"]],
                )

    def test_whole_scheme_matches_independent_known_boundary_reference(self):
        parser = run_scheme(self.corpus.data, "whole", self.corpus.seed)
        self.assertEqual(compare_events(parser.events, self.reference["events"]), [])

    def test_events_are_ordered_unique_and_complete(self):
        events = self.reference["events"]
        self.assertEqual([event["seq"] for event in events], list(range(len(events))))
        keys = [
            (
                event["doc_index"],
                event["kind"],
                event["path"],
                event["byte_start"],
                event["byte_end"],
            )
            for event in events
        ]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(
            sum(1 for doc in self.corpus.documents),
            len(self.reference["documents"]),
        )

    def test_byte_char_mapping_is_independently_valid(self):
        check = verify_event_coordinates(self.corpus.data, self.reference["events"])
        self.assertEqual(check["mapping_error_count"], 0, check["mapping_violations"][:3])
        self.assertLessEqual(check["unanchored_ratio"], 0.02)

    def test_coordinates_are_scheme_invariant(self):
        reference_by_seq = {event["seq"]: event for event in self.reference["events"]}
        for scheme in SCHEME_NAMES:
            parser = run_scheme(self.corpus.data, scheme, self.corpus.seed)
            for event in parser.events:
                expected = reference_by_seq[event["seq"]]
                for key in ("byte_start", "byte_end", "char_start", "char_end", "doc_index"):
                    self.assertEqual(event[key], expected[key], (scheme, event["seq"], key))

    def test_rerun_is_deterministic(self):
        first = run_scheme(self.corpus.data, "bursty", self.corpus.seed)
        second = run_scheme(self.corpus.data, "bursty", self.corpus.seed)
        self.assertEqual(first.events, second.events)
        self.assertEqual(first.documents, second.documents)


class MultibyteAndCdataTests(unittest.TestCase):
    def test_multibyte_names_attributes_and_cdata_mapping(self):
        corpus = generate_corpus(docs=8, seed=77, fault_rate=0.0, force_cdata=True)
        reference = reference_corpus(corpus)
        check = verify_event_coordinates(corpus.data, reference["events"])
        self.assertTrue(check["ok"], check["mapping_violations"][:2])
        decoded = corpus.data.decode("utf-8")
        self.assertTrue(any(name in decoded for name in FABRIC_NAMES))
        self.assertTrue(all(any(ord(ch) > 127 for ch in doc["fabric_name"]) for doc in corpus.documents))
        self.assertIn("<![CDATA[", decoded)
        cdata_texts = [
            event["text"]
            for event in reference["events"]
            if event["kind"] == "text" and event["path"].endswith("note")
        ]
        self.assertTrue(any("原始组织记录" in text and "<未转义>" in text for text in cdata_texts))

        for scheme in ("byte", "multibyte", "doc_boundary"):
            parser = run_scheme(corpus.data, scheme, corpus.seed)
            self.assertEqual(compare_events(parser.events, reference["events"]), [])


class ErrorAnchorTests(unittest.TestCase):
    def _fault_stream(self, fault_type):
        rng = random.Random(314159)
        document, metadata = build_document(
            0, rng, fault_type=fault_type, force_cdata=True
        )
        return document + b"\t \n", metadata

    def test_each_error_family_has_matching_anchor_under_byte_cuts(self):
        expected_codes = {
            "invalid_token": 4,
            "mismatched_tag": 7,
            "undefined_entity": 11,
        }
        for fault_type, code in expected_codes.items():
            with self.subTest(fault_type=fault_type):
                data, _ = self._fault_stream(fault_type)
                whole = run_scheme(data, "whole", seed=9, coalesce=1)
                byte_stream = run_scheme(data, "byte", seed=9, coalesce=1)
                self.assertEqual(whole.events, byte_stream.events)
                errors = [event for event in whole.events if event["kind"] == "error"]
                self.assertEqual(len(errors), 1)
                error = errors[0]
                self.assertEqual(error["error_code"], code)
                self.assertGreaterEqual(error["byte_start"], 0)
                self.assertLessEqual(error["byte_end"], len(data))
                self.assertEqual(error["byte_end"] - error["byte_start"], 1)
                check = verify_event_coordinates(data, whole.events)
                self.assertEqual(check["mapping_error_count"], 0)
                self.assertEqual(check["unanchored_errors"], 0)


class BoundaryTests(unittest.TestCase):
    def test_four_boundary_cases_pass_and_are_deterministic(self):
        report = run_boundary_suite(seed=20261209)
        self.assertTrue(report["all_pass"], json.dumps(report["cases"], ensure_ascii=False)[:5000])
        expected_verdicts = {
            "whitespace_only_gap": "closed",
            "truncated_mid_doc": "truncated_doc",
            "single_doc": "single_doc",
            "zero_doc": "empty_stream",
        }
        for name, verdict in expected_verdicts.items():
            case = report["cases"][name]
            self.assertEqual(case["whole_verdict"], verdict)
            self.assertEqual(case["strict_verdict"], verdict)
            self.assertTrue(case["events_identical"])
            self.assertTrue(case["deterministic_rerun"])


class CoalescingEquivalenceTests(unittest.TestCase):
    def test_internal_coalescing_does_not_change_events(self):
        corpus = generate_corpus(docs=10, seed=4242, fault_rate=0.1)
        strict = run_scheme(corpus.data, "byte", corpus.seed, coalesce=1)
        coalesced = StreamParser(coalesce_bytes=4096, collect_events=True)
        for chunk in iter_scheme_chunks(corpus.data, "byte", corpus.seed):
            coalesced.feed(chunk)
        coalesced.close()
        self.assertEqual(coalesced.events, strict.events)


if __name__ == "__main__":
    unittest.main(verbosity=2)
