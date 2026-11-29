from __future__ import annotations

import copy
import unittest

from residency_sim.catalog import CatalogError, build_catalog
from residency_sim.generator import generate_raw_catalog


class CatalogTests(unittest.TestCase):
    def test_normalized_graph_and_initial_refcounts(self) -> None:
        raw = generate_raw_catalog(101)
        catalog = build_catalog(raw)
        graph = catalog.normalized_graph()

        self.assertEqual(len(graph["versions"]), 3)
        self.assertEqual(len(graph["groups"]), 8)
        groups = {group["group_id"]: group for group in graph["groups"]}
        self.assertEqual(groups["shared.embedding"]["versions"], ["v1", "v2", "v3"])
        self.assertEqual(groups["shared.embedding"]["initial_ref_count"], 3)
        self.assertEqual(groups["shared.temporal_encoder"]["versions"], ["v1"])
        self.assertEqual(
            groups["shared.categorical_encoder"]["initial_ref_count"], 2
        )
        self.assertEqual(groups["v1.private.quality_head"]["kind"], "private")
        self.assertEqual(
            groups["v1.private.quality_head"]["parameter_bytes"], 256 * 128 * 2
        )
        self.assertEqual(graph["validation"]["status"], "ok")
        self.assertTrue(graph["edges"])
        self.assertTrue(graph["group_dependencies"])

    def test_shape_conflict_is_rejected(self) -> None:
        raw = generate_raw_catalog(102)
        conflict = copy.deepcopy(raw)
        for version in conflict["versions"]:
            if version["version"] != "v2":
                continue
            for layer in version["layers"]:
                if layer["group"] == "shared.embedding":
                    layer["shape"] = [383, 256]
        with self.assertRaises(CatalogError) as context:
            build_catalog(conflict)
        self.assertEqual(context.exception.code, "E_SHAPE_CONFLICT")
        self.assertEqual(
            context.exception.details["group_id"], "shared.embedding"
        )

    def test_cycle_is_rejected(self) -> None:
        raw = generate_raw_catalog(103)
        cycle = copy.deepcopy(raw)
        for layer in cycle["versions"][0]["layers"]:
            if layer["group"] == "shared.embedding":
                layer["depends_on"] = ["shared.normalizer"]
        with self.assertRaises(CatalogError) as context:
            build_catalog(cycle)
        self.assertEqual(context.exception.code, "E_DEPENDENCY_CYCLE")


if __name__ == "__main__":
    unittest.main()
