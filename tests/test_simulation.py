"""群体推演内核的单元测试：确定性、非法输入、力学、事件、持久化与重放。"""

from __future__ import annotations

import numpy as np
import pytest

from crowd_sim.database import SimulationDatabase
from crowd_sim.events import EventDetector
from crowd_sim.forces import ForceConfig, repulsion_forces
from crowd_sim.geometry import point_circle_clearance, point_polygon_clearance
from crowd_sim.replay import adjust_scene, replay_check
from crowd_sim.scene import (
    SceneValidationError,
    generate_scene,
    load_scene,
)
from crowd_sim.simulator import CrowdSimulator, state_hash
from crowd_sim.verification import verify_frames


def test_generation_is_deterministic():
    first = generate_scene(seed=20261203).to_dict()
    second = generate_scene(seed=20261203).to_dict()
    assert first == second
    other = generate_scene(seed=7).to_dict()
    assert other != first


def test_validation_rejects_negative_radius_and_out_of_bounds():
    scene = generate_scene(seed=20261203)
    data = scene.to_dict()
    data["recorders"][0]["avoid_radius"] = -1.0
    with pytest.raises(SceneValidationError) as exc:
        load_scene(data)
    assert any("避让半径" in e["reason"] for e in exc.value.errors)
    located = [e for e in exc.value.errors if data["recorders"][0]["id"] in e["entity"]]
    assert located

    scene_b = generate_scene(seed=20261203)
    data_b = scene_b.to_dict()
    data_b["recorders"][1]["position"] = [200.0, 200.0]
    with pytest.raises(SceneValidationError):
        load_scene(data_b)


def test_validation_rejects_target_inside_obstacle():
    scene = generate_scene(seed=20261203)
    data = scene.to_dict()
    obstacle = data["obstacles"][0]
    data["recorders"][0]["target"] = list(obstacle["center"])
    with pytest.raises(SceneValidationError) as exc:
        load_scene(data)
    assert any("障碍内部" in e["reason"] for e in exc.value.errors)


def test_repulsion_sums_and_caps():
    positions = {
        "A": np.array([0.0, 0.0]),
        "B": np.array([1.0, 0.0]),
        "C": np.array([0.0, 1.0]),
    }
    radii = {"A": 1.0, "B": 1.0, "C": 1.0}
    forces = repulsion_forces(positions, radii, ForceConfig())
    assert np.linalg.norm(forces["A"]) > 0
    assert np.linalg.norm(forces["A"]) <= ForceConfig().max_repulsion + 1e-9
    # 远离时不产生排斥。
    far = {"A": np.array([0.0, 0.0]), "B": np.array([10.0, 0.0])}
    far_radii = {"A": 1.0, "B": 1.0}
    far_forces = repulsion_forces(far, far_radii, ForceConfig())
    assert np.allclose(far_forces["A"], 0.0)


def test_simulation_satisfies_safety_and_converges():
    scene = generate_scene(seed=20261203)
    simulator = CrowdSimulator(scene)
    frames = simulator.run()
    report = verify_frames(scene, frames)
    assert report["passed"] is True
    assert report["spatial_violations"] == []
    assert report["event_consistency_errors"] == []

    radii = {r.rid: r.avoid_radius for r in scene.recorders}
    ids = sorted(radii)
    for output in frames:
        for index, left in enumerate(ids):
            for right in ids[index + 1 :]:
                distance = float(
                    np.linalg.norm(output.positions[left] - output.positions[right])
                )
                assert distance >= radii[left] + radii[right] - 1e-7
        for rid in ids:
            for _, polygon in scene.polygons:
                clearance, _, _ = point_polygon_clearance(output.positions[rid], polygon)
                assert clearance >= radii[rid] - 1e-7
            for obstacle in scene.obstacles:
                clearance, _, _ = point_circle_clearance(
                    output.positions[rid], obstacle.center, obstacle.radius
                )
                assert clearance >= radii[rid] - 1e-7

    for recorder in scene.recorders:
        final_distance = float(
            np.linalg.norm(frames[-1].positions[recorder.rid] - recorder.target)
        )
        assert final_distance <= simulator.sim_config.arrival_radius + 1e-9


def test_velocity_and_acceleration_constraints():
    scene = generate_scene(seed=20261203)
    simulator = CrowdSimulator(scene)
    frames = simulator.run()
    for recorder in scene.recorders:
        max_speed = recorder.max_speed
        max_delta = recorder.accel_limit * scene.dt
        for index in range(1, len(frames)):
            velocity = frames[index].velocities[recorder.rid]
            previous = frames[index - 1].velocities[recorder.rid]
            assert float(np.linalg.norm(velocity)) <= max_speed + 1e-7
            assert float(np.linalg.norm(velocity - previous)) <= max_delta + 1e-7


def test_event_detection_consistency_and_ordering():
    scene = generate_scene(seed=20261203)
    simulator = CrowdSimulator(scene)
    frames = simulator.run()
    for output in frames:
        ids = [event.agent_ids[0] for event in output.events]
        assert ids == sorted(ids)
        event_ids = [event.event_id for event in output.events]
        assert event_ids == sorted(event_ids)
    # 事件编号全局唯一且递增。
    all_ids = [event.event_id for frame in frames for event in frame.events]
    assert all_ids == list(range(1, len(all_ids) + 1))


def test_database_persistence_and_queries(tmp_path):
    scene = generate_scene(seed=20261203)
    simulator = CrowdSimulator(scene)
    frames = simulator.run()
    digest = state_hash(frames)
    db_path = tmp_path / "sim.db"
    with SimulationDatabase(str(db_path)) as database:
        run_id = database.save_run(scene, frames, digest, label="unit")
        assert database.get_run(run_id)["state_hash"] == digest
        frame_payload = database.get_frame(run_id, 10)
        assert frame_payload is not None
        assert len(frame_payload["agents"]) == len(scene.recorders)
        agent_payload = database.get_agent_frame(run_id, "R1", 10)
        assert "forces" in agent_payload
        assert "target" in agent_payload["forces"]
        all_events = database.list_events(run_id)
        if all_events:
            event = database.get_event(run_id, all_events[0]["event_id"])
            assert event["metric"] == all_events[0]["metric"]
        agent_series = database.get_agent_frames(run_id, "R1")
        assert len(agent_series) == len(frames)


def test_replay_identical_and_local_recompute():
    scene = generate_scene(seed=20261203)
    report = replay_check(scene)
    assert report["identical"] is True
    assert report["hash_a"] == report["hash_b"]

    adjusted = adjust_scene(scene, {"recorder.R1.avoid_radius": 2.4})
    assert adjusted.recorders[0].avoid_radius == 2.4
    adjusted_frames = CrowdSimulator(adjusted).run()
    assert state_hash(adjusted_frames) != state_hash(CrowdSimulator(scene).run())


def test_invalid_adjustment_is_rejected():
    scene = generate_scene(seed=20261203)
    with pytest.raises(SceneValidationError):
        adjust_scene(scene, {"recorder.R1.avoid_radius": -5.0})


def test_event_detector_flags_forced_collision():
    scene = generate_scene(seed=20261203)
    detector = EventDetector(scene)
    positions = {
        recorder.rid: recorder.position.copy() for recorder in scene.recorders
    }
    radii = {recorder.rid: recorder.avoid_radius for recorder in scene.recorders}
    ids = sorted(positions)
    positions[ids[1]] = positions[ids[0]] + np.array([0.5, 0.0])
    center = np.mean(np.vstack(list(positions.values())), axis=0)
    events = detector.detect(1, positions, radii, center)
    assert any(event.kind == "collision" for event in events)
