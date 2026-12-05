"""SIMULATION ONLY: payloads and their physical consequences in Gazebo.

- Carried payloads: a medical kit and an AFO fire ball are real objects resting on the
  Executor's deck (they ride with it). When the Executor deploys one
  (/executor/payload_drop), it disappears from the robot (the Executor spawns it on the floor).
- When the AFO ball is deployed, the fire is extinguished `extinguish_delay` s later: the burning
  model is removed and replaced by charred logs with a little residual smoke.
"""
import json

import math

import rclpy
from gazebo_msgs.srv import DeleteEntity
from nav_msgs.msg import Odometry
from rclpy.qos import qos_profile_sensor_data
from rclpy.node import Node
from std_msgs.msg import String

from .common import spawn_xml, yaw_from_quat

CHARRED = """<?xml version='1.0'?><sdf version='1.6'><model name='fire_extinguished'><static>true</static>
<link name='l'>
<visual name='ash'><pose>0 0 0.005 0 0 0</pose><geometry><cylinder><radius>0.3</radius><length>0.01</length></cylinder></geometry>
<material><ambient>0.12 0.12 0.12 1</ambient><diffuse>0.12 0.12 0.12 1</diffuse></material></visual>
<visual name='log1'><pose>0 0 0.04 0 1.5708 0.5</pose><geometry><cylinder><radius>0.04</radius><length>0.5</length></cylinder></geometry>
<material><ambient>0.08 0.06 0.05 1</ambient><diffuse>0.08 0.06 0.05 1</diffuse></material></visual>
<visual name='log2'><pose>0 0 0.07 0 1.5708 -0.6</pose><geometry><cylinder><radius>0.04</radius><length>0.5</length></cylinder></geometry>
<material><ambient>0.07 0.05 0.04 1</ambient><diffuse>0.07 0.05 0.04 1</diffuse></material></visual>
<visual name='foam'><pose>-0.05 0.05 0.02 0 0 0</pose><geometry><cylinder><radius>0.2</radius><length>0.03</length></cylinder></geometry>
<transparency>0.3</transparency><material><ambient>0.9 0.9 0.95 1</ambient><diffuse>0.9 0.9 0.95 1</diffuse></material></visual>
<visual name='smoke'><pose>0 0 0.5 0 0 0</pose><geometry><sphere><radius>0.1</radius></sphere></geometry>
<transparency>0.7</transparency><material><ambient>0.6 0.6 0.6 1</ambient><diffuse>0.6 0.6 0.6 1</diffuse></material></visual>
</link></model></sdf>"""


