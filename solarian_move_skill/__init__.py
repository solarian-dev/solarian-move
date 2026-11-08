"""Named-pose moves for a Solarian robot.

``MoveSkill`` reads poses from the project's ``conf/skills/move.yaml``.
``solarian install`` copies ``templates/skills/move.yaml`` there the first time.
"""

from solarian_move_skill.skill import Arrival, MoveSkill

__all__ = ["Arrival", "MoveSkill"]
