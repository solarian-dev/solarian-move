"""Named poses come from the project's conf/move.yaml."""

import pytest


def _pose_file(tmp_path, monkeypatch):
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "move.yaml").write_text(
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
