from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from molgen.conditions import ConditionBundle, load_condition, save_condition
from molgen.errors import (
    E_INPUT_DUPLICATE_ATOM_ID,
    E_INPUT_MISSING_FIELD,
    E_PROPERTY_UNPARSABLE,
    MolGenError,
)
from molgen.geometry import validate_geometry
from molgen.pipeline import generate_batch, replay_task
from molgen.properties import parse_property_text
from molgen.structure import load_molecule_file, parse_molecule
from molgen.store import query_task


ROOT = Path(__file__).resolve().parents[1]
MOLECULES = [
    ROOT / "samples/molecules/ethanol.json",
    ROOT / "samples/molecules/acetic_acid.json",
    ROOT / "samples/molecules/benzene.json",
    ROOT / "samples/molecules/phenol.json",
    ROOT / "samples/molecules/paracetamol.json",
    ROOT / "samples/molecules/bad_valence.json",
    ROOT / "samples/molecules/benzene_aromatic_mismatch.json",
    ROOT / "samples/molecules/contradiction_demo.json",
]


class PropertyParserTests(unittest.TestCase):
    def test_directional_conflict_is_zero_weighted_not_averaged(self) -> None:
        constraints, conflict = parse_property_text(
            "水溶性偏高、氢键受体数量接近 1、刚性偏高、极性基团应充分舒展"
        )
        by_kind = {item.kind: item for item in constraints}
        self.assertEqual(by_kind["rigidity"].weight, 1.0)
        self.assertEqual(by_kind["solubility"].weight, 0.0)
        self.assertEqual(by_kind["polar_extension"].weight, 0.0)
        self.assertTrue(by_kind["solubility"].downranked)
        self.assertIn("不做隐式平均", by_kind["solubility"].zero_weight_reason or "")
        self.assertTrue(conflict.has_conflict)
        self.assertTrue(conflict.resolved)
        self.assertEqual(len(conflict.decisions), 2)

    def test_unresolved_same_property_conflict(self) -> None:
        constraints, conflict = parse_property_text(
            "氢键受体数量至少 3、氢键受体数量不超过 1"
        )
        self.assertTrue(conflict.has_conflict)
        self.assertFalse(conflict.resolved)
        self.assertEqual(len(conflict.unresolved), 1)
        self.assertEqual(
            set(conflict.unresolved[0]["constraint_ids"]), {"hba#1", "hba#2"}
        )
        self.assertTrue(all(not item.enabled for item in constraints))

    def test_numeric_ranges_are_parsed_with_direction(self) -> None:
        constraints, _ = parse_property_text(
            "氢键受体数量区间为 2-4、芳香环占比 20%-40%"
        )
        by_kind = {item.kind: item for item in constraints}
        self.assertEqual(by_kind["hba"].direction, "range")
        self.assertEqual((by_kind["hba"].lower, by_kind["hba"].upper), (2.0, 4.0))
        self.assertEqual(
            (
                by_kind["aromatic_ring_fraction"].lower,
                by_kind["aromatic_ring_fraction"].upper,
            ),
            (0.2, 0.4),
        )

    def test_unparsable_property_text_has_business_code(self) -> None:
        with self.assertRaises(MolGenError) as context:
            parse_property_text("让构象看起来更舒服")
        self.assertEqual(context.exception.code, E_PROPERTY_UNPARSABLE)


class ConditionRoundTripTests(unittest.TestCase):
    def test_condition_vector_round_trip_and_identity(self) -> None:
        molecule = load_molecule_file(ROOT / "samples/molecules/phenol.json")[0]
        text = "水溶性偏高、芳香环占比不超过 90%、氢键受体数量接近 1"
        bundle = ConditionBundle.from_inputs(molecule, text)
        self.assertEqual(bundle.vector.shape, (bundle.layout["dimension"],))
        with tempfile.TemporaryDirectory() as tmp:
            paths = save_condition(bundle, tmp)
            loaded = load_condition(paths["npz"])
            self.assertEqual(loaded.candidate_id, "phenol")
            self.assertTrue(np.array_equal(loaded.vector, bundle.vector))
            self.assertEqual(loaded.vector_sha256, bundle.vector_sha256)
            self.assertEqual(loaded.source_hashes, bundle.source_hashes)
            self.assertEqual(
                [item.constraint_id for item in loaded.constraints],
                [item.constraint_id for item in bundle.constraints],
            )


