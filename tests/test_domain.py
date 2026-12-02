import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from skill_rank.domain import load_vocabulary, parse_batch_file
from skill_rank.generator import generate_batches


ROOT = Path(__file__).resolve().parent.parent


class DomainAndGeneratorTests(unittest.TestCase):
    def test_parser_supports_parallel_and_mapping_skills(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = directory / "batch_001.jsonl"
            records = [
                {
                    "job_id": "J1",
                    "category": "backend",
                    "skill_names": ["Python", "SQL"],
                    "heat_counts": [4, 2],
                    "updated_at": "2026-01-01T00:00:00Z",
                },
                {
                    "job_id": "J2",
                    "category": "backend",
                    "skills": {"Python": 3, "Docker": 1},
                    "updated_at": "2026-01-01T00:00:00Z",
                },
            ]
            path.write_text(
                "\n".join(json.dumps(item) for item in records) + "\n",
                encoding="utf-8",
            )
            payload = parse_batch_file(
                path,
                vocabulary={"Python", "SQL", "Docker"},
            )
            self.assertEqual(payload.batch_seq, 1)
            totals = payload.totals_by_category()["backend"]
            self.assertEqual(totals, {"Python": 7, "SQL": 2, "Docker": 1})

    def test_generator_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = root / "first"
            second = root / "second"
            manifest_a = generate_batches(
                config_path=ROOT / "config" / "default.json",
                vocabulary_path=ROOT / "config" / "skill_vocabulary.json",
                out_dir=first,
                overwrite=True,
            )
            manifest_b = generate_batches(
                config_path=ROOT / "config" / "default.json",
                vocabulary_path=ROOT / "config" / "skill_vocabulary.json",
                out_dir=second,
                overwrite=True,
            )
            self.assertEqual(manifest_a, manifest_b)
            for record in manifest_a["batches"]:
                first_bytes = (first / record["file"]).read_bytes()
                second_bytes = (second / record["file"]).read_bytes()
                self.assertEqual(hashlib.sha256(first_bytes).hexdigest(), hashlib.sha256(second_bytes).hexdigest())

    def test_vocabulary_rejects_unknown_skill(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "batch_001.jsonl"
            path.write_text(
                json.dumps(
                    {
                        "job_id": "J1",
                        "category": "backend",
                        "skill_names": ["Unknown"],
                        "heat_counts": [1],
                        "updated_at": "2026-01-01T00:00:00Z",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            vocabulary = load_vocabulary(ROOT / "config" / "skill_vocabulary.json")
            with self.assertRaises(ValueError):
                parse_batch_file(path, vocabulary=vocabulary)


if __name__ == "__main__":
    unittest.main()
