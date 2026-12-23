from types import SimpleNamespace

import pytest

from solarian.core.action import ActionType
from solarian.core.skill import SkillFailed

import solarian_move.gesture as gesture_module
from solarian_move import GestureSkill


class Buffer:
    def __init__(self, sample=None):
        self.sample = sample

    def latest(self):
        return self.sample


GESTURES = """
speed: 2.0
gestures:
  wave:
    description: Wave hello.
    keyframes:
      - {duration_s: 1.0, right_arm: {elbow: -50.0}, head: {yaw: 10.0}}
      - {duration_s: 0.5, right_arm: {elbow: -20.0}}
  nod:
    keyframes:
      - {duration_s: 0.4, head: {pitch: 30.0}}
"""


class Clock:
    def __init__(self):
        self.t = 100.0

    def monotonic(self):
        return self.t


@pytest.fixture
def skill_config(tmp_path, monkeypatch):
    """Skills read this yaml, not whatever project the shell is in."""
    conf = tmp_path / "conf"
    (conf / "skills").mkdir(parents=True)
    monkeypatch.setenv("SOLARIAN_CONF_PATH", str(conf))
    return conf / "skills"


@pytest.fixture
def gestures(skill_config, monkeypatch):
    (skill_config / "gesture.yaml").write_text(GESTURES, encoding="utf-8")
    clock = Clock()
    monkeypatch.setattr(gesture_module, "time", clock)
    return clock


def test_gesture_plays_its_keyframes_on_time_then_ends(gestures):
    skill = GestureSkill(params={"arm": "right_arm", "gesture": "wave"})
    skill.setup()

    first = skill.control_step(0.05)
    move = first.data["right_arm"]
    assert move["action_type"] == ActionType.MOVE_J
    assert move["data"] == {"elbow": {"value": -50.0}}
    assert move["params"] == {"speed": 2.0}
    # The head is in the keyframe but not bound, so it is left alone.
    assert set(first.data) == {"right_arm"}

    gestures.t += 0.5
    assert skill.control_step(0.05) is None
    gestures.t += 0.5
    assert skill.control_step(0.05).data["right_arm"]["data"] == {"elbow": {"value": -20.0}}
    gestures.t += 0.5
    skill.control_step(0.05)
    assert skill.finished


def test_a_gesture_on_several_modules_moves_and_holds_them_all(gestures):
    skill = GestureSkill(params={"modules": ["right_arm", "head"], "gesture": "wave"})
    skill.setup()

    first = skill.control_step(0.05)
    assert first.data["right_arm"]["data"] == {"elbow": {"value": -50.0}}
    assert first.data["head"]["data"] == {"yaw": {"value": 10.0}}
    assert skill.commanded_module_names() == {"right_arm", "head"}
    assert GestureSkill.tool_spec({"modules": ["head"]})["parameters"]["properties"]["gesture"]["enum"] == ["wave"]


def test_an_unknown_gesture_fails_on_the_first_step(gestures):
    skill = GestureSkill(params={"arm": "right_arm", "gesture": "nod"})
    skill.setup()
    with pytest.raises(SkillFailed, match="no gesture 'nod' for right_arm"):
        skill.control_step(0.05)


def test_gesture_tool_spec_offers_the_described_gestures_for_its_module(gestures):
    assert GestureSkill.tool_spec({"arm": "right_arm"})["parameters"]["properties"]["gesture"]["enum"] == ["wave"]
    assert GestureSkill.tool_spec({"arm": "head"})["parameters"]["properties"]["gesture"]["enum"] == ["wave"]
    assert "Wave hello." in GestureSkill.tool_spec({"arm": "right_arm"})["description"]


def test_an_undescribed_gesture_still_plays_by_name(gestures):
    skill = GestureSkill(params={"arm": "head", "gesture": "nod"})
    skill.setup()
    assert skill.control_step(0.05).data["head"]["data"] == {"pitch": {"value": 30.0}}


def test_gestures_run_on_the_robot():
    assert GestureSkill.execution_place.value == "robot"
    assert GestureSkill.execution_mode.value == "thread"


def test_a_streamed_arm_follows_a_path_from_where_it_stands(skill_config, gestures):
    (skill_config / "gesture.yaml").write_text(
        GESTURES + "streamed: [right_arm]\nfollow_through_s: {elbow: 0.1}\n", encoding="utf-8",
    )
    arm = Buffer({"elbow": SimpleNamespace(value=0.0)})
    skill = GestureSkill(observations={"right_arm": arm}, params={"arm": "right_arm", "gesture": "wave"})
    skill.setup()

    first = skill.control_step(0.05).data["right_arm"]
    assert first["action_type"] == ActionType.SERVO_J
    assert first["data"] == {"elbow": {"value": 0.0}}
    gestures.t += 1.0
    assert skill.control_step(0.05).data["right_arm"]["data"]["elbow"]["value"] > -50.0, "the elbow trails"
    gestures.t += 0.65
    assert skill.control_step(0.05).data["right_arm"]["data"] == {"elbow": {"value": pytest.approx(-20.0)}}
    skill.control_step(0.05)
    assert skill.finished


def test_a_gesture_streams_its_own_modules_and_the_rest_keep_joint_moves(skill_config, gestures):
    (skill_config / "gesture.yaml").write_text(
        GESTURES + "  flowing:\n    streamed: [right_arm]\n    follow_through_s: {elbow: 0.2}\n    keyframes:\n"
        "      - {duration_s: 1.0, right_arm: {elbow: -50.0}}\n",
        encoding="utf-8",
    )
    arm = Buffer({"elbow": SimpleNamespace(value=0.0)})
    flowing = GestureSkill(observations={"right_arm": arm}, params={"arm": "right_arm", "gesture": "flowing"})
    flowing.setup()
    wave = GestureSkill(observations={"right_arm": arm}, params={"arm": "right_arm", "gesture": "wave"})
    wave.setup()

    assert flowing.control_step(0.05).data["right_arm"]["action_type"] == ActionType.SERVO_J
    assert wave.control_step(0.05).data["right_arm"]["action_type"] == ActionType.MOVE_J
    assert GestureSkill.tool_spec({"arm": "right_arm"})["max_duration_s"] == pytest.approx(1.5 + 5.0)
    assert gesture_module.gesture_duration_s(
        {"follow_through_s": {"elbow": 0.2}, "keyframes": [{"duration_s": 1.0}]}, {},
    ) == pytest.approx(1.2)


def test_a_gestures_own_speed_wins(skill_config, gestures):
    (skill_config / "gesture.yaml").write_text(
        GESTURES + "  slow:\n    speed: 0.5\n    keyframes:\n      - {duration_s: 1.0, head: {pitch: 10.0}}\n",
        encoding="utf-8",
    )
    skill = GestureSkill(params={"arm": "head", "gesture": "slow"})
    skill.setup()
    assert skill.control_step(0.05).data["head"]["params"] == {"speed": 0.5}
