# Conformité au cahier des charges TSYP14 : The Living Map

Chaque exigence du challenge, et où le projet y répond. Environnement choisi : **Urban Search & Rescue**.

## Exigences du système

| Exigence du challenge | Notre réponse | Où le voir |
|---|---|---|
| Writer qui explore seul un espace sans GPS | 2 Writers explorent le bâtiment (LiDAR, odométrie), RTA qui force une balise tous les 1,5 m ou 30 s | `living_map_ws` : `writer_explorer.py`, `writer_rta.py` |
| Détecter au moins 2 types d'événements | 3 types : blessé (HUMAN), feu (FIRE), danger (HAZARD : eau, gaz) ; YOLO ou détecteur simulé | `event_detector_sim.py`, `yolo_detector.py` ; dashboard : formes et couleurs par type |
| Déposer des balises quand c'est utile | Balise RFID passive de 16 octets : quoi (code), où (x, y + direction de l'événement), quand (horodatage), confiance | `Beacon.msg` ; dashboard : traces de balises de chaque Writer |
| Message de balise compact + vieillissement | 16 octets signés HMAC-SHA256 ; l'ONA fait vieillir la confiance (PoD) et grandir l'incertitude ; statut RESCOUT si trop vieux | `ona_gateway.py` (Staleness Engine) ; le dashboard affiche **ces mêmes valeurs** (pas un second calcul) |
| ONA fonctionnelle qui relie la zone à l'extérieur | ONA à l'entrée : reçoit les rafales des relais, vérifie les signatures, fusionne (CRDT), traduit en GPS, transmet au poste | `ona_gateway.py` + `ros2/ros_mqtt_bridge.py` |
| Tout passe par l'ONA, aucun lien direct robots ↔ poste | Zéro radio dans la zone : un Writer ne transmet (balises, position, **scans LiDAR**) qu'au contact d'un Strong Node ; l'Executor seulement à l'entrée. Entre deux relais, ses scans restent à bord | `ros2/livmap_core.py` (`RadioContact`, `ScanBuffer`) ; dashboard : robot en pointillé « contact il y a X s » |
| Traduire les coordonnées du robot en GPS | Repère local (m, origine = entrée/ONA) → WGS84 (projection équirectangulaire) ; l'ONA envoie son origine GPS, le poste s'y cale | `common.py` (`local_to_wgs84`), `ona/site` ; dashboard : ancre (0, 0) affichée, carte posée au bon endroit |
| Transférer l'information à un poste distant | MQTT en TLS mutuel (lien longue distance qui tolère les coupures) → serveur NestJS → WebSocket sécurisé → navigateur | `docs/ARCHITECTURE.md`, `docs/SECURITE.md` |
| Briefer l'Executor avant son entrée | Les robots décident seuls : l'ONA calcule le briefing à partir des balises (cibles actives, feu avant blessé) et le remet à l'Executor à l'entrée. Le poste de commandement reçoit ce même briefing et l'affiche : il supervise, il n'envoie aucun ordre aux robots | `ona_gateway.py` (`/ona/mission`) ; dashboard : onglet Mission (lecture seule) |
| Executor qui navigue avec les balises héritées | L'Executor entre sans radio, suit le graphe des balises, corrige sa dérive à chaque balise lue, livre la balle extinctrice et le kit médical | `executor.py` ; dashboard : « en mission, zone sans radio », puis « revenu à l'entrée » |
| Carte en direct au poste de commandement | Carte **construite au fil des scans LiDAR** (aucun plan fourni à l'avance), cibles avec ellipse d'incertitude, traces de balises, robots, mise à jour poussée en temps réel | dashboard ; `ona/map` |

## La chaîne du challenge, de bout en bout

1. **Writer explore** : LiDAR + odométrie, RTA de sécurité.
2. **Événements détectés, balises déposées** : tag RFID de 16 octets, signé.
3. **L'ONA reçoit et traduit** : rafales aux relais, vérification HMAC, CRDT, conversion GPS, vieillissement.
4. **Lien sans fil / satellite** : MQTT TLS mutuel, messages signés Ed25519, reprise après coupure ; le poste affiche l'état du lien.
5. **Poste de commandement** : carte en direct, IA explicable qui classe et explique les cibles, suivi de la mission.
6. **L'Executor reçoit sa mission** : briefing calculé par l'ONA et remis à l'entrée ; le poste le reçoit en même temps et l'affiche.
7. **L'Executor entre et navigue avec les balises** : zéro radio, la mémoire est dans le sol.

## Barème de la phase finale (50 pts)

| Critère | Ce que nous montrons |
|---|---|
| Pitch et Q&A (8) | Scénario « le robot meurt, la mémoire survit » ; `docs/kill-demo-script.md` |
| Qualité de la solution (8) | Règle zéro radio respectée jusqu'à la carte ; un seul calcul de vieillissement ; robots autonomes, poste en supervision (aucun ordre vers les robots : surface d'attaque réduite) ; IA explicable (`docs/IA-EXPLICABLE.md`) |
| Technologies (5) | ROS 2 Humble, Gazebo, MQTT/Mosquitto, NestJS, Next.js, Astro UXDS, Foxglove, Docker ; choix justifiés |
| Prototype physique (15) | Mêmes nœuds en simulation et sur les robots : les Writers publient `/<nom>/scan` et `/<nom>/odom`, la carte se construit pareil |
| Architecture (5) | `docs/ARCHITECTURE.md`, `docs/ona-contract.md` |
| Manuel utilisateur (4) | Manuel (PDF) : démarrage en double-clic, lecture de l'écran, procédures, dépannage avec Foxglove |
| GitHub (5) | Lancement en une commande, simulation sans robots, tests automatiques, secrets hors du dépôt |

## Points à régler le jour de la démo

- **GPS de l'entrée** : mettre les vraies coordonnées de la salle dans `mission.yaml` (`origin_lat`, `origin_lon`). Le poste les reçoit de l'ONA et cale la carte dessus.
- **Relais** : positions réelles des Strong Nodes dans `mission.yaml` (`strong_nodes`) et, pour le pont, la variable `STRONG_NODES` si elles diffèrent.
- **Robots physiques** : chaque Writer publie son LiDAR sur `/<nom>/scan` et sa pose sur `/<nom>/odom`, dans le repère de l'ONA.

## Question probable du jury

**« La chaîne du challenge place le poste de commandement avant l'Executor : pourquoi ne choisit-il pas la mission ? »**
Dans un bâtiment effondré, le lien vers le poste distant peut couper à tout moment. Nos robots sont donc autonomes :
l'ONA, sur place, calcule le briefing à partir des balises et le remet à l'Executor. Le même briefing part au poste,
qui voit en direct ce que l'Executor va faire, pourquoi (IA explicable) et où il en est. Le poste supervise sans être
un point de défaillance : si le lien satellite tombe, la mission continue.
