"""Requirement 1: mesh/config loading and E_MESH precise positioning."""

import json
import os
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dentalpool.config import PoolConfig, validate_config
from dentalpool.errors import ConfigError, MeshValidationError, WorkbenchError
from dentalpool.meshio import load_dataset, load_mesh

DATA = os.path.join(ROOT, "data")
MANIFEST = os.path.join(DATA, "inputs_manifest.json")


class TestMeshLoading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh, cls.manifest, cls.manifest_dir = load_dataset(MANIFEST)

    def test_manifest_sample_shapes_and_names(self):
        self.assertEqual(self.mesh.n_vertices, 30)
        self.assertEqual(self.mesh.n_faces, 40)
        self.assertEqual(self.mesh.feature_dim, 6)
        self.assertEqual(len(self.mesh.feature_names), 6)
        self.assertTrue(np.isfinite(self.mesh.vertices).all())
        self.assertTrue(np.isfinite(self.mesh.features).all())
        self.assertEqual(self.mesh.faces.shape, (40, 3))
        self.assertTrue((self.mesh.faces >= 0).all())
        self.assertTrue((self.mesh.faces < 30).all())

    def test_obj_csv_and_npz_bundle_agree(self):
        obj_mesh = load_mesh(
            os.path.join(DATA, "mesh", "anonymous_dental_crown.obj"),
            features_path=os.path.join(DATA, "mesh",
                                        "anonymous_dental_crown_features.csv"),
        )
        np.testing.assert_allclose(obj_mesh.vertices, self.mesh.vertices, atol=1e-6)
        np.testing.assert_array_equal(obj_mesh.faces, self.mesh.faces)
        np.testing.assert_allclose(obj_mesh.features, self.mesh.features, atol=1e-5)
        self.assertEqual(obj_mesh.feature_names, self.mesh.feature_names)

    def test_csv_with_leading_vertex_id_column(self):
        csv_text = "vertex_id,a,b\n0,1.0,2.0\n1,3.0,4.0\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f.csv")
            with open(path, "w", encoding="utf-8") as h:
                h.write(csv_text)
            from dentalpool.meshio import _parse_features_csv

            features, names, _lines = _parse_features_csv(path)
        self.assertEqual(names, ["a", "b"])
        np.testing.assert_allclose(features, [[1, 2], [3, 4]])


class TestMeshErrors(unittest.TestCase):
    def test_malformed_catalog_all_return_E_MESH_with_positions(self):
        with open(os.path.join(DATA, "malformed", "cases.json"),
                  encoding="utf-8") as handle:
            catalog = json.load(handle)
        self.assertGreaterEqual(len(catalog["cases"]), 4)
        for case in catalog["cases"]:
            with self.subTest(case=case["id"]):
                mesh_path = os.path.join(DATA, case["mesh_file"])
                features = case.get("features_file")
                features_path = os.path.join(DATA, features) if features else None
                with self.assertRaises(WorkbenchError) as ctx:
                    load_mesh(
                        mesh_path,
                        features_path=features_path,
                        expected_feature_dim=case.get("feature_dim"),
                    )
                self.assertEqual(ctx.exception.code, case.get("expect_code", "E_MESH"))
                haystack = ctx.exception.message + json.dumps(
                    ctx.exception.details, ensure_ascii=False
                )
                for needle in case.get("expect_contains", []):
                    self.assertIn(needle, haystack)

    def test_face_index_error_names_face_slot_and_bad_index(self):
        with self.assertRaises(MeshValidationError) as ctx:
            load_mesh(
                os.path.join(DATA, "malformed", "bad_face_index.obj"),
                features_path=os.path.join(DATA, "malformed",
                                            "bad_face_features.csv"),
            )
        details = ctx.exception.details
        self.assertEqual(details["kind"], "face_index_out_of_range")
        self.assertEqual(details["face_number"], 1)
        self.assertEqual(details["face_slot"], 3)
        self.assertEqual(details["raw_index"], 100)
        self.assertEqual(details["vertex_count"], 30)
        self.assertIn("面 #1", ctx.exception.message)
        self.assertIn("第 3 个顶点槽位", ctx.exception.message)
        self.assertIn("100", ctx.exception.message)

    def test_feature_count_mismatch_details(self):
        with self.assertRaises(MeshValidationError) as ctx:
            load_mesh(
                os.path.join(DATA, "mesh", "anonymous_dental_crown.obj"),
                features_path=os.path.join(DATA, "malformed",
                                          "bad_rows_features.csv"),
            )
        details = ctx.exception.details
        self.assertEqual(details["kind"], "vertex_feature_count_mismatch")
        self.assertEqual(details["vertex_count"], 30)
        self.assertEqual(details["feature_rows"], 29)

    def test_missing_manifest_is_E_INPUT(self):
        from dentalpool.meshio import load_manifest

        with self.assertRaises(WorkbenchError) as ctx:
            load_manifest(os.path.join(ROOT, "data", "does_not_exist.json"))
        self.assertEqual(ctx.exception.code, "E_INPUT")


class TestConfigValidation(unittest.TestCase):
    def test_bad_window_and_stride(self):
        for bad in ({"window_size": 0}, {"window_size": -2}, {"stride": 0},
                     {"window_size": "8"}):
            with self.subTest(bad=bad):
                raw = {"window_size": 8, "stride": 4}
                raw.update(bad)
                with self.assertRaises(ConfigError):
                    validate_config(raw)

    def test_bad_pool_type_and_tolerance(self):
        with self.assertRaises(ConfigError):
            validate_config({"pool_types": ["max", "median"]})
        with self.assertRaises(ConfigError):
            validate_config({"tolerance": -1.0})
        with self.assertRaises(ConfigError):
            validate_config({"coordinate_mode": "cartesian"})

    def test_primary_pool_autofallback(self):
        cfg = validate_config({"pool_types": ["avg"], "primary_pool": "max"})
        self.assertEqual(cfg.primary_pool, "avg")

    def test_default_config_roundtrip(self):
        cfg = PoolConfig()
        self.assertEqual((cfg.window_size, cfg.stride), (8, 4))
        self.assertEqual(cfg.pool_types, ["max", "avg"])
        summary = cfg.summary()
        self.assertEqual(summary["window_size"], 8)
        self.assertEqual(summary["upsample"]["mode"], "bilinear_window_kernel")
        json.dumps(summary, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
