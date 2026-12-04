import unittest

from stainedglass.geometry import is_simple_polygon, polygon_area, shared_seams
from stainedglass.models import GlassPieceInput, OWNER_GAP, OWNER_LEAD
from stainedglass.parser import parse_pieces
from stainedglass.topology import build_topology


def _square(piece_id, x0, y0, size=2.0, layer=0, neighbors=frozenset()):
    return GlassPieceInput(
        piece_id=piece_id,
        polygon=(
            (x0, y0),
            (x0 + size, y0),
            (x0 + size, y0 + size),
            (x0, y0 + size),
        ),
        spectrum=((400.0, 0.5), (700.0, 0.5)),
        thickness_mm=3.0,
        refractive_index=1.5,
        install_layer=layer,
        neighbors=neighbors,
    )


class GeometryParserTests(unittest.TestCase):
    def test_area_and_simple_polygon(self):
        square = [(0, 0), (2, 0), (2, 2), (0, 2)]
        self.assertAlmostEqual(polygon_area(square), 4.0)
        self.assertTrue(is_simple_polygon(square))
        bowtie = [(5, 0), (6, 1), (5, 1), (6, 0)]
        self.assertFalse(is_simple_polygon(bowtie))

    def test_duplicate_and_self_intersect_are_skipped(self):
        pieces = [
            _square("A", 0, 0),
            _square("A", 3, 3),
            GlassPieceInput(
                piece_id="B",
                polygon=((5, 0), (6, 1), (5, 1), (6, 0)),
                spectrum=((400.0, 0.5), (700.0, 0.5)),
                thickness_mm=3.0,
                refractive_index=1.5,
                install_layer=0,
            ),
        ]
        valid, errors = parse_pieces(pieces)
        self.assertEqual(set(valid), {"A"})
        codes = {error.code for error in errors}
        self.assertIn("duplicate_id", codes)
        self.assertIn("self_intersect", codes)

    def test_conflicting_adjacency_marks_both_sides(self):
        a = _square("A", 0, 0, neighbors=frozenset({"B"}))
        b = _square("B", 3, 0, neighbors=frozenset())
        valid, errors = parse_pieces([a, b])
        self.assertEqual(valid, {})
        self.assertTrue(all(error.code == "conflicting_adjacency" for error in errors))
        bad_ids = {error.piece_id for error in errors}
        self.assertEqual(bad_ids, {"A", "B"})

    def test_missing_neighbor_is_explicit_error(self):
        a = _square("A", 0, 0, neighbors=frozenset({"GHOST"}))
        valid, errors = parse_pieces([a])
        self.assertEqual(valid, {})
        self.assertEqual(errors[0].code, "missing_neighbor")


class TopologyTests(unittest.TestCase):
    def test_shared_seams_and_adjacency(self):
        a = _square("A", 0, 0, neighbors=frozenset({"B"}))
        b = _square("B", 2, 0, neighbors=frozenset({"A"}))
        valid, _ = parse_pieces([a, b])
        seams = shared_seams({pid: p.polygon for pid, p in valid.items()})
        self.assertEqual(len(seams), 1)
        self.assertAlmostEqual(seams[0].length, 2.0)
        topo = build_topology(valid, lead_width=0.2, cell_size=0.05)
        self.assertEqual(topo.adjacency["A"], {"B"})

    def test_lead_area_reduces_effective_area(self):
        a = _square("A", 0, 0, neighbors=frozenset({"B"}))
        b = _square("B", 2, 0, neighbors=frozenset({"A"}))
        valid, _ = parse_pieces([a, b])
        topo = build_topology(valid, lead_width=0.2, cell_size=0.05)
        for pid in ("A", "B"):
            account = topo.areas[pid]
            self.assertGreater(account.lead_area, 0.0)
            self.assertAlmostEqual(
                account.effective_area + account.lead_area,
                account.raster_area,
                places=4,
            )

    def test_overlap_attributed_to_front_piece(self):
        front = _square("F", 0, 0, layer=0)
        back = _square("K", 0.5, 0.5, size=1.0, layer=2)
        valid, _ = parse_pieces([front, back])
        topo = build_topology(valid, lead_width=0.0, cell_size=0.02)
        self.assertEqual(len(topo.overlaps), 1)
        relation = topo.overlaps[0]
        self.assertEqual(relation.front_id, "F")
        self.assertEqual(relation.back_id, "K")
        self.assertAlmostEqual(relation.overlapped_area, 1.0, places=2)
        self.assertAlmostEqual(topo.areas["K"].effective_area, 0.0, places=3)
        self.assertGreater(topo.areas["F"].effective_area, 0.0)
        owner_values = set(topo.owner.ravel().tolist())
        self.assertIn(OWNER_GAP, owner_values)
        self.assertNotIn(OWNER_LEAD, owner_values)


if __name__ == "__main__":
    unittest.main()
