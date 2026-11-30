# The Living Map · Poste de commandement et ONA

TSYP14 · IEEE RAS × IEEE AESS Tunisia · **Track 3 : Dashboard & Documentation**

Ce dépôt contient tout ce qui se trouve à l'extérieur des décombres : la partie ROS 2 de l'**Outside Network Area
(ONA)**, le broker MQTT, le serveur et le **dashboard du poste de commandement**. Le poste affiche ce que le Writer
a découvert, dit à l'opérateur ce qui est encore fiable, propose avec une IA explicable l'ordre de visite de
l'Executor et lui envoie sa mission via l'ONA. En phase 2, toute la chaîne est chiffrée, authentifiée et signée.

![Dashboard pendant une mission](docs/img/capture-mission.png)

## Démarrage rapide

```bash
pip install -r requirements.txt
python3 scripts/setup.py --host <IP de la VM>      # certificats, clés, mots de passe (rien n'est commité)
docker compose up -d --build                        # broker + poste + IA + ROS 2 (premier build ≈ 15 min)
```

| Quoi | Où |
|---|---|
| Dashboard du poste de commandement | https://localhost:3001 (identifiants : `secrets/dashboard-credentials.txt`) |
| Foxglove (débogage ROS 2) | `wss://localhost:8765`, layouts dans `foxglove/` ([docs/FOXGLOVE.md](docs/FOXGLOVE.md)) |
| Broker MQTT | `localhost:8883` (TLS mutuel) |

Importez `broker/certs/ca.crt` dans le navigateur ou le système pour éviter l'avertissement de certificat.

Sans Docker, sur le PC du poste (avec Mosquitto installé), et données simulées MQTT au lieu de ROS 2 :

```bash
(cd backend && npm ci && npm run build) && (cd dashboard && npm ci && npm run build)
scripts/start-demo.sh        # broker + serveur + IA + ONA simulée ;  MOCK=0 pour utiliser le vrai bridge ROS 2
scripts/stop-demo.sh
```

Sur la VM ROS 2 de l'ONA : voir [docs/FOXGLOVE.md](docs/FOXGLOVE.md) (`ros2 launch ros2/launch/ona_stack.launch.py`).

## Ce que fait le poste de commandement

| Fonction | Détail |
|---|---|
| Carte en direct | plan du bâtiment, point d'ancrage du repère, cibles suivies et **balises** (fanion), ellipses d'incertitude qui grandissent avec l'âge, robots et chemin parcouru ; fonctionne sans internet |
| Fraîcheur | chaque information passe de **À jour** à **Vieillit** puis **Perdue** ; une balise vieillit plus lentement qu'une cible suivie |
| IA explicable | score 0–100 par cible ou balise ; **Pourquoi ?** détaille chaque contribution (leur somme est le score), les limites et les incohérences |
| Mission de l'Executor | proposition de l'IA, modifiable, envoyée **signée** comme un plan ; chaque étape revient avec son statut ; annulation possible |
| Santé du système | lien ONA, Writer (exploration, panne capteur, nœud planté), Executor, intégrité des messages, IA ; bandeau en cas de coupure |
| Journal | balises, événements de l'ONA, changements d'état, alertes IA et sécurité, actions des utilisateurs (`logs/audit.jsonl`, chaîné) |
| Rôles | **opérateur** (agit) et **observateur** (lecture seule) |

## Sécurité (nouveau en phase 2)

TLS mutuel sur MQTT et droits par topic, signatures Ed25519 de bout en bout avec anti-rejeu, commandes vers
l'Executor signées, validation stricte, JWT révocable avec rôles, limite d'actions, journal d'audit chaîné,
Foxglove en lecture seule. Modèle de menaces : [docs/SECURITE.md](docs/SECURITE.md).

```bash
python3 scripts/security_check.py     # 15 attaques tentées sur la chaîne en marche, toutes doivent échouer
python3 scripts/verify_audit.py       # intégrité du journal d'audit
```

## Démonstration

