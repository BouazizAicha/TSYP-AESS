#!/usr/bin/env python3
"""
Branche la simulation de l'équipe (living_map_ws) sur le poste de commandement, comme l'exige le challenge :
  « Command Post -> Executor receives mission ».

Deux petites modifications, compatibles avec l'existant (relançable sans risque) :
  1. sim.launch.py : argument cp_approval (vrai par défaut). L'ONA publie son briefing sur
     /ona/mission_proposal au lieu de /ona/mission : c'est le poste de commandement qui valide
     et qui publie /ona/mission (via ros2/ros_mqtt_bridge.py). cp_approval:=false = comportement d'origine.
  2. executor.py : si le briefing contient « cp_order » (ordre choisi par l'opérateur), l'Executor le suit.
     Sans ce champ, sa règle d'origine s'applique (feu avant blessé).

Usage :  python3 integration/patch_living_map_ws.py ~/livmap/living_map_ws
puis     cd ~/livmap/living_map_ws && colcon build --packages-select living_map && source install/setup.bash
"""
import sys
from pathlib import Path

ws = Path(sys.argv[1] if len(sys.argv) > 1 else '~/livmap/living_map_ws').expanduser()
if not (ws / 'src/living_map/launch/sim.launch.py').exists():
    # Workspace ailleurs (ou dossier parent donné) : on le cherche dans le dossier personnel
    found = sorted(Path.home().glob('**/src/living_map/launch/sim.launch.py'), key=lambda p: len(p.parts))
    found = [f for f in found if '/install/' not in str(f) and '/build/' not in str(f)]
    if found:
        ws = found[0].parents[3]
        print(f'Workspace trouvé automatiquement : {ws}')
launch = ws / 'src/living_map/launch/sim.launch.py'
executor = ws / 'src/living_map/living_map/executor.py'
ok = True


def patch(path, marker, old, new, what):
    global ok
    if not path.exists():
        print(f'  [ERREUR] introuvable : {path}')
        ok = False
        return
    text = path.read_text(encoding='utf-8')
    if marker in text:
        print(f'  [déjà fait] {what}')
        return
    if old not in text:
        print(f'  [ERREUR] {what} : code inattendu dans {path.name}, modification non appliquée')
        ok = False
        return
    path.write_text(text.replace(old, new, 1), encoding='utf-8')
    print(f'  [ok] {what}')


print(f'Workspace : {ws}')
patch(launch, 'cp_approval',
      """    actions.append(Node(package='living_map', executable='ona_gateway', output='screen',""",
      """    # cp_approval (poste de commandement) : l'ONA propose, le poste valide et publie /ona/mission
    cp_approval = LaunchConfiguration('cp_approval').perform(context) == 'true'
    actions.append(Node(package='living_map', executable='ona_gateway', output='screen',
                        remappings=[('/ona/mission', '/ona/mission_proposal')] if cp_approval else [],""",
      'ONA : briefing proposé sur /ona/mission_proposal')
patch(launch, "DeclareLaunchArgument('cp_approval'",
      """        DeclareLaunchArgument('gui', default_value='true'),""",
      """        DeclareLaunchArgument('gui', default_value='true'),
        DeclareLaunchArgument('cp_approval', default_value='true',
                              description='the Command Post validates the mission before the Executor leaves'),""",
      'argument de lancement cp_approval')
patch(executor, 'cp_order',
      """        self.queue = sorted(active, key=lambda t: (rank.get(t['event_code'], 99), -t['pod']))""",
      """        self.queue = sorted(active, key=lambda t: (rank.get(t['event_code'], 99), -t['pod']))
        order = {tuple(o): i for i, o in enumerate(m.get('cp_order') or [])}
        if order:   # ordre validé par l'opérateur au poste de commandement
            self.queue = sorted(active, key=lambda t: order.get((t['writer'], t['seq']), 99))""",
      "Executor : suit l'ordre validé au poste (cp_order)")
print('Terminé.' if ok else 'Terminé avec des erreurs (voir ci-dessus).')
sys.exit(0 if ok else 1)
