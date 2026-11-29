from studio_render.model import Revision


def test_seed_change_partial_equals_full_render(project, engine):
    baseline = engine.render_frame(project, 0)
    revision = Revision(
        id="seed_change", kind="skin",
        baseline=project.skin.version, frame=0,
        target={"path": "pattern_seed", "value": 424242},
    )
    report = engine.apply_skin_revision(project, revision, baseline)
    assert report["accepted"]
    assert report["scope"] == "pattern_seed"
    assert report["affected_tile_count"] == report["total_tile_count"]
    assert report["inconsistent_pixels"] == 0
    assert report["partial_hash"] == report["full_hash"]
    # The new seed must actually change the picture.
    assert report["full_hash"] != baseline["hash"]


def test_gradient_revision_touches_every_tile(project, engine):
    baseline = engine.render_frame(project, 0)
    revision = Revision(
        id="gradient", kind="skin",
        baseline=project.skin.version, frame=0,
        target={"path": "gradient.angle_deg", "value": 42.0},
    )
    report = engine.apply_skin_revision(project, revision, baseline)
    assert report["scope"] == "gradient"
    assert report["affected_tile_count"] == report["total_tile_count"]
    assert report["inconsistent_pixels"] == 0


def test_octave_field_revision_changes_only_its_region(project, engine):
    baseline = engine.render_frame(project, 0)
    revision = Revision(
        id="freq", kind="skin",
        baseline=project.skin.version, frame=0,
        target={"path": "octaves.3.frequency", "value": 0.4},
    )
    report = engine.apply_skin_revision(project, revision, baseline)
    octave = next(o for o in project.skin.octaves if o.index == 3)
    from studio_render.texture import octave_tiles
    expected = octave_tiles(octave, project)
    actual = {tuple(t) for t in report["affected_tiles"]}
    assert actual == expected
    assert report["inconsistent_pixels"] == 0
