"""One-shot exclusive move (named pose, joints, Cartesian, or an offset), and the gripper."""

from __future__ import annotations

import time
from typing import Any, Mapping

import numpy as np

from solarian.core.action import Action, ActionType
from solarian.core.execution import ExecutionMode
from solarian.core.pose import compose_ee_delta
from solarian.core.skill import Skill

_POSE_AXES = ("x", "y", "z", "rx", "ry", "rz")
#: A target field its module reports under another name, in the target's
#: unit: a gripper takes its aperture in mm as ``gripper`` and reports it as
#: ``aperture_mm`` (its ``gripper`` reading is in servo units).
_READINGS = {"gripper": "aperture_mm"}


class Arrival:
    """When an exclusive move has ended, judged from the modules' readings.

    It has arrived when every targeted field reads within tolerance of its
    target, and stopped when no targeted field has moved for ``settle_s``
    (a gripper closed on an object, a pose just out of reach). Stillness
    counts only from ``settle_after_s`` after the move was sent, so a move
    the module has not yet begun does not read as stopped.
    """

    #: Joint targets are in the module's normalized units; gripper apertures in mm.
    joint_tolerance: float = 2.0
    position_tolerance_m: float = 0.005
    angle_tolerance_rad: float = 0.05
    #: A field that drifts less than this share of its tolerance is still.
    still_fraction: float = 0.25
    settle_s: float = 0.3
    settle_after_s: float = 0.5

    def __init__(self, targets: Mapping[str, Mapping[str, float]], sent_at: float):
        self._targets = [(module, name, float(value)) for module, values in targets.items()
                         for name, value in values.items()]
        self._sent_at = sent_at
        self._anchor: list[float] | None = None
        self._anchor_at = 0.0

    def _tolerance(self, name: str) -> float:
        if name in ("x", "y", "z"):
            return self.position_tolerance_m
        if name in ("rx", "ry", "rz"):
            return self.angle_tolerance_rad
        return self.joint_tolerance

    @staticmethod
    def _gap(name: str, a: float, b: float) -> float:
        d = a - b
        if name in ("rx", "ry", "rz"):
            d = (d + np.pi) % (2 * np.pi) - np.pi
        return abs(d)

    def _readings(self, observations: Mapping[str, Any]) -> list[float] | None:
        readings = []
        for module, name, _ in self._targets:
            buffer = observations.get(module)
            obs = None if buffer is None else buffer.latest()
            try:
                try:
                    readings.append(float(obs[_READINGS.get(name, name)].value))
                except KeyError:
                    readings.append(float(obs[name].value))
            except (KeyError, AttributeError, TypeError, ValueError):
                return None
        return readings

    def check(self, observations: Mapping[str, Any], now: float) -> str | None:
        """``"arrived"``, ``"stopped"``, or ``None`` while it moves or nothing is read."""
        readings = self._readings(observations)
        if readings is None:
            return None
        names = [name for _, name, _ in self._targets]
        if all(self._gap(n, r, t) <= self._tolerance(n) for n, r, (_, _, t) in zip(names, readings, self._targets)):
            return "arrived"
        if now - self._sent_at < self.settle_after_s:
            return None
        if self._anchor is None or any(
            self._gap(n, r, a) > self.still_fraction * self._tolerance(n)
            for n, r, a in zip(names, readings, self._anchor)
        ):
            self._anchor, self._anchor_at = readings, now
            return None
        return "stopped" if now - self._anchor_at >= self.settle_s else None


