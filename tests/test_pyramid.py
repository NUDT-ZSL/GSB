import numpy as np

from fusionlab.config import FusionConfig
from fusionlab.generator import generate_scene
from fusionlab.pyramid import (
    build_pyramid,
    exactness_report,
    expected_sizes,
    reconstruct_from_top,
)


def test_expected_sizes_even_pyramid():
    sizes = expected_sizes(256, 4)
    assert sizes == {0: (256, 256), 1: (128, 128), 2: (64, 64), 3: (32, 32), 4: (16, 16)}


def test_random_gray_pyramid_exact_reconstruction():
    rng = np.random.default_rng(0)
    image = rng.random((256, 256))
    approx, details = build_pyramid(image, 4)
    report = exactness_report(approx, details)
    assert report["all_levels_exact"]
    assert report["full_reconstruction_max_abs_error"] < 1e-10
    rebuilt = reconstruct_from_top(approx[-1], details)
    assert np.max(np.abs(rebuilt - image)) < 1e-10


def test_rgb_pyramid_exact_reconstruction():
    rng = np.random.default_rng(1)
    image = rng.integers(0, 255, (128, 128, 3)).astype(np.float64) / 255.0
    approx, details = build_pyramid(image, 3)
    rebuilt = reconstruct_from_top(approx[-1], details)
    assert np.max(np.abs(rebuilt - image)) < 1e-10


def test_scene_pyramid_sizes_match_generator_baseline():
    config = FusionConfig()
    scene = generate_scene(config.seed, config.size, config.pyramid_levels)
    approx, details = build_pyramid(scene.visible, config.pyramid_levels)
    for level in range(config.pyramid_levels + 1):
        assert tuple(approx[level].shape[:2]) == scene.expected_pyramid_sizes[level]
    report = exactness_report(approx, details)
    assert report["all_levels_exact"]
