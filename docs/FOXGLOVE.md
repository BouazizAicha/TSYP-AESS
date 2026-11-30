# Foxglove : vérifier la couche ROS 2

Foxglove n'est **pas** le dashboard du poste de commandement. C'est la fenêtre de contrôle sur ROS 2, côté ONA :
il répond à la question « les données ROS 2 arrivent-elles, et sont-elles correctes ? », et il distingue
une panne du robot d'une panne du code.

## Lancer

Avec Docker (tout sur une machine) : `docker compose up -d --build`, le Foxglove Bridge écoute sur `wss://localhost:8765`.

Sur la VM Ubuntu (ROS 2 Humble), sans Docker :

```bash
sudo apt install ros-humble-foxglove-bridge ros-humble-foxglove-msgs
pip install -r requirements.txt
source /opt/ros/humble/setup.bash
ros2 launch ros2/launch/ona_stack.launch.py                  # simulateurs + bridge sécurisé + Foxglove
ros2 launch ros2/launch/ona_stack.launch.py sim_ona:=false   # avec les vraies cibles de la Team 1
```

La VM a besoin du paquet ONA : sur le poste de commandement, `python3 scripts/setup.py --host <IP de la VM>`
puis `python3 scripts/setup.py --export-ona ona-bundle`, et copiez `ona-bundle/` à la racine du dépôt sur la VM.

Dans Foxglove (Windows) :

1. Importez `broker/certs/ca.crt` dans « Autorités de certification racines de confiance » de Windows,
   sinon la connexion TLS est refusée. Pour un test rapide : `FOXGLOVE_TLS=0` (Docker) ou `tls:=false` (VM), et `ws://`.
2. **Open connection** → Foxglove WebSocket → `wss://<IP>:8765`.
3. **Layouts → Import from file** : `foxglove/living_map_robot_health.json` (phase 1 : vue 3D, santé des robots,
   batterie) et `foxglove/living-map-layout.json` (phase 2 : carte).

## Ce que montrent les layouts

| Layout | Panneau | Topic | Ce qu'on vérifie |
|---|---|---|---|
| robot health | 3D | `/scan`, `/tf`, `/odom` | lidar, position et cap du Writer et de l'Executor |
| robot health | Plot | `/battery_state` | batterie |
| les deux | Diagnostics | `/diagnostics` | pannes déclarées par le robot ; en phase 2, une ligne par cible et balise (OK à jour, WARN vieillit, ERROR perdue) |
| carte | Map | `/viz/map`, `/viz/robots/*/fix` | cibles, balises, ellipses d'incertitude, robots, route de la mission |
| les deux | Raw Messages | `/ona/parsed_targets`, `/ona/beacons`, `/executor/status` | messages bruts de la Team 1 et de l'Executor |
| les deux | Log | `/rosout` | erreurs des nœuds, dont « COMMANDE REJETÉE » |

## Panne du robot ou panne du code ?

| Ce qu'on voit | Signification | Où |
|---|---|---|
| `/diagnostics` en ERROR sur une pièce (ex. `writer/lidar`) | panne capteur déclarée par le robot | dashboard : Writer « panne lidar » ; Foxglove Diagnostics |
| un topic muet plus de 3 s, les autres actifs | capteur ou matériel | événement dans le journal du dashboard |
| **tous** les topics muets | nœud planté : **logiciel** (`node-down`) | dashboard : Writer « nœud planté », puis perdu |
| données correctes, comportement faux | bug de logique (TF, planification…) | Foxglove 3D / Raw Messages |

## Foxglove voit les données, le dashboard non ?

| Foxglove voit les cibles ? | Dashboard les voit ? | Où chercher |
|---|---|---|
| Non | Non | avant ROS 2 : ONA, robots, publication de `/ona/parsed_targets` (Team 1) |
| Oui | Non | après ROS 2 : bridge (`/rosout`), broker, serveur ; dans le journal du dashboard, « Message rejeté » = signature ou format |
| Oui | Oui, mais figées | lien coupé : bandeau rouge du dashboard |
| Plan envoyé, l'Executor ne bouge pas | — | commande rejetée (`/rosout`) ou Executor arrêté (`/executor/status`) |

## Sécurité du Foxglove Bridge

En phase 1, le Foxglove Bridge acceptait tout client et permettait de publier sur les topics. En phase 2
(`ros2/foxglove_bridge.yaml` pour Docker, `ros2/launch/ona_stack.launch.py` pour la VM) :

- **TLS** avec le certificat généré par `scripts/setup.py` ;
- **lecture seule** : `capabilities: [connectionGraph]`, aucune publication cliente, aucun service, aucun paramètre ;
- **liste blanche** : seuls les topics utiles au débogage sont exposés.

Vérifiez les noms de paramètres sur votre version avec `ros2 param dump /foxglove_bridge`.
