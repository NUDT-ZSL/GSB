import tempfile
import unittest
from pathlib import Path

from stainedglass import persistence
from stainedglass.models import GlassPieceInput, ViewSpec
from stainedglass.parser import parse_pieces
from stainedglass.pipeline import run_round
from stainedglass.render import render_view
from stainedglass.samplegen import generate_sample
from stainedglass.spectral import (
    colorize_piece,
    default_spectral_config,
    fresnel_interface_transmittance,
)
from stainedglass.topology import build_topology
from stainedglass.visibility import evaluate_visibility


def _piece(piece_id, polygon, layer=0, spectrum=((400.0, 0.6), (700.0, 0.6)), thickness=3.0):
    return GlassPieceInput(
        piece_id=piece_id,
        polygon=polygon,
        spectrum=spectrum,
        thickness_mm=thickness,
        refractive_index=1.5,
        install_layer=layer,
    )


class SpectralTests(unittest.TestCase):
    def test_thicker_glass_is_darker(self):
        config = default_spectral_config()
        thin = colorize_piece(_piece("T", ((0, 0), (1, 0), (1, 1), (0, 1)), thickness=2.0), config)
        thick = colorize_piece(_piece("T", ((0, 0), (1, 0), (1, 1), (0, 1)), thickness=6.0), config)
        self.assertLess(thick.luminance0, thin.luminance0)
        self.assertTrue(all(0.0 <= c <= 1.0 for c in thick.rgb_linear))

    def test_fresnel_bounds(self):
        t = fresnel_interface_transmittance(1.5)
        self.assertLess(t, 1.0)
        self.assertGreater(t, 0.8)

    def test_deterministic_color(self):
        config = default_spectral_config()
        piece = _piece("D", ((0, 0), (1, 0), (1, 1), (0, 1)))
        first = colorize_piece(piece, config)
        second = colorize_piece(piece, config)
        self.assertEqual(first.rgb_srgb, second.rgb_srgb)
        self.assertEqual(first.luminance0, second.luminance0)


class RenderVisibilityTests(unittest.TestCase):
    def _scene(self):
        front = _piece("F", ((0, 0), (2, 0), (2, 2), (0, 2)), layer=0)
        back = _piece("K", ((0.5, 0.5), (2.5, 0.5), (2.5, 1.5), (0.5, 1.5)), layer=2)
        valid, errors = parse_pieces([front, back])
        self.assertEqual(errors, [])
        topo = build_topology(valid, lead_width=0.0, cell_size=0.05)
        return valid, topo

    def test_back_piece_partial_visibility_and_chain(self):
        valid, topo = self._scene()
        config = default_spectral_config()
        view = ViewSpec(
            view_id="v",
            eye=(1.0, 1.0, 6.0),
            target=(1.0, 1.0, 0.0),
            up=(0.0, 1.0, 0.0),
            width_px=24,
            height_px=24,
            fov_y_deg=30.0,
            depth_tolerance=0.05,
        )
        rendered = render_view(view, topo, config, layer_spacing=0.02)
        rendered = evaluate_visibility(rendered, valid)
        self.assertEqual(rendered.visibility["F"].state, "visible")
        self.assertEqual(rendered.visibility["K"].state, "partial")
        self.assertEqual(rendered.visibility["K"].front_chain, ("F",))
        self.assertTrue(0.0 < rendered.visibility["K"].visible_ratio < 1.0)

    def test_depth_conflict_uses_layer_priority(self):
        valid, topo = self._scene()
        config = default_spectral_config()
        view = ViewSpec(
            view_id="v",
            eye=(1.0, 1.0, 6.0),
            target=(1.0, 1.0, 0.0),
            up=(0.0, 1.0, 0.0),
            width_px=20,
            height_px=20,
            fov_y_deg=30.0,
            depth_tolerance=10.0,
        )
        rendered = render_view(view, topo, config, layer_spacing=0.02)
        self.assertTrue(rendered.conflicts)
        self.assertTrue(all(conflict.winner_id == "F" for conflict in rendered.conflicts))


class CompensationPersistenceTests(unittest.TestCase):
    def test_lead_compensation_reduces_flux(self):
        sample = generate_sample()
        baseline = run_round(sample, 0.0, "baseline")
        adjusted = run_round(sample, sample["config"].lead_width, "adjusted")
        self.assertLess(adjusted["total_flux_post"], baseline["total_flux_post"])
        for pid in baseline["compensation"].accounts:
            self.assertGreaterEqual(
                baseline["compensation"].accounts[pid].effective_area,
                adjusted["compensation"].accounts[pid].effective_area,
            )

    def test_sample_contains_all_error_classes(self):
        sample = generate_sample()
        bundle = run_round(sample, sample["config"].lead_width, "r")
        codes = {error["code"] for error in bundle["errors"]}
        for expected in (
            "self_intersect",
            "duplicate_id",
            "conflicting_adjacency",
            "missing_neighbor",
        ):
            self.assertIn(expected, codes)

    def test_sqlite_rounds_and_comparison(self):
        sample = generate_sample()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            first = run_round(sample, 0.0, "r0")
            second = run_round(sample, sample["config"].lead_width, "r1")
            from stainedglass.pipeline import persist_round

            persist_round(first, tmp_path, "test.db")
            persist_round(second, tmp_path, "test.db")
            conn = persistence.connect(tmp_path / "test.db")
            rounds = persistence.list_rounds(conn)
            self.assertEqual([row["round_id"] for row in rounds], ["r0", "r1"])
            comparison = persistence.compare_rounds(conn, "r0", "r1")
            self.assertEqual(len(comparison), first["piece_count"])
            conn.close()


if __name__ == "__main__":
    unittest.main()
