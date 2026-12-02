import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from canopy_kernel.generator import DEFAULT_SEED, build_dataset, generate_samples


class GeneratorTests(unittest.TestCase):
    def test_dataset_contains_required_scenarios_and_valid_partial_order(self):
        dataset = build_dataset(DEFAULT_SEED)
        expected = dataset["expected"]
        self.assertIn("causal_chain", expected["coverage"])
        self.assertIn("different_field_concurrency", expected["coverage"])
        self.assertIn("same_field_conflict", expected["coverage"])
        self.assertIn("duplicate_delivery", expected["coverage"])
        self.assertEqual(len(dataset["entries"]), 14)
        self.assertEqual(len({entry["entry_id"] for entry in dataset["entries"]}), 12)
        self.assertTrue(all(item["computed_relation"] == item["expected_relation"] for item in expected["version_vector_partial_order"]))
        self.assertEqual(len(expected["expected_merged_records"]), 5)
        self.assertEqual(len(expected["expected_field_conflicts"]), 2)

    def test_repeated_generation_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_paths = generate_samples(Path(first) / "samples", seed=DEFAULT_SEED)
            second_paths = generate_samples(Path(second) / "samples", seed=DEFAULT_SEED)
            self.assertEqual(set(first_paths), set(second_paths))
            for name in ("baseline", "log", "expected", "manifest"):
                first_bytes = first_paths[name].read_bytes()
                second_bytes = second_paths[name].read_bytes()
                self.assertEqual(first_bytes, second_bytes, msg=f"{name} 重复生成不一致")

    def test_generated_json_files_are_parseable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = generate_samples(Path(temp_dir), seed=DEFAULT_SEED)
            for path in paths.values():
                with self.subTest(path=path.name):
                    json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
