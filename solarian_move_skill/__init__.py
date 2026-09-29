"""Named-pose moves for a Solarian robot.

``MoveSkill`` reads poses from the project's ``conf/move.yaml``. ``solarian
install`` copies ``templates/move.yaml`` there the first time.
"""

from solarian_move_skill.skill import MoveSkill

__all__ = ["MoveSkill"]
