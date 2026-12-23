from concurrent.futures import Future

import pytest

from solarian.cli.help import WIDTH, format_command_help
from solarian.core.module import Module

import solarian_move.commands.play_gestures as play_gestures
from solarian_move.commands.play_gestures import Planned, PlayGesturesCommand, _Session, plan, robot_module_names

GESTURES = {
    "follow_through_s": {"elbow": 0.2},
    "gestures": {
        "wave": {"keyframes": [
            {"duration_s": 1.0, "right_arm": {"elbow": -50.0}, "left_arm": {"elbow": -50.0}},
            {"duration_s": 0.5, "right_arm": {"elbow": -20.0}},
        ]},
        "nod": {"keyframes": [{"duration_s": 0.4, "head": {"pitch": 30.0}}]},
        "tail": {"keyframes": [{"duration_s": 0.4, "tail": {"wag": 1.0}}]},
    },
}
ROBOT = {"right_arm", "left_arm", "head", "voice"}


def test_every_gesture_plays_in_the_files_order_on_the_modules_it_names():
    assert plan(GESTURES, ROBOT) == [
        Planned("wave", ["right_arm", "left_arm"], pytest.approx(1.7)),
        Planned("nod", ["head"], pytest.approx(0.6)),
    ]


def test_the_filters_keep_some_gestures_and_some_modules():
    assert [p.name for p in plan(GESTURES, ROBOT, only=["nod"])] == ["nod"]
    assert plan(GESTURES, ROBOT, modules=["left_arm"]) == [Planned("wave", ["left_arm"], pytest.approx(1.7))]
    with pytest.raises(SystemExit, match="No gesture shrug"):
        plan(GESTURES, ROBOT, only=["shrug"])


class Arm(Module):
    def control_step(self, *args, **kwargs):
        return None


def test_the_robots_modules_and_its_voice_are_read_off_its_class():
    VoiceModule = pytest.importorskip("solarian_voice").VoiceModule

    class Robot:
        right_arm = Arm.__new__(Arm)
        voice = VoiceModule.__new__(VoiceModule)
        scene = "not a module"

    assert robot_module_names(Robot) == ({"right_arm", "voice"}, "voice")


class FakeController:
    """Runs control-thread calls at once and plays a skill for one poll."""

    def __init__(self, running_skills=()):
        self.running = True
        self.running_skills = {name: object() for name in running_skills}
        self.log = []
        self._active = set()

    def call_on_control_thread(self, fn):
        future = Future()
        future.set_result(fn())
        return future

    def stop_skill(self, name, reason=""):
        self.log.append(("stop", name))
        self.running_skills.pop(name, None)

    def start_skill(self, skill):
        self.log.append(("start", skill.params["gesture"], skill.params["modules"]))
        name = f"gesture_{len(self.log)}"
        self._active.add(name)
        return name

    def skill_active(self, name):
        active = name in self._active
        self._active.discard(name)
        return active

    def send_action(self, action):
        from solarian_voice import VoiceAction

        ((module, entry),) = action.data.items()
        name = next(n for n in ("SAY", "MUTE", "CONTEXT") if getattr(VoiceAction, n) == entry["action_type"])
        self.log.append((module, name, entry["params"]))


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(play_gestures, "_FLUSH_S", 0.0)


def run(controller, voice="voice", **options):
    if voice is not None:
        pytest.importorskip("solarian_voice")
    lines = []
    session = _Session(controller, plan(GESTURES, ROBOT), voice, say=options.get("say", True),
                       say_lead_s=0.0, pause_s=0.0, out=lines.append)
    session()
    return lines


def test_it_stops_the_projects_skills_mutes_says_each_name_plays_it_and_unmutes():
    controller = FakeController(running_skills=["drive", "body_language"])
    lines = run(controller)

    assert controller.log == [
        ("stop", "drive"),
        ("stop", "body_language"),
        ("voice", "MUTE", {"muted": True}),
        ("voice", "CONTEXT", {"text": play_gestures._CONTEXT}),
        ("voice", "SAY", {"text": "wave"}),
        ("start", "wave", ["right_arm", "left_arm"]),
        ("voice", "SAY", {"text": "nod"}),
        ("start", "nod", ["head"]),
        ("voice", "MUTE", {"muted": False}),
    ]
    assert lines == ["[1/2] wave  right_arm, left_arm  1.7 s", "[2/2] nod  head  0.6 s"]


def test_a_robot_without_a_voice_only_plays():
    controller = FakeController()
    run(controller, voice=None)
    assert controller.log == [("start", "wave", ["right_arm", "left_arm"]), ("start", "nod", ["head"])]


def test_say_false_keeps_the_microphone_muted_for_the_run_but_says_nothing():
    controller = FakeController()
    run(controller, say=False)
    assert [entry for entry in controller.log if entry[1] == "SAY"] == []
    assert controller.log[0] == ("voice", "MUTE", {"muted": True})
    assert controller.log[-1] == ("voice", "MUTE", {"muted": False})


def test_an_interrupted_run_plays_nothing_more_and_unmutes():
    pytest.importorskip("solarian_voice")
    controller = FakeController()
    session = _Session(controller, plan(GESTURES, ROBOT), "voice", say=True, say_lead_s=0.0, pause_s=0.0,
                       out=lambda line: None)
    session.interrupted.set()
    session()
    assert not [entry for entry in controller.log if entry[0] == "start"]
    assert controller.log[-1] == ("voice", "MUTE", {"muted": False})


def test_the_gesture_lines_are_not_drawn_over_by_the_status_table():
    assert PlayGesturesCommand.status_board is False


def test_no_option_is_named_after_a_conf_folder():
    # The CLI seeds each option as `+<name>=null`, which Hydra reads as a
    # config group override when conf/<name>/ exists.
    assert not set(PlayGesturesCommand.params) & {"modules", "skills", "deployment", "controller", "robot"}


def test_the_command_documents_itself_as_the_cli_requires():
    cmd = PlayGesturesCommand()
    assert cmd.help and cmd.description.strip() and cmd.category
    assert all(example.startswith("solarian play-gestures") for example in cmd.examples)
    assert all(text.strip() for text in cmd.params.values())
    text = format_command_help("play-gestures", cmd, config_name="controller", uses_config=True)
    assert text.startswith("usage: solarian play-gestures")
    assert not [line for line in text.splitlines() if len(line) > WIDTH]
