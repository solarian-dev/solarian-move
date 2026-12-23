# solarian-move

Move a robot to a named pose. The pose names and joint values live in the project's `conf/skills/move.yaml`, not in the skill.

## Install

From a Solarian project:

```bash
solarian install solarian-move
```

That installs the package into the current Python environment, adds it to `pyproject.toml`, and copies `templates/move.yaml` to `conf/skills/move.yaml` when that file is not already there. An unpublished checkout installs the same way from a path:

```bash
solarian install plugins/solarian-move
```

## Use

Add a pose under `poses:` in `conf/skills/move.yaml`, then start the skill with that name:

```python
from solarian_move import MoveSkill

self.start_skill(
    MoveSkill(
        params={
            "pose": "home",
            "arm": "right_arm",
            "gripper": "right_gripper",
        }
    )
)
```

`pose` may be any key in that file. Arm values are normalized joint targets in `[-100, 100]`; gripper values are millimetres of aperture. `pose` may also be an inline dict of joint or Cartesian values for the arm.

## Gestures

`GestureSkill` plays a named gesture: timed joint keyframes, read from the project's `conf/skills/gesture.yaml`. Gestures are joint values of one robot, so the robot's plugin seeds that file:

```yaml
gestures:
  wave:
    description: Wave hello with the hand raised.   # offered to the agent
    keyframes:
      - {duration_s: 1.2, right_arm: {shoulder_pitch: -60.0, elbow: -50.0}}
      - {duration_s: 0.5, right_arm: {shoulder_pitch: -60.0, elbow: -20.0}}
```

Bind it to one module, or to several that play their own entries of the gesture at once:

```python
from solarian_move import GestureSkill

self.start_skill(GestureSkill(params={"arm": "right_arm", "gesture": "wave"}))
self.start_skill(GestureSkill(params={"modules": ["right_arm", "left_arm", "head"], "gesture": "wave"}))
```

Modules listed in `streamed` follow one smooth path through their keyframes instead of a joint move per keyframe; `follow_through_s` delays joints by name. A gesture can set its own `streamed` and `follow_through_s`, overriding the file's. The skill runs on the robot.

To watch every gesture one by one, with its name printed and said by the voice, stop `solarian run-controller` and run:

```bash
solarian play-gestures -d <deployment>
solarian play-gestures -d <deployment> 'gestures=[nod,wave]' on_modules=right_arm
```

## License

[Apache License 2.0](https://github.com/solarian-dev/solarian-move/blob/main/LICENSE). Copyright 2026 PrimaryKey Inc. See [NOTICE](https://github.com/solarian-dev/solarian-move/blob/main/NOTICE).

Solarian and the Solarian logo are trademarks of PrimaryKey Inc. See the [trademark policy](https://github.com/solarian-dev/solarian/blob/main/TRADEMARKS.md).
