"""Play every gesture in conf/skills/gesture.yaml, one by one, to watch how each moves.

Runs on the controller host, with the robot and the relay up, in place of
``solarian run-controller``: it brings up the project's controller, stops the
skills its ``on_start`` started, and plays each gesture on every module it
names, printing its name and having the voice say it first.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from typing import Any, Callable, Mapping, NamedTuple

from omegaconf import OmegaConf

from solarian.cli import BaseCommand, CommandRegistry
from solarian.cli.base import listed
from solarian.utils import get_class, setup_process_logging

from solarian_move.gesture import GestureSkill

logger = logging.getLogger(__name__)

#: Seconds past a gesture's own duration before it counts as stuck and is stopped.
_OVERRUN_S = 5.0
#: Seconds the background skills get to stop.
_STOP_TIMEOUT_S = 10.0
#: Seconds for a last voice action to leave with a tick before the controller stops.
_FLUSH_S = 0.5
_CONTEXT = (
    "This is a gesture test run by the operator. Each time you are given a word, "
    "say only that word, nothing else, and do not answer anyone."
)


class Planned(NamedTuple):
    name: str
    modules: list[str]
    duration_s: float


def plan(
    cfg: Mapping[str, Any],
    robot_modules: set[str],
    only: list[str] | None = None,
    modules: list[str] | None = None,
) -> list[Planned]:
    """The gestures to play, in the file's order, each on the modules it names that the robot has.

    ``only`` keeps those gestures, ``modules`` those modules; a gesture left
    with no module is skipped.
    """
    gestures = cfg.get("gestures") or {}
    unknown = [name for name in only or () if name not in gestures]
    if unknown:
        raise SystemExit(f"No gesture {', '.join(unknown)} in conf/skills/gesture.yaml; known: {', '.join(gestures)}")
    follow_through = max((float(s) for s in (cfg.get("follow_through_s") or {}).values()), default=0.0)
    planned = []
    for name, entry in gestures.items():
        if only and name not in only:
            continue
        keyframes = entry.get("keyframes") or []
        named = list(dict.fromkeys(key for frame in keyframes for key in frame if key != "duration_s"))
        bound = [m for m in named if m in robot_modules and (not modules or m in modules)]
        if bound:
            duration = sum(float(frame.get("duration_s", 1.0)) for frame in keyframes) + follow_through
            planned.append(Planned(name, bound, duration))
    return planned


def robot_module_names(robot_cls: type) -> tuple[set[str], str | None]:
    """The robot class's module names, and the one that is a ``VoiceModule``, if any."""
    from solarian.core.module import Module

    modules = {name: getattr(robot_cls, name) for name in dir(robot_cls)
               if isinstance(getattr(robot_cls, name, None), Module)}
    try:
        from solarian_voice import VoiceModule
    except ImportError:
        return set(modules), None
    voice = next((name for name, module in modules.items() if isinstance(module, VoiceModule)), None)
    return set(modules), voice


class _Session:
    """The schedule ``play-gestures`` runs alongside the controller's own loop."""

    def __init__(self, controller, planned: list[Planned], voice: str | None, *, say: bool,
                 say_lead_s: float, pause_s: float, out: Callable[[str], None] = print):
        self.c = controller
        self.planned = planned
        self.voice = voice
        self.say = say and voice is not None
        self.say_lead_s = say_lead_s
        self.pause_s = pause_s
        self.out = out
        #: Set by Ctrl+C: the session stops the gesture and unmutes before the controller goes.
        self.interrupted = threading.Event()

    def __call__(self) -> None:
        self._stop_running_skills()
        if self.voice is not None:
            self._voice("MUTE", muted=True)
            self._voice("CONTEXT", text=_CONTEXT)
        try:
            for i, gesture in enumerate(self.planned, 1):
                if self.interrupted.is_set():
                    break
                self._play(i, gesture)
        finally:
            if self.interrupted.is_set():
                self.out("Interrupted: stopping.")
                self._stop_running_skills()
            if self.voice is not None:
                self._voice("MUTE", muted=False)
                time.sleep(_FLUSH_S)

    def _on_control(self, fn):
        return self.c.call_on_control_thread(fn).result(timeout=10.0)

    def _wait_until(self, condition: Callable[[], bool], timeout_s: float) -> bool:
        """Whether ``condition`` came true before the timeout, Ctrl+C or the controller's end."""
        deadline = time.monotonic() + timeout_s
        while not condition():
            if time.monotonic() > deadline or self.interrupted.is_set() or not self.c.running:
                return False
            time.sleep(0.05)
        return True

    def _pause(self, seconds: float) -> None:
        self._wait_until(lambda: False, seconds)

    def _voice(self, action: str, **params) -> None:
        from solarian.core.action import Action, ActionType
        from solarian_voice import VoiceAction

        entry = {"action_type": getattr(VoiceAction, action), "data": {}, "params": params}
        self._on_control(lambda: self.c.send_action(Action(action_type=ActionType.MODULE_ACTION,
                                                           data={self.voice: entry})))

    def _stop_running_skills(self) -> None:
        """Stop what the project started on its own (driving, body language), so only the gesture moves."""
        names = self._on_control(lambda: list(self.c.running_skills))
        for name in names:
            self._on_control(lambda name=name: self.c.stop_skill(name, reason="play-gestures needs the robot"))
        deadline = time.monotonic() + _STOP_TIMEOUT_S
        while any(self.c.skill_active(n) for n in names) and time.monotonic() < deadline and self.c.running:
            time.sleep(0.05)

    def _play(self, i: int, gesture: Planned) -> None:
        self.out(f"[{i}/{len(self.planned)}] {gesture.name}  {', '.join(gesture.modules)}  {gesture.duration_s:.1f} s")
        if self.say:
            self._voice("SAY", text=gesture.name.replace("_", " "))
            self._pause(self.say_lead_s)
        if self.interrupted.is_set():
            return
        skill = GestureSkill(params={"modules": gesture.modules, "gesture": gesture.name})
        name = self._on_control(lambda: self.c.start_skill(skill))
        if not self._wait_until(lambda: not self.c.skill_active(name), gesture.duration_s + _OVERRUN_S):
            if not self.interrupted.is_set():
                self.out(f"  {gesture.name} did not end in {gesture.duration_s + _OVERRUN_S:.1f} s; stopping it.")
            self._on_control(lambda: self.c.stop_skill(name, reason="play-gestures: gesture stopped"))
            return
        self._pause(self.pause_s)


