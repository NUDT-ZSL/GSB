"""End-to-end regression tests for the offline morphology pipeline."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from leafmorph.config import load_config
from leafmorph.extractor import extract_venation
from leafmorph.morphology import align_description, load_glossary
from leafmorph.pipeline import get_history, run_pipeline, verify_pipeline
from leafmorph.sample_generator import generate_all_samples
from leafmorph.verification import compare_structure_to_truth

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "config" / "default.json"


def _temp_config(directory: Path, *, species_subset: bool = False) -> Path:
    data = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["storage"]["sample_root"] = str(directory / "samples")
    data["storage"]["output_root"] = str(directory / "store")
    if species_subset:
        data["species"] = [data["species"][0]]
        data["sample_count"] = 1
        data["organs_per_species"] = len(data["species"][0]["organs"])
    config_path = directory / "config.json"
    config_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return config_path


class PipelineTests(unittest.TestCase):
    def test_fixed_seed_sample_and_truth_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            config_path = _temp_config(Path(temporary))
            config = load_config(config_path)
            first = generate_all_samples(config, REPO_ROOT)
            second = generate_all_samples(config, REPO_ROOT)
            for first_item, second_item in zip(first, second):
                first_scan = first_item["scan_path"].read_bytes()
                second_scan = second_item["scan_path"].read_bytes()
                self.assertEqual(
                    hashlib.sha256(first_scan).hexdigest(),
                    hashlib.sha256(second_scan).hexdigest(),
                )
                species_id = first_item["manifest"]["species_id"]
                structure = extract_venation(
                    np.asarray(
                        Image.open(first_item["scan_path"]).convert("L"),
                        dtype=np.uint8,
                    ),
                    config["extraction"],
                )
                truth = json.loads(
                    first_item["ground_truth_path"].read_text(encoding="utf-8")
                )
                check = compare_structure_to_truth(
                    structure, truth, config["verification"]
                )
                self.assertTrue(check["passed"], msg=f"{species_id}: {check}")
                self.assertEqual(
                    check["matched_secondaries"],
                    len(truth["secondaries"]),
                )
                self.assertGreaterEqual(
                    len(check["pseudo_branches"]),
                    len(truth["noise_spurs"]),
                )

    def test_description_alignment_reports_missing_and_conflict(self) -> None:
        config = load_config(DEFAULT_CONFIG)
        glossary = load_glossary(config["glossary"])
        species = next(
            item for item in config["species"] if item["species_id"] == "SYN-002"
        )
        text = (REPO_ROOT / species["description"]).read_text(encoding="utf-8")
        alignment = align_description(text, glossary, species["organs"])
        self.assertEqual(
            alignment["missing_terms"],
            [{"organ_id": "sepal", "terms": ["钻形"]}],
        )
        self.assertEqual(len(alignment["conflicts"]), 1)
        self.assertEqual(
            alignment["conflicts"][0]["term_codes"],
            ["LEAF_ELLIPTIC", "LEAF_LANCEOLATE"],
        )
        self.assertTrue(alignment["conflict_flags"]["leaf"])
        self.assertTrue(alignment["missing_term_flags"]["sepal"])
        custom = align_description("叶片：掌状脉，线状。", glossary, ["leaf"])
        self.assertEqual(
            custom["missing_terms"],
            [{"organ_id": "leaf", "terms": ["掌状脉", "线状"]}],
        )

    def test_size_overflow_routes_to_review_and_lowers_score(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config_path = _temp_config(directory)
            run = run_pipeline(
                config_path,
                REPO_ROOT,
                species_ids=["SYN-001"],
            )
            result = run["results"][0]
            report = result["report"]
            self.assertEqual(report["size_reference_version"], "2026.12-a")
            petal = next(
                organ for organ in report["organs"] if organ["organ_id"] == "petal"
            )
            self.assertIn("petal", report["summary"]["review_organ_ids"])
            self.assertEqual(petal["status"], "review")
            self.assertLess(petal["match_score"], 100.0)
            self.assertTrue(petal["size_reference_ok"])
            self.assertIn("size_reference_length_interval_mm", petal)
            self.assertGreater(
                (1.0 - petal["score_components"]["organ_ratio_score"]),
                0.0,
            )
            self.assertTrue(
                any(
                    mismatch["field"] == "length_width_ratio"
                    for mismatch in petal["mismatches"]
                )
            )

    def test_verification_and_exact_reproduction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            config_path = _temp_config(Path(temporary))
            verification = verify_pipeline(config_path, REPO_ROOT)
            self.assertTrue(verification["all_passed"])
            for species in verification["species"]:
                self.assertTrue(species["reproducibility"]["identical"])
                self.assertTrue(species["truth_check"]["passed"])
                self.assertTrue(species["review_check"]["passed"])

    def test_version_preserved_when_glossary_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config_path = _temp_config(directory, species_subset=True)
            first = run_pipeline(
                config_path,
                REPO_ROOT,
                species_ids=["SYN-001"],
            )["results"][0]
            first_version = first["input_version"]
            first_dir = first["output_dir"]

            glossary_data = json.loads(
                (REPO_ROOT / "data" / "glossary" / "morphology_terms.json").read_text(
                    encoding="utf-8"
                )
            )
            glossary_data["glossary_version"] = "2026.12-b"
            glossary_path = directory / "glossary_v2.json"
            glossary_path.write_text(
                json.dumps(glossary_data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            config_data = json.loads(config_path.read_text(encoding="utf-8"))
            config_data["glossary"] = str(glossary_path)
            config_path.write_text(
                json.dumps(config_data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            second = run_pipeline(
                config_path,
                REPO_ROOT,
                species_ids=["SYN-001"],
            )["results"][0]
            self.assertNotEqual(first_version, second["input_version"])
            self.assertTrue(first_dir.exists())
            self.assertTrue(second["output_dir"].exists())
            history = get_history(
                config_path,
                REPO_ROOT,
                species_id="SYN-001",
            )
            self.assertEqual(history["version_count"], 2)


if __name__ == "__main__":
    unittest.main()
