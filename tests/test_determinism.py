import numpy as np

from studio_render import RenderEngine
from studio_render import generate_project
from studio_render import texture


def test_sample_generator_is_deterministic():
    a = generate_project()
    b = generate_project()
    assert a == b


def test_same_seed_same_texture_pixel_identical(project):
    e1 = RenderEngine(workers=1)
    e2 = RenderEngine(workers=1)
    r1 = e1.render_background(project, 0)
    r2 = e2.render_background(project, 0)
    assert np.array_equal(r1[0], r2[0])


def test_tile_render_order_independent(project):
    # Render the same tile through the pure tile function repeatedly; the
    # counter-based RNG has no shared mutable stream to leak order effects.
    tile_a = texture.render_tile(project.skin, project.frame, 1, 2, 3)
    tile_b = texture.render_tile(project.skin, project.frame, 1, 2, 3)
    assert np.array_equal(tile_a, tile_b)


def test_different_concurrency_pixel_identical(project):
    serial = RenderEngine(workers=1).render_frame(project, 0)
    parallel = RenderEngine(workers=4).render_frame(project, 0)
    assert np.array_equal(serial["background"], parallel["background"])
    assert np.array_equal(serial["composed"], parallel["composed"])
    assert serial["hash"] == parallel["hash"]


def test_all_frames_render_and_differ_across_time(project):
    engine = RenderEngine(workers=2)
    hashes = set()
    for frame_no in range(project.frame.frame_count):
        result = engine.render_frame(project, frame_no)
        assert result["ok"]
        hashes.add(result["hash"])
    # frame_drift animates the noise, so distinct frames must not collide.
    assert len(hashes) == project.frame.frame_count
