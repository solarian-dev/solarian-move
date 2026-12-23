"""Named-pose moves and gestures for a Solarian robot.

``MoveSkill`` reads poses from the project's ``conf/skills/move.yaml``.
``solarian install`` copies ``templates/skills/move.yaml`` there the first time.
``GestureSkill`` reads gestures from ``conf/skills/gesture.yaml``, which the
robot's plugin seeds with that robot's joint values.
"""

from solarian_move.gesture import GestureSkill
from solarian_move.skill import Arrival, MoveSkill

__all__ = ["Arrival", "GestureSkill", "MoveSkill"]