class MoveSkill(Skill):
    """Inline skill: emit one exclusive move, complete when the arm arrives.

    ``params["pose"]`` is this skill's vocabulary, not the modules'. A string
    looks up ``conf/skills/move.yaml`` at ``poses[name][params["arm"]]`` (and gripper
    if present). A dict is an inline joint or Cartesian target for the arm;
    Cartesian if any key is an axis, joints otherwise.

    ``params["delta"]`` (``{"x", "y", "z"}`` in m) instead moves the arm by that
    offset from its measured pose, along ``params["frame"]`` (``world`` or
    ``ee``) axes. ``params["gripper_mm"]`` sets the gripper's aperture, alone or
    with either.

    As an agent tool, the bound ``params["offer"]`` says which of ``pose``,
    ``delta`` or ``gripper`` the planner chooses (see :meth:`tool_spec`).
    """

    execution_mode = ExecutionMode.INLINE
    config_name = "move"
    #: The longest a move runs when :class:`Arrival` never says it ended.
    timeout_s: float = 4.0
    #: Largest offset per axis one ``delta`` move takes, in m. A planner's
    #: nudge is a correction; a longer one is a mistake to bound.
    max_delta_m: float = 0.10

    @classmethod
    def tool_spec(cls, params: Mapping[str, Any]) -> dict[str, Any]:
        cfg = cls.load_config()
        spec = super().tool_spec(params)
        spec["max_duration_s"] = float(params.get("timeout_s", cls.timeout_s)) + 5.0
        offer = params.get("offer", "pose")
        if offer == "pose":
            poses = {
                name: entry for name, entry in (cfg.get("poses") or {}).items()
                if params.get("arm") in entry
            }
            listed = "\n".join(
                f"- {name}: {entry['description']}" if entry.get("description") else f"- {name}"
                for name, entry in poses.items()
            )
            spec["description"] = (
                "Move the arm (and gripper) to a named pose along a joint path; ends when it "
                f"arrives. Poses:\n{listed}"
            )
            spec["parameters"] = {
                "type": "object",
                "properties": {"pose": {"type": "string", "enum": list(poses)}},
                "required": ["pose"],
            }
        elif offer == "delta":
            limit = float(cfg.get("max_delta_m", cls.max_delta_m))
            frame = params.get("frame") or "world"
            axes = (
                "x, y, z along the gripper's own axes" if frame == "ee"
                else "x, y, z along the robot base's axes (z up)"
            )
            spec["description"] = (
                f"Move the gripper in a short straight line from where it is now: {axes}, "
                f"in metres, at most {limit} m per axis, orientation kept. For small corrections, "
                "lifting clear, and nudging an object."
            )
            spec["parameters"] = {
                "type": "object",
                "properties": {
                    "delta": {
                        "type": "object",
                        "properties": {
                            axis: {"type": "number", "minimum": -limit, "maximum": limit}
                            for axis in ("x", "y", "z")
                        },
                        "description": "Offset in metres; omitted axes are 0.",
                    },
                },
                "required": ["delta"],
            }
        elif offer == "gripper":
            low = float(params.get("gripper_min_mm", 0.0))
            high = float(params.get("gripper_max_mm", 85.0))
            spec["description"] = (
                f"Open or close the gripper to an aperture between {low:g} mm (closed) and "
                f"{high:g} mm (fully open). The arm does not move."
            )
            spec["parameters"] = {
                "type": "object",
                "properties": {"gripper_mm": {"type": "number", "minimum": low, "maximum": high}},
                "required": ["gripper_mm"],
            }
        else:
            raise ValueError(f"MoveSkill offers pose, delta or gripper, not {offer!r}")
        return spec

    def setup(self):
        cfg = self.load_config()
        self.frequency = float(cfg.get("frequency", self.frequency))
        self._max_delta_m = float(cfg.get("max_delta_m", self.max_delta_m))
        self._sent = False
        self._done_after = 0.0
        self._arrival: Arrival | None = None
        self._give_up_at = time.monotonic() + self._timeout()

    def _timeout(self) -> float:
        return float(self.params.get("timeout_s", self.timeout_s))

    def _targets(self) -> dict[str, dict[str, float]] | None:
        """Per-module targets; ``None`` while a ``delta`` waits for the arm's pose."""
        targets: dict[str, dict[str, float]] = {}
        pose = self.params.get("pose")
        if isinstance(pose, str):
            targets = self._targets_from_config(pose)
        elif isinstance(pose, dict):
            targets = self._targets_from_inline(pose)
        arm = self.params.get("arm")
        if self.params.get("delta") and isinstance(arm, str):
            measured = self._measured_pose(arm)
            if measured is None:
                return None
            targets[arm] = self._offset(measured, self.params["delta"])
        gripper = self.params.get("gripper")
        if self.params.get("gripper_mm") is not None and isinstance(gripper, str):
            targets[gripper] = {"gripper": float(self.params["gripper_mm"])}
        return targets

    def _targets_from_config(self, name: str) -> dict[str, dict[str, float]]:
        poses = self.load_config().get("poses") or {}
        if name not in poses:
            raise KeyError(
                f"No pose {name!r} in conf/{self.config_name}.yaml. "
                f"Known: {sorted(poses)}"
            )
        entry = poses[name]
        targets: dict[str, dict[str, float]] = {}
        for role in ("arm", "gripper"):
            module = self.params.get(role)
            if isinstance(module, str) and module in entry:
                targets[module] = {k: float(v) for k, v in entry[module].items()}
        return targets

    def _targets_from_inline(self, fields: dict) -> dict[str, dict[str, float]]:
        arm = self.params.get("arm")
        if not isinstance(arm, str):
            return {}
        cartesian_keys = set(fields) & set(_POSE_AXES)
        joint_keys = set(fields) - cartesian_keys
        if cartesian_keys and joint_keys:
            raise ValueError("pose dict mixes joint and Cartesian keys")
        values = {
            key: float(v["value"] if isinstance(v, dict) else v)
            for key, v in fields.items()
        }
        return {arm: values}

    def _measured_pose(self, arm: str) -> np.ndarray | None:
        buffer = self.observations.get(arm)
        obs = None if buffer is None else buffer.latest()
        if obs is None:
            return None
        try:
            return np.array([float(obs[axis].value) for axis in _POSE_AXES])
        except (KeyError, AttributeError, TypeError):
            return None

    def _offset(self, measured: np.ndarray, delta: Mapping[str, Any]) -> dict[str, float]:
        """World pose ``delta`` away from ``measured``, each axis clipped to ``max_delta_m``."""
        step = np.zeros(6)
        for i, axis in enumerate(("x", "y", "z")):
            step[i] = np.clip(float(delta.get(axis) or 0.0), -self._max_delta_m, self._max_delta_m)
        if (self.params.get("frame") or "world") == "ee":
            target = compose_ee_delta(measured, step)
        else:
            target = measured + step
        return {axis: float(v) for axis, v in zip(_POSE_AXES, target)}

    def control_step(self, dt):
        if not self._sent:
            targets = self._targets()
            if targets is None:
                if time.monotonic() >= self._give_up_at:
                    self.fail(f"no pose from {self.params['arm']} to move from")
                return None
            self._sent = True
            now = time.monotonic()
            self._done_after = now + self._timeout()
            if not targets:
                self.finish()
                return None
            self._arrival = Arrival(targets, now)
            params = {"frame": "world" if self.params.get("delta") else self.params.get("frame") or "world"}
            if "speed" in self.params:
                params["speed"] = self.params.get("speed")
            return Action(
                action_type=ActionType.MODULE_ACTION,
                data={
                    module: {
                        "action_type": (
                            ActionType.MOVE_L
                            if set(values) & set(_POSE_AXES)
                            else ActionType.MOVE_J
                        ),
                        "data": {
                            name: {"value": value} for name, value in values.items()
                        },
                        "params": params,
                    }
                    for module, values in targets.items()
                },
            )
        # The move is exclusive, so the module drives it on its own; this only
        # watches the readings for its end.
        now = time.monotonic()
        if now >= self._done_after or self._arrival.check(self.observations, now):
            self.finish()
        return None
