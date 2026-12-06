from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path

import numpy as np

from transparent_hull.errors import SceneValidationError
from transparent_hull.io import load_scene
from transparent_hull.models import ThicknessPoint
from transparent_hull.validation import validate_scene


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "scene_four_layers"


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = load_scene(DATA)

    def test_opacity_out_of_bounds_is_e_attr_with_layer_and_interface(self):
        layer = dataclasses.replace(self.scene.layers[1], opacity=1.25)
        scene = self.scene.replace_layer(layer)
        with self.assertRaises(SceneValidationError) as ctx:
            validate_scene(scene)
        err = ctx.exception
        self.assertEqual(err.code, "E_ATTR")
        self.assertEqual(err.context["layer_id"], 1)
        self.assertEqual(err.context["interface_id"], "IF-L1")
        self.assertIn("scene.npz", err.context["source"])

    def test_degenerate_triangle_is_e_geom_with_interface_and_triangle(self):
        layer = self.scene.layers[2]
        triangles = layer.mesh.triangles.copy()
        triangles[3] = (0, 1, 1)
        vertices = layer.mesh.vertices.copy()
        mesh = dataclasses.replace(layer.mesh, vertices=vertices, triangles=triangles)
        layer2 = dataclasses.replace(layer, mesh=mesh)
        scene = self.scene.replace_layer(layer2)
        with self.assertRaises(SceneValidationError) as ctx:
            validate_scene(scene)
        err = ctx.exception
        self.assertEqual(err.code, "E_GEOM")
        self.assertEqual(err.context["layer_id"], 2)
        self.assertEqual(err.context["interface_id"], "IF-L2")
        self.assertEqual(err.context["triangle_index"], 3)

    def test_measurement_cabin_conflict_is_e_attr(self):
        p = self.scene.measurements[0]
        conflict = ThicknessPoint(
            point_id=p.point_id,
            cabin_id="CAB-02",
            x=p.x,
            y=p.y,
            thickness_mm=p.thickness_mm,
        )
        scene = dataclasses.replace(
            self.scene,
            measurements=(self.scene.measurements[0], conflict)
            + self.scene.measurements[1:],
        )
        with self.assertRaises(SceneValidationError) as ctx:
            validate_scene(scene)
        err = ctx.exception
        self.assertEqual(err.code, "E_ATTR")
        self.assertEqual(err.context["point_id"], p.point_id)
        self.assertEqual(err.context["second_cabin_id"], "CAB-02")

    def test_pit_depth_shape_mismatch_is_e_geom(self):
        scene = dataclasses.replace(
            self.scene, pit_depth=np.zeros((3, 4), dtype=np.float64)
        )
        with self.assertRaises(SceneValidationError) as ctx:
            validate_scene(scene)
        self.assertEqual(ctx.exception.code, "E_GEOM")
        self.assertIn("pit depth", ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
