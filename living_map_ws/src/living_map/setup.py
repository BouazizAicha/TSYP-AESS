from glob import glob
from setuptools import setup

package_name = 'living_map'
setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.py')),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
        ('share/' + package_name + '/models', glob('models/*.pt')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='Ahmed Hech',
    maintainer_email='hechahmed5@gmail.com',
    description='The Living Map (TSYP 14): stigmergic RFID memory for disconnected swarms',
    license='MIT',
    entry_points={'console_scripts': [
        'writer_explorer = living_map.writer_explorer:main',
        'writer_rta = living_map.writer_rta:main',
        'event_detector_sim = living_map.event_detector_sim:main',
        'yolo_detector = living_map.yolo_detector:main',
        'rfid_floor = living_map.rfid_floor:main',
        'ona_gateway = living_map.ona_gateway:main',
        'executor = living_map.executor:main',
        'world_effects = living_map.world_effects:main',
    ]},
)
