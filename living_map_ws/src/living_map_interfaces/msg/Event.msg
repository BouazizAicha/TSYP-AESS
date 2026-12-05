# Detection contract between perception (sim detector today, YOLO/thermal later)
# and the Writer RTA. Any detector publishing this on /<writer>/detections works.
std_msgs/Header header
uint16 event_code   # see Beacon.msg (1 human, 2 fire, 3 hazard)
float32 confidence  # becomes the PoD written on the tag
string label        # e.g. "person", "thermal>150C", "water"
float32 range       # distance robot -> event (m), 0 if unknown (camera depth / LiDAR)
float32 bearing     # direction of the event in the robot frame (rad, + = left)
