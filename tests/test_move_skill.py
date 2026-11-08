"""Named poses come from the project's conf/skills/move.yaml."""

from types import SimpleNamespace

import pytest

from solarian.core.action import ActionType
from solarian.core.skill import SkillFailed


def _pose_file(tmp_path, monkeypatch):
    conf = tmp_path / "conf"
    (conf / "skills").mkdir(parents=True)
    (conf / "skills" / "move.yaml").write_text(
        """
poses:
  home:
    right_arm:
      shoulder_pan: 1.5
    right_gripper:
      gripper: 10.0
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("SOLARIAN_CONF_PATH", str(conf))


def test_a_named_pose_is_read_from_the_project_file(tmp_path, monkeypatch):
    _pose_file(tmp_path, monkeypatch)
    from solarian_move_skill import MoveSkill

    skill = MoveSkill(
        params={"pose": "home", "arm": "right_arm", "gripper": "right_gripper"}
    )

    assert skill._targets() == {
        "right_arm": {"shoulder_pan": 1.5},
        "right_gripper": {"gripper": 10.0},
    }


def test_a_pose_name_the_config_does_not_have_is_refused(tmp_path, monkeypatch):
    _pose_file(tmp_path, monkeypatch)
    from solarian_move_skill import MoveSkill

    skill = MoveSkill(params={"pose": "nowhere", "arm": "right_arm"})
    with pytest.raises(KeyError, match="nowhere"):
        skill._targets()


def _arm_at(pose):
    sample = {axis: SimpleNamespace(value=v) for axis, v in zip(("x", "y", "z", "rx", "ry", "rz"), pose)}
    return {"right_arm": SimpleNamespace(latest=lambda: sample)}


def test_a_delta_moves_from_the_measured_pose_clipped_per_axis(tmp_path, monkeypatch):
    _pose_file(tmp_path, monkeypatch)
    from solarian_move_skill import MoveSkill

    skill = MoveSkill(
        observations=_arm_at([0.2, 0.0, 0.1, 0.0, 0.0, 0.0]),
        params={"delta": {"z": 0.05, "x": -0.5}, "arm": "right_arm", "gripper": "right_gripper"},
    )
    skill.setup()
    (action,) = skill.control_step(0.1).data.values()

    assert action["action_type"] == ActionType.MOVE_L
    assert action["params"]["frame"] == "world"
    moved = {k: v["value"] for k, v in action["data"].items()}
    assert moved["x"] == pytest.approx(0.1) and moved["z"] == pytest.approx(0.15)


def test_a_delta_with_no_arm_pose_fails_after_the_timeout(tmp_path, monkeypatch):
    _pose_file(tmp_path, monkeypatch)
    from solarian_move_skill import MoveSkill

    skill = MoveSkill(params={"delta": {"z": 0.05}, "arm": "right_arm", "timeout_s": 0.0})
    skill.setup()
    with pytest.raises(SkillFailed, match="no pose"):
        skill.control_step(0.1)


def test_gripper_mm_sets_the_aperture_alone(tmp_path, monkeypatch):
    _pose_file(tmp_path, monkeypatch)
    from solarian_move_skill import MoveSkill

    skill = MoveSkill(params={"gripper_mm": 30, "arm": "right_arm", "gripper": "right_gripper"})
    assert skill._targets() == {"right_gripper": {"gripper": 30.0}}


def test_the_tool_spec_offers_what_the_binding_names(tmp_path, monkeypatch):
    _pose_file(tmp_path, monkeypatch)
    from solarian_move_skill import MoveSkill

    bound = {"arm": "right_arm", "gripper": "right_gripper"}
    poses = MoveSkill.tool_spec(bound)
    assert poses["parameters"]["properties"]["pose"]["enum"] == ["home"]
    assert MoveSkill.tool_spec({**bound, "offer": "delta"})["parameters"]["required"] == ["delta"]
    assert MoveSkill.tool_spec({**bound, "offer": "gripper"})["parameters"]["required"] == ["gripper_mm"]
    with pytest.raises(ValueError):
        MoveSkill.tool_spec({**bound, "offer": "dance"})
