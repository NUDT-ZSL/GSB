import numpy as np

from fusionlab.config import FusionConfig
from fusionlab.generator import generate_scene


def test_fixed_seed_reproducible_arrays():
    config = FusionConfig()
    first = generate_scene(config.seed, config.size, config.pyramid_levels)
    second = generate_scene(config.seed, config.size, config.pyramid_levels)
    for name in ("visible", "acoustic_rgb", "acoustic_intensity", "edge_mask", "anomaly_mask"):
        assert np.array_equal(getattr(first, name), getattr(second, name)), name


def test_scene_contains_required_baseline():
    scene = generate_scene()
    assert scene.visible.shape == (256, 256)
    assert scene.acoustic_rgb.shape == (256, 256, 3)
    assert scene.acoustic_intensity.shape == (256, 256)
    assert scene.acoustic_rgb_lowres.shape == (64, 64, 3)
    assert scene.edge_mask.sum() > 500
    assert scene.anomaly_mask.sum() > 500
    assert len(scene.edge_segments) >= 30
    assert len(scene.anomaly_regions) == 4
    component_ids = {c["component_id"] for c in scene.components}
    assert {"crossbeam", "main_hub", "pipeline", "dome_tank"} <= component_ids


def test_known_edges_inside_canvas_and_grouped():
    scene = generate_scene()
    for segment in scene.edge_segments:
        points = segment.points
        assert points.shape[1] == 2
        assert np.all(points[:, 0] >= 0) and np.all(points[:, 0] <= 255)
        assert np.all(points[:, 1] >= 0) and np.all(points[:, 1] <= 255)
        assert segment.component_id
    for region in scene.anomaly_regions:
        assert region.mask.shape == (256, 256)
        assert region.mask.sum() > 50


def test_different_seed_changes_scene():
    first = generate_scene(seed=1)
    second = generate_scene(seed=2)
    assert not np.array_equal(first.visible, second.visible)
    assert not np.array_equal(first.acoustic_intensity, second.acoustic_intensity)
