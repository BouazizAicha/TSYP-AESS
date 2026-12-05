# One passive RFID tag = 16-byte CRDT payload + metadata used in simulation.
# Event codes
uint16 TRAIL=0      # breadcrumb only (RTA spatial/temporal drop)
uint16 HUMAN=1
uint16 FIRE=2
uint16 HAZARD=3
uint16 CLEAR=4

# ---- 16-byte payload (what is physically written on the tag) ----
uint32 timestamp    # seconds (sim clock)
int32 x_cm          # int24 on the tag, local frame relative to ONA origin
int32 y_cm          # int24 on the tag
uint16 event_code   # bits 0-7 type | bits 8-11 range to event (x0.1 m) | bits 12-15 direction (16 sectors, world frame)
float32 pod         # initial probability of detection [0..1]

# ---- metadata (not on the tag in reality) ----
string writer_id
uint32 seq
uint8[] hmac        # HMAC-SHA256 of the 16 bytes, filled on uplink to the ONA
