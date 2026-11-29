from studio_render import errors
from studio_render.model import Revision
from studio_render import revisions as rev_mod


def _find(project, revision_id: str) -> Revision:
    return next(r for r in project.revisions if r.id == revision_id)


def test_skin_revision_local_recompute_matches_full(project, engine):
    baseline = engine.render_frame(project, 0)
    report = engine.apply_skin_revision(
        project, _find(project, "R1_skin_octave_weight"), baseline
    )
    assert report["accepted"]
    assert report["inconsistent_pixels"] == 0
    assert report["background_inconsistent_pixels"] == 0
    assert report["partial_hash"] == report["full_hash"]
    # A regional octave edit must touch a strict subset of tiles.
    assert 0 < report["affected_tile_count"] < report["total_tile_count"]


def test_pattern_seed_revision_marks_all_tiles(project, engine):
    revision = Revision(
        id="seed", kind="skin", baseline=project.skin.version, frame=0,
        target={"path": "pattern_seed", "value": 777},
    )
    tiles, octaves, scope = rev_mod.skin_dependencies(project, revision)
    assert scope == "pattern_seed"
    assert len(tiles) == project.tile_grid()[0] * project.tile_grid()[1]
    assert set(octaves) == {o.index for o in project.skin.octaves}


def test_path_revision_reports_grade_transition_and_flip(project, engine):
    baseline = engine.render_frame(project, 0)
    raw = _find(project, "R2_path_bar_shift")
    revision = Revision(
        id=raw.id, kind=raw.kind, baseline=project.skin.version, frame=0,
        element_id=raw.element_id, target=raw.target,
    )
    report = engine.apply_path_revision(project, revision, baseline)
    assert report["accepted"]
    assert report["affected_langs"] == ["en"]
    transition = report["transitions"][0]
    assert transition["grade_before"] != transition["grade_after"]
    assert transition["readability_flipped"] is True
    assert report["flips"] and report["flips"][0]["lang"] == "en"


def test_all_invalid_revisions_rejected_with_integer_codes(project, engine):
    baseline = engine.render_frame(project, 0)
    expected = {
        "R3_bad_field": errors.ERR_SKIN_FIELD_UNKNOWN,
        "R4_bad_layer": errors.ERR_LAYER_OUT_OF_RANGE,
        "R5_bad_element": errors.ERR_ELEMENT_NOT_FOUND,
        "R6_bad_frame": errors.ERR_FRAME_OUT_OF_RANGE,
        "R7_bad_baseline": errors.ERR_BASELINE_STALE,
    }
    for revision_id, code in expected.items():
        revision = _find(project, revision_id)
        if revision.kind == "skin":
            report = engine.apply_skin_revision(project, revision, baseline)
        else:
            report = engine.apply_path_revision(project, revision, baseline)
        assert report["accepted"] is False
        assert report["code"] == code
        assert isinstance(report["code"], int)


def test_rejected_revision_does_not_mutate_project(project, engine):
    baseline = engine.render_frame(project, 0)
    before = project.to_dict()
    engine.apply_path_revision(
        project, _find(project, "R5_bad_element"), baseline
    )
    assert project.to_dict() == before


def test_stale_baseline_rejected_after_commit(project, engine):
    baseline = engine.render_frame(project, 0)
    skin_report = engine.apply_skin_revision(
        project, _find(project, "R1_skin_octave_weight"), baseline
    )
    revised = skin_report["revised_project"]
    raw = _find(project, "R2_path_bar_shift")
    stale = Revision(
        id=raw.id, kind=raw.kind, baseline=1, frame=0,
        element_id=raw.element_id, target=raw.target,
    )
    report = engine.apply_path_revision(revised, stale, baseline)
    assert report["code"] == errors.ERR_BASELINE_STALE
