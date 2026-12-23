"""Play a named gesture: a timed sequence of joint poses on one or more modules."""

from __future__ import annotations

import time
from typing import Any, Mapping

from solarian.core.action import Action, ActionType
from solarian.core.execution import ExecutionMode, ExecutionPlace
from solarian.core.skill import Skill, written_modules

from solarian_move.keyframes import KeyframePlayer


def gesture_duration_s(entry: Mapping[str, Any], cfg: Mapping[str, Any]) -> float:
    """How long ``entry`` plays: its keyframes, then the longest follow-through it trails by."""
    follow_through = entry.get("follow_through_s", cfg.get("follow_through_s")) or {}
    return (
        sum(float(frame.get("duration_s", 1.0)) for frame in entry.get("keyframes") or ())
        + max((float(s) for s in follow_through.values()), default=0.0)
    )


class GestureSkill(Skill):
    """Play ``params["gesture"]`` on ``params["arm"]``, keyframe by keyframe.

    A gesture is this skill's vocabulary, so it lives in
    ``conf/skills/gesture.yaml``, which the robot's plugin seeds with joint
    values of that robot::

        gestures:
            wave:
                description: Wave hello with the hand raised.
                keyframes:
                    - {duration_s: 1.2, right_arm: {shoulder_pitch: -60.0, ...}}
                    - {duration_s: 0.5, right_arm: {...}}

    Each keyframe is a joint move (``MOVE_J``, normalized joint values) of the
    modules it names that this skill was bound to, played by
    :class:`~solarian_move.keyframes.KeyframePlayer`. A module the file lists
    in ``streamed`` follows one smooth path through its keyframes instead,
    delayed joint by joint by ``follow_through_s``. The skill ends after the
    last keyframe's duration. A gesture's ``speed``, ``streamed`` and
    ``follow_through_s`` override the file's. Only
    gestures with a ``description`` are offered to the agent; the others
    (variants, the ones body language plays while talking) are played by name.

    Bind it to one module with ``{"arm": "right_arm"}``, or to several with
    ``{"modules": ["right_arm", "left_arm", "head"]}``: each plays its own
    entries of the gesture, and the skill holds all of them.

    It runs on the robot, so a streamed path's targets do not cross the
    link to the controller.
    """

    execution_place = ExecutionPlace.ROBOT
    execution_mode = ExecutionMode.THREAD
    config_name = "gesture"
    config_filename = "gesture.yaml"

    @classmethod
    def _bound(cls, params: Mapping[str, Any]) -> set[str]:
        return written_modules(params) | set(params.get("modules") or ())

    @classmethod
    def _gestures(cls, modules: set[str]) -> dict[str, dict]:
        """The gestures with a keyframe for any of ``modules``."""
        gestures = cls.load_config().get("gestures") or {}
        return {
            name: entry for name, entry in gestures.items()
            if any(module in frame for frame in entry.get("keyframes") or [] for module in modules)
        }

    @classmethod
    def tool_spec(cls, params: Mapping[str, Any]) -> dict[str, Any]:
        spec = super().tool_spec(params)
        gestures = {name: entry for name, entry in cls._gestures(cls._bound(params)).items() if entry.get("description")}
        listed = "\n".join(f"- {name}: {entry['description']}" for name, entry in gestures.items())
        spec["description"] = (
            "Make an expressive gesture with the arm while talking; ends when the gesture "
            f"is done. Gestures:\n{listed}"
        )
        spec["parameters"] = {
            "type": "object",
            "properties": {"gesture": {"type": "string", "enum": list(gestures)}},
            "required": ["gesture"],
        }
        cfg = cls.load_config()
        spec["max_duration_s"] = max((gesture_duration_s(entry, cfg) for entry in gestures.values()), default=0.0) + 5.0
        return spec

    def commanded_module_names(self) -> set[str]:
        return self._bound(self.params)

    def setup(self):
        cfg = self.load_config()
        self.frequency = float(cfg.get("frequency", 20.0))
        self._speed = cfg.get("speed")
        self._streamed = cfg.get("streamed") or ()
        self._follow_through_s = cfg.get("follow_through_s") or {}
        self._player: KeyframePlayer | None = None

    def control_step(self, dt):
        now = time.monotonic()
        # Looked up here rather than in setup, so an unknown gesture fails the
        # skill on its first step wherever it runs.
        if self._player is None:
            name = self.params.get("gesture")
            modules = self.commanded_module_names()
            gestures = self._gestures(modules)
            if name not in gestures:
                self.fail(f"no gesture {name!r} for {', '.join(sorted(modules))}; known: {sorted(gestures)}")
            entry = gestures[name]
            self._player = KeyframePlayer(
                entry["keyframes"], modules, entry.get("speed", self._speed), now,
                streamed=entry.get("streamed", self._streamed),
                follow_through_s=entry.get("follow_through_s", self._follow_through_s),
                observations=self.observations,
            )
        if self._player.finished(now):
            self.finish()
            return None
        moves = self._player.step(now)
        if not moves:
            return None
        return Action(action_type=ActionType.MODULE_ACTION, data=moves)
