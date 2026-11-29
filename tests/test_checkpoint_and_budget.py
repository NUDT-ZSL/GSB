from studio_render import Checkpoint, RenderEngine, errors
from studio_render.model import Project
from studio_render import generate_project
from studio_render import texture


def test_tile_budget_rejection_is_recorded(project):
    engine = RenderEngine(workers=2, tile_byte_budget=1)
    result = engine.render_frame(project, 0)
    assert result["ok"] is False
    assert result["code"] == errors.ERR_BLOCK_BUDGET_EXCEEDED
    assert len(result["rejected_tiles"]) == (
        project.tile_grid()[0] * project.tile_grid()[1]
    )


def test_budget_estimate_matches_real_allocation(project):
    spec = project.frame
    estimated = texture.estimate_tile_bytes(spec.tile_w, spec.tile_h)
    tile = texture.render_tile(project.skin, spec, 0, 0, 0)
    actual = tile.nbytes
    assert estimated >= actual


def test_checkpoint_commit_and_recovery_pixel_identical(project, tmp_path):
    engine = RenderEngine(workers=3)
    result = engine.render_frame(project, 0)
    db = tmp_path / "cp.sqlite"
    checkpoint = Checkpoint(str(db))
    checkpoint.commit(
        revision_id="BASELINE",
        baseline=project.skin.version,
        project_dict=project.to_dict(),
        geometry_version=project.skin.version,
        affected_tiles=[],
        frame_hashes={"0": result["hash"]},
    )
    checkpoint.close()

    restart = Checkpoint(str(db))
    committed = restart.latest()
    restart.close()
    recovered = Project.from_dict(committed["project"])
    recovery = engine.verify_recovery(recovered, committed["frame_hashes"])
    assert recovery["all_identical"]


def test_uncommitted_revision_never_persists(project, tmp_path):
    engine = RenderEngine(workers=2)
    result = engine.render_frame(project, 0)
    db = tmp_path / "cp.sqlite"
    checkpoint = Checkpoint(str(db))
    checkpoint.commit(
        revision_id="BASELINE",
        baseline=project.skin.version,
        project_dict=project.to_dict(),
        geometry_version=project.skin.version,
        affected_tiles=[],
        frame_hashes={"0": result["hash"]},
    )
    checkpoint.close()

    # Reopen, mutate only in memory, then "crash" without commit.
    reopen = Checkpoint(str(db))
    in_memory = Project.from_dict(generate_project())
    _ = in_memory  # deliberately not committed
    reopen.close()

    after = Checkpoint(str(db)).latest()
    assert after["revision_id"] == "BASELINE"
    assert Project.from_dict(after["project"]) == project


def test_checkpoint_latest_returns_none_when_empty(tmp_path):
    checkpoint = Checkpoint(str(tmp_path / "fresh.sqlite"))
    assert checkpoint.latest() is None
    checkpoint.close()