@CommandRegistry.register("play-gestures", "controller")
class PlayGesturesCommand(BaseCommand):
    category = "Controller"
    help = "Play every gesture in conf/skills/gesture.yaml one by one, saying its name, to watch how each moves."
    description = """
    Runs on the controller host, with the robot and the relay up. Stop
    `solarian run-controller` first: a second controller on the relay would
    fight it. Pass the deployment the controller uses (-d <name>).

    It brings up the project's controller without its agent or a window (so it
    also runs over ssh on the robot's computer) and stops every
    skill its on_start started, such as driving and body language. If the robot
    has a voice module, its microphone is muted for the run so the robot does
    not answer itself. Then, for each gesture in the file's order, it prints
    [i/N], the name, the modules and the duration, has the voice say the name,
    plays it on every module it names (a two-arm gesture plays on both arms at
    once), waits for it to end and pauses before the next. The live voice may
    reword the name: the terminal line is the reliable label.

    Ctrl+C stops the gesture and unmutes the microphone; a second Ctrl+C quits
    at once.
    """
    params = {
        "gestures": "A list of gestures to play, [nod,wave] (default: all, in the file's order).",
        "on_modules": "A list of modules to play them on, [right_arm] (default: every module each gesture names).",
        "pause_s": "Seconds between one gesture's end and the next one's name (default: 2.0).",
        "say_lead_s": "Seconds between saying a gesture's name and starting it (default: 1.0).",
        "say": "Have the voice say each name (default: true).",
    }
    examples = (
        "solarian play-gestures -d a3_laptop_wifi",
        "solarian play-gestures -d a3_laptop_wifi 'gestures=[nod,wave]'",
        "solarian play-gestures -d a3_laptop_wifi on_modules=right_arm pause_s=4",
        "solarian play-gestures -d localhost say=false",
    )

    def handle(self, cfg) -> None:
        from solarian.conf import settings
        from solarian.core.configs import ControllerConfig
        from solarian.utils.configs import parse_with_friendly_errors

        def option(key: str, default):
            value = OmegaConf.select(cfg, key)
            return default if value is None else value

        only = listed(option("gestures", [])) or None
        modules = listed(option("on_modules", [])) or None
        robot_modules, voice = robot_module_names(get_class(settings.ROBOT_CLASS))
        planned = plan(GestureSkill.load_config(), robot_modules, only=only, modules=modules)
        if not planned:
            raise SystemExit("No gesture to play: conf/skills/gesture.yaml has none for these modules.")

        log_level = getattr(logging, getattr(settings, "LOG_LEVEL", "INFO"), logging.INFO)
        setup_process_logging(level=log_level, logger_name=None)
        controller_cfg = parse_with_friendly_errors(ControllerConfig, OmegaConf.to_container(cfg))
        controller_cfg.agent = None
        controller_cfg.record = False
        # No window and no cbreak terminal: it runs headless (on the robot's
        # computer too), and Ctrl+C reaches the handler below.
        controller_cfg.ui = "null"
        controller = get_class(settings.CONTROLLER_CLASS)(controller_cfg)
        session = _Session(controller, planned, voice, say=bool(option("say", True)),
                           say_lead_s=float(option("say_lead_s", 1.0)), pause_s=float(option("pause_s", 2.0)))

        def interrupt(signum, frame):
            signal.signal(signal.SIGINT, signal.default_int_handler)
            session.interrupted.set()

        previous = signal.signal(signal.SIGINT, interrupt)
        try:
            controller.connect()
            controller.initialize()
            controller.start(session=session)
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGINT, previous)
            controller.disconnect()