Avec Docker, les simulateurs ROS 2 de la phase 1 tournent en boucle (≈ 90 s) : le Writer explore, dépose des
balises, tombe en panne ; l'Executor part vers les balises. Avec `scripts/start-demo.sh`, l'ONA simulée en MQTT suit ce scénario :

| t (s) | Événement | Ce que montre le dashboard |
|---|---|---|
| 3 à 12 | victime T-01, feu F-01, fuite de gaz G-01 | nouvelles cibles, ellipses |
| 18 | victime T-02 à 7 m du feu | l'IA la place en tête (+15 « proche d'un danger ») |
| 25 | balise B-05 : victime inconsciente | balise avec son message, dans le plan proposé |
| 35 | balise B-06 : plafond effondré | |
| 40 | saut de position impossible sur T-01 | « À vérifier », message écarté par l'IA |
| 60 | étape « Kill » : le Writer s'arrête | événement « node down », Writer perdu, ses balises restent |
| 75 | l'Executor entre | il suit le plan envoyé, étape par étape |
| 100 à 115 | coupure du lien | bandeau rouge, données qui vieillissent, puis messages gardés livrés |

Script de la démonstration de 30 s : [docs/kill-demo-script.md](docs/kill-demo-script.md).

## Tests

```bash
python3 -m pytest -q ros2/tests              # logique du bridge (phase 1)
python3 -m unittest discover -s ai           # moteur de décision
python3 -m unittest discover -s tests        # signatures
python3 scripts/security_check.py            # chaîne complète en marche
```

## Documentation

| Document | Contenu |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | composants, flux, phase 1 → phase 2, fraîcheur, déploiement |
| [docs/ona-contract.md](docs/ona-contract.md) | contrat MQTT et ROS 2, enveloppe signée, commandes |
| [docs/SECURITE.md](docs/SECURITE.md) | menaces, contre-mesures, secrets, vérifications |
| [docs/FOXGLOVE.md](docs/FOXGLOVE.md) | lancement sécurisé, layouts, panne du robot ou du code |
| [maps/README.md](maps/README.md) | carte hors ligne et plan du bâtiment |
| [docs/Living_Map_Phase1_Technical_Report.docx](docs/Living_Map_Phase1_Technical_Report.docx) | rapport technique de la phase 1 |
| [docs/phase1-plan.md](docs/phase1-plan.md) | plan de la phase 1 |

## Structure

```
ros2/        ONA sous ROS 2 : simulateurs, bridge sécurisé, visualisation Foxglove, launch, Docker (phase 1 + 2)
backend/     serveur NestJS du poste de commandement
dashboard/   dashboard Next.js (export statique servi par le serveur)
ai/          moteur de décision explicable + service MQTT + tests
pycommon/    .env, client MQTT sécurisé, signatures, conversion de repère
config/      seuils de fraîcheur et poids de l'IA ; site (point d'ancrage, plan, carte)
mock/        ONA simulée en MQTT, sans ROS 2
scripts/     setup (secrets), démarrage, tuiles hors ligne, tests de sécurité, vérification de l'audit
foxglove/    layouts Foxglove (santé des robots, carte)
maps/        plan du bâtiment (simulé) et tuiles hors ligne
docs/        documentation, rapport de phase 1, captures
```

## Limites connues

- Contrat : `event_type` des cibles et sens de `orientation` à confirmer avec la Team 1 ([docs/ona-contract.md](docs/ona-contract.md)).
- Les modifications ROS 2 (bridge sécurisé, visualisation, launch, Docker) ont été testées avec des modules ROS simulés et
  les tests de la phase 1, pas encore dans le conteneur ROS : à valider avec `docker compose up` avant la démo.
- Le plan du bâtiment fourni est simulé (`maps/plan-demo.svg`) ; le tracé de zone et la remise à zéro des simulateurs
  de la phase 1 ne sont pas repris dans le nouveau dashboard.
- SROS 2 n'est pas activé (trafic ROS 2 local à la machine de l'ONA).