class WorldEffects(Node):
    def __init__(self):
        super().__init__('world_effects')
        self.declare_parameter('fire_model', 'fire_source')
        self.declare_parameter('fire_pos', [0.0, 0.0])
        self.declare_parameter('extinguish_delay', 10.0)
        self.fire_model = self.get_parameter('fire_model').value
        self.fire_pos = list(self.get_parameter('fire_pos').value)
        self.delay = self.get_parameter('extinguish_delay').value
        self.del_cli = self.create_client(DeleteEntity, '/delete_entity')
        from gazebo_msgs.srv import SpawnEntity
        self.spawn_cli = self.create_client(SpawnEntity, '/spawn_entity')
        self.timer = None
        self.done = False
        self.create_subscription(String, '/executor/payload_drop', self.on_payload, 10)

        # carried payloads: real (dynamic) objects resting on the Executor deck (0.15 m above the
        # ground); they ride with it thanks to friction and are removed when deployed.
        self.declare_parameter('carrier', 'executor')
        self.declare_parameter('deck_z', 0.15)
        carrier = self.get_parameter('carrier').value
        dz = self.get_parameter('deck_z').value
        white, red = '0.97 0.97 0.97 1', '0.9 0.05 0.05 1'

        def mat(c):
            return f"<material><ambient>{c}</ambient><diffuse>{c}</diffuse></material>"
        surf = "<surface><friction><ode><mu>1.5</mu><mu2>1.5</mu2></ode></friction></surface>"
        kit = ("<?xml version='1.0'?><sdf version='1.6'><model name='carried_medkit'><link name='l'>"
               "<inertial><mass>0.08</mass><inertia><ixx>6e-5</ixx><iyy>7e-5</iyy><izz>1e-4</izz>"
               "<ixy>0</ixy><ixz>0</ixz><iyz>0</iyz></inertia></inertial>"
               f"<collision name='c'><geometry><box><size>0.09 0.08 0.05</size></box></geometry>{surf}</collision>"
               f"<visual name='box'><geometry><box><size>0.09 0.08 0.05</size></box></geometry>{mat(white)}</visual>"
               f"<visual name='h'><pose>0 0 0.0255 0 0 0</pose><geometry><box><size>0.06 0.018 0.002</size></box></geometry>{mat(red)}</visual>"
               f"<visual name='v'><pose>0 0 0.0255 0 0 0</pose><geometry><box><size>0.018 0.06 0.002</size></box></geometry>{mat(red)}</visual>"
               "</link></model></sdf>")
        # the ball has a BOX collision so that it does not roll off the deck
        ball = ("<?xml version='1.0'?><sdf version='1.6'><model name='carried_ball'><link name='l'>"
                "<inertial><mass>0.03</mass><inertia><ixx>8e-6</ixx><iyy>8e-6</iyy><izz>8e-6</izz>"
                "<ixy>0</ixy><ixz>0</ixz><iyz>0</iyz></inertia></inertial>"
                f"<collision name='c'><geometry><box><size>0.04 0.04 0.04</size></box></geometry>{surf}</collision>"
                f"<visual name='v'><pose>0 0 0.006 0 0 0</pose><geometry><sphere><radius>0.026</radius></sphere></geometry>{mat(red)}</visual>"
                "</link></model></sdf>")
        self.carried = {'carried_medkit': (kit, 0.095, -0.085, dz + 0.025 + 0.004),
                        'carried_ball': (ball, 0.15, 0.06, dz + 0.02 + 0.004)}
        self.loaded = False
        self.create_subscription(Odometry, f'/{carrier}/ground_truth', self.on_carrier, qos_profile_sensor_data)

    def on_carrier(self, msg):
        if self.loaded or not self.spawn_cli.service_is_ready():
            return
        p = msg.pose.pose
        x, y, yaw = p.position.x, p.position.y, yaw_from_quat(p.orientation)
        c, s = math.cos(yaw), math.sin(yaw)
        for name, (sdf, ox, oy, z) in self.carried.items():
            spawn_xml(self.spawn_cli, name, sdf, x + c * ox - s * oy, y + s * ox + c * oy, z)
        self.loaded = True
        self.get_logger().info('payloads loaded on the Executor deck (medical kit + AFO ball)')

    def remove_carried(self, name):
        if name in self.carried:
            del self.carried[name]
            req = DeleteEntity.Request()
            req.name = name
            if self.del_cli.service_is_ready():
                self.del_cli.call_async(req)

    def on_payload(self, msg):
        try:
            item = json.loads(msg.data).get('item')
        except ValueError:
            item = msg.data
        if item == 'MEDICAL_KIT':
            self.remove_carried('carried_medkit')
        if item == 'AFO_FIRE_BALL':
            self.remove_carried('carried_ball')
        if item == 'AFO_FIRE_BALL' and not self.done and self.timer is None:
            self.get_logger().warn(f'AFO ball deployed: fire out in {self.delay:.0f} s')
            self.timer = self.create_timer(self.delay, self.extinguish)

    def extinguish(self):
        self.timer.cancel()
        self.done = True
        req = DeleteEntity.Request()
        req.name = self.fire_model
        if self.del_cli.service_is_ready():
            self.del_cli.call_async(req)
        spawn_xml(self.spawn_cli, 'fire_extinguished', CHARRED, self.fire_pos[0], self.fire_pos[1], 0.0)
        self.get_logger().warn('FIRE EXTINGUISHED')


def main():
    rclpy.init()
    rclpy.spin(WorldEffects())


if __name__ == '__main__':
    main()
