"""One-shot exclusive move (named pose, joints, or Cartesian)."""

from __future__ import annotations

import time

from solarian.core.action import Action, ActionType
from solarian.core.execution import ExecutionMode
from solarian.core.ai.system1.skill import Skill

_POSE_AXES = ("x", "y", "z", "rx", "ry", "rz")


class MoveSkill(Skill):
    """Inline skill: emit one exclusive move, complete when the timeout elapses.

    ``params["pose"]`` is this skill's vocabulary, not the modules'. A string
    looks up ``conf/move.yaml`` at ``poses[name][params["arm"]]`` (and gripper
    if present). A dict is an inline joint or Cartesian target for the arm;
    Cartesian if any key is an axis, joints otherwise.
    """

    execution_mode = ExecutionMode.INLINE
    config_name = "move"
    timeout_s: float = 4.0

    def setup(self):
        cfg = self.load_config()
        self.frequency = float(cfg.get("frequency", self.frequency))
        self._sent = False
        self._done_after = 0.0

    def _targets(self) -> dict[str, dict[str, float]]:
        pose = self.params.get("pose")
        if isinstance(pose, str):
            return self._targets_from_config(pose)
        if isinstance(pose, dict):
            return self._targets_from_inline(pose)
        return {}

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

    def control_step(self, dt):
        if not self._sent:
            self._sent = True
            self._done_after = time.monotonic() + float(
                self.params.get("timeout_s", self.timeout_s)
            )
            targets = self._targets()
            if not targets:
                self.finish()
                return None
            params = {"frame": self.params.get("frame") or "world"}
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
        # The move is exclusive, so the module drives it on its own; all this
        # waits for is the timeout that says it should have arrived.
        if time.monotonic() >= self._done_after:
            self.finish()
        return None
