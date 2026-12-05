# The Living Map 🗺️

**TSYP 14 · ROS 2 Humble**

Radio doesn't work inside a collapsed building, so our robots pass information to each other by leaving **RFID tags on the floor**.

## How it works

1. Two **Writers** explore the building. When they find the fire and the injured person, they drop tags on the floor.
2. The data reaches the **entrance (ONA)** through relays placed at the doorways.
3. The **Executor** goes in **with no connection**. It follows the tags to put out the fire, then brings a medical kit to the injured person.

**If a robot breaks down, its tags stay on the floor.**

## The scenario

**1. Exploration**
Both Writers start at the entrance. The blue Writer explores the north wing and the green Writer explores the south wing. They stop regularly to drop a tag, every 1.5 m or every 30 s. Each tag stores the position, the time and what was found at that spot.

**2. Discoveries**
The blue Writer finds a **fire** and the green Writer finds an **injured person lying on the floor**. For each discovery, the robot stops and drops a special tag that also records exactly where the fire or the person is.

**3. Getting the information out**
When a Writer passes near a relay, it sends its tags. The data reaches the entrance, where the ONA puts it on a map with GPS coordinates. Older information is less reliable, so its uncertainty area grows on the map over time.

**4. Intervention**
As soon as both the fire and the injured person are known, the Executor (the bigger orange robot) receives its mission. From that moment it has no connection at all. It moves from tag to tag, and every tag it reads corrects its position.

- It goes to the **fire** first and throws a fire-extinguisher ball. The fire goes out 10 seconds later.
- It then goes around the other side of the building to reach the **injured person** and places the medical kit next to them.
- Finally, it returns to the entrance.

## Run

```bash
source ~/livmap/living_map_ws/install/setup.bash
ros2 launch living_map sim.launch.py
```

On a slow computer, add `gui:=false` to show RViz only.

## Using our AI

By default the simulation uses a simulated detector. To run our real YOLO model and decision engine instead:

```bash
pip3 install ultralytics
ros2 launch living_map sim.launch.py detector:=yolo
```

The model (`models/best.pt`) detects **human, fire, smoke and water**. Our decision engine confirms a detection over 3 of 5 frames before the robot drops a tag. Since the model was trained on real photos, the simple Gazebo shapes might not be recognised.

## Files

```
src/
├── living_map_interfaces/   messages (the tag, the detections)
├── living_map_description/  the robot (SolidWorks model) and the map
└── living_map/              the code for the robots and the ONA
```

To change the scenario (routes, fire and person positions, speeds), edit `living_map/config/mission.yaml`.