class GeometryTests(unittest.TestCase):
    def test_known_reference_conformers_are_in_chemical_ranges(self) -> None:
        references = json.loads(
            (ROOT / "samples/reference_geometries.json").read_text(encoding="utf-8")
        )
        for candidate_id in ("ethanol", "acetic_acid", "benzene"):
            molecule = load_molecule_file(
                ROOT / f"samples/molecules/{candidate_id}.json"
            )[0]
            coords = np.asarray(references[candidate_id]["coordinates"], dtype=float)
            report = validate_geometry(coords, molecule)
            self.assertTrue(report["summary"]["passed"], candidate_id)
            self.assertEqual(report["summary"]["bond_violations"], 0)
            self.assertEqual(report["summary"]["angle_violations"], 0)

    def test_bond_violation_names_atoms_and_excess(self) -> None:
        molecule = load_molecule_file(ROOT / "samples/molecules/ethanol.json")[0]
        coords = np.asarray([[-1.9, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 1.43, 0.0]])
        report = validate_geometry(coords, molecule)
        self.assertFalse(report["summary"]["passed"])
        violation = report["bond_violations"][0]
        self.assertEqual(violation["atom_ids"], [1, 2])
        self.assertGreater(violation["excess_angstrom"], 0.0)


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.output = Path(cls.temp.name) / "run"
        cls.summary = generate_batch(
            MOLECULES,
            ROOT / "samples/properties.json",
            cls.output,
            seed=42,
            steps=8,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_ranking_contains_only_accepted_candidates(self) -> None:
        ranking = json.loads((self.output / "ranking.json").read_text(encoding="utf-8"))
        accepted = {item["candidate_id"] for item in ranking["ranking"]}
        self.assertEqual(
            accepted, {"ethanol", "acetic_acid", "benzene", "phenol", "paracetamol"}
        )
        excluded = {item["candidate_id"]: item for item in ranking["excluded"]}
        self.assertEqual(excluded["bad_valence"]["failure_categories"], ["valence_invalid"])
        self.assertEqual(
            excluded["benzene_aromatic_mismatch"]["failure_categories"],
            ["property_deviation_exceeded"],
        )
        self.assertEqual(
            excluded["contradiction_demo"]["failure_categories"],
            ["constraint_conflict"],
        )

    def test_scores_are_four_decimals_and_detail_sums_match(self) -> None:
        ranking = json.loads((self.output / "ranking.json").read_text(encoding="utf-8"))
        for item in ranking["ranking"]:
            self.assertRegex(item["score"], r"^\d+\.\d{4}$")
            total = sum(
                float(detail["weighted_contribution_text"])
                for detail in item["score_breakdown"]
            )
            self.assertEqual(f"{total:.4f}", item["score"])
            self.assertTrue(item["score_check"]["matches_score"])

    def test_conflict_decision_is_present_in_generation_log(self) -> None:
        log = json.loads((self.output / "generation_log.json").read_text(encoding="utf-8"))
        candidates = {item["candidate_id"]: item for item in log["candidates"]}
        decisions = candidates["phenol"]["conflict_arbitration"]["decisions"]
        self.assertEqual(len(decisions), 2)
        self.assertTrue(all(item["new_weight"] == 0.0 for item in decisions))

    def test_geometry_report_has_buckets_for_generated_candidates(self) -> None:
        report = json.loads(
            (self.output / "geometry_report.json").read_text(encoding="utf-8")
        )
        benzene = report["candidates"]["benzene"]
        self.assertTrue(benzene["summary"]["passed"])
        self.assertIn("C-C:aromatic", benzene["bond_type_buckets"])
        self.assertIn("C-C-C:sp2", benzene["angle_type_buckets"])

    def test_snapshot_query_and_exact_replay(self) -> None:
        task_id = self.summary["task_id"]
        db_path = self.output / "snapshots.sqlite3"
        snapshot = query_task(db_path, task_id, "snapshot")["snapshot"]
        self.assertEqual(snapshot["parameters"]["seed"], 42)
        self.assertEqual(snapshot["parameters"]["steps"], 8)
        self.assertIn("condition_summary", snapshot)
        self.assertIn("priority_decisions", snapshot)
        replay_dir = Path(self.temp.name) / "replay"
        replay = replay_task(db_path, task_id, replay_dir)
        self.assertTrue(replay["ok"])
        self.assertTrue(replay["any_conformer_compared"])
        self.assertTrue(replay["all_compared_coordinates_exact"])
        compared = [item for item in replay["candidates"] if item["compared"]]
        self.assertTrue(compared)
        for item in compared:
            self.assertEqual(item["previous_coordinate_sha256"], item["replayed_coordinate_sha256"])
            self.assertEqual(item["max_abs_coordinate_difference"], 0.0)

    def test_same_seed_and_steps_are_byte_exact(self) -> None:
        second = generate_batch(
            MOLECULES,
            ROOT / "samples/properties.json",
            Path(self.temp.name) / "run2",
            seed=42,
            steps=8,
        )
        self.assertEqual(second["task_id"], self.summary["task_id"])
        first_conf = json.loads(
            (self.output / "conformers.json").read_text(encoding="utf-8")
        )
        second_conf = json.loads(
            (Path(self.temp.name) / "run2/conformers.json").read_text(encoding="utf-8")
        )
        for candidate_id in first_conf["conformers"]:
            self.assertEqual(
                first_conf["conformers"][candidate_id]["coordinate_sha256"],
                second_conf["conformers"][candidate_id]["coordinate_sha256"],
            )


class CliErrorTests(unittest.TestCase):
    def _run(self, args: list[str]) -> tuple[int, dict]:
        completed = subprocess.run(
            [sys.executable, "-m", "molgen", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        return completed.returncode, json.loads(completed.stdout)

    def test_missing_atom_field_is_business_error_not_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bad = tmp_path / "bad.json"
            bad.write_text(
                json.dumps({"id": "bad", "atoms": [{"id": 1}], "bonds": []}),
                encoding="utf-8",
            )
            props = tmp_path / "props.json"
            props.write_text(json.dumps({"bad": "氢键受体数量接近 1"}), encoding="utf-8")
            code, payload = self._run(
                [
                    "generate",
                    "--molecules",
                    str(bad),
                    "--properties",
                    str(props),
                    "--out",
                    str(tmp_path / "out"),
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"]["code"], E_INPUT_MISSING_FIELD)
            self.assertEqual(payload["error"]["details"]["field"], "element")

    def test_duplicate_atom_id_is_business_error(self) -> None:
        with self.assertRaises(MolGenError) as context:
            parse_molecule(
                {
                    "id": "dup",
                    "atoms": [
                        {"id": 1, "element": "C"},
                        {"id": 1, "element": "O"},
                    ],
                    "bonds": [],
                }
            )
        self.assertEqual(context.exception.code, E_INPUT_DUPLICATE_ATOM_ID)

    def test_unparsable_properties_are_business_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mol = tmp_path / "mol.json"
            mol.write_text(
                json.dumps(
                    {
                        "id": "mol",
                        "atoms": [{"id": 1, "element": "C"}],
                        "bonds": [],
                    }
                ),
                encoding="utf-8",
            )
            props = tmp_path / "props.json"
            props.write_text(json.dumps({"mol": "让它更好"}), encoding="utf-8")
            code, payload = self._run(
                [
                    "generate",
                    "--molecules",
                    str(mol),
                    "--properties",
                    str(props),
                    "--out",
                    str(tmp_path / "out"),
                ]
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(payload["error"]["code"], E_PROPERTY_UNPARSABLE)


if __name__ == "__main__":
    unittest.main()
