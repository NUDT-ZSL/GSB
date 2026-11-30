from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from paper_extract.config import Config
from paper_extract.io_utils import discover_documents
from paper_extract.pipeline import run_batch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = PROJECT_ROOT / "samples" / "demo_paper"


class ErrorResilienceTest(unittest.TestCase):
    def test_bad_samples_are_recorded_without_stopping_batch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bad_ocr = root / "bad_ocr.json"
            bad_ocr.write_text("{not valid json", encoding="utf-8")
            manifest = {
                "paper_id": "error_demo",
                "pages": [
                    {
                        "sample_id": "good",
                        "logical_page_id": "good",
                        "sequence": 1,
                        "quality": "original",
                        "image": str(SAMPLE_ROOT / "pages" / "page_001.png"),
                        "ocr": str(SAMPLE_ROOT / "ocr" / "page_001.json"),
                    },
                    {
                        "sample_id": "missing_image",
                        "logical_page_id": "missing_image",
                        "sequence": 2,
                        "quality": "original",
                        "image": str(root / "does_not_exist.png"),
                        "ocr": str(SAMPLE_ROOT / "ocr" / "page_001.json"),
                    },
                    {
                        "sample_id": "bad_ocr",
                        "logical_page_id": "bad_ocr",
                        "sequence": 3,
                        "quality": "original",
                        "image": str(SAMPLE_ROOT / "pages" / "page_001.png"),
                        "ocr": str(bad_ocr),
                    },
                ],
            }
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            documents = discover_documents(manifest_path)
            outputs = run_batch(documents, Config(), output_dir=root / "output")

            self.assertEqual(outputs.summary["pages_processed"], 1)
            self.assertEqual(outputs.summary["pages_failed"], 2)
            codes = {error["error_code"] for error in outputs.errors}
            self.assertEqual(codes, {"E_MISSING_IMAGE", "E_INVALID_OCR"})
            self.assertTrue((root / "output" / "regions.json").is_file())
            written_errors = json.loads(
                (root / "output" / "errors.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(written_errors), 2)


if __name__ == "__main__":
    unittest.main()

