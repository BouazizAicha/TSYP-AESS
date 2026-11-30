# Architecture (phase 2)

## Vue d'ensemble

```mermaid
flowchart LR
  subgraph ONA["ONA : ROS 2 Humble (conteneur ros ou VM)"]
    W[Writer<br/>odom, scan, diagnostics] --> T["/ona/parsed_targets<br/>/ona/beacons"]
    T --> B[ros_mqtt_bridge.py<br/>signe Ed25519, santé des robots,<br/>plans de mission]
    W --> B
    E[Executor] <-->|"/executor/mission<br/>/executor/status"| B
    T --> V[foxglove_viz.py]
    V --> FB[Foxglove Bridge<br/>TLS, lecture seule]
  end
  FB -.->|wss:8765| FG[Foxglove<br/>débogage]
  B <-->|"MQTT TLS mutuel 8883<br/>lien sans fil / satellite"| M[(Mosquitto<br/>ACL, persistance)]
  subgraph CP["Poste de commandement"]
    M <--> N[NestJS<br/>vérifie, valide, fraîcheur,<br/>JWT, signe les commandes]
    M <--> IA[Service IA Python<br/>règles explicables]
    N -->|HTTPS + WSS 3001| D[Dashboard Next.js<br/>Astro UXDS]
  end
```

Toute communication entre l'intérieur (robots) et l'extérieur passe par l'ONA, comme l'exige le challenge :
il n'existe aucun lien direct entre les robots et le poste de commandement.

## Ce qui vient de la phase 1, ce qui change en phase 2

| Partie | Phase 1 | Phase 2 |
|---|---|---|
| ROS 2 (`ros2/`) | simulateurs Writer / Executor / cibles, bridge, détection de pannes, Foxglove | conservé ; bridge sécurisé, plans de mission, battement de cœur, vue carte Foxglove |
| Broker | Mosquitto 1883, accès anonyme | Mosquitto 8883, TLS mutuel, mot de passe, droits par topic |
| Serveur | Node.js + WebSocket | NestJS (TypeScript) : signatures, validation zod, JWT et rôles, journal d'audit chaîné |
| Dashboard | React / Vite / OpenLayers | Next.js (export statique) + Astro UXDS + Leaflet : carte hors ligne, plan du bâtiment, IA expliquée |
| IA | — | service Python : priorités explicables, proposition de mission, incohérences |
| Contrat | `docs/ona-contract.md` | mêmes topics + champs facultatifs + `ona/heartbeat` + `cmd/assign-plan` |

Le choix NestJS + Next.js est justifié dans le document de choix technologiques de l'équipe.

## Rôle de chaque composant

| Composant | Technologie | Rôle |
|---|---|---|
| Simulateurs | Python, rclpy | faux Writer (lidar, batterie, pannes), fausses cibles et balises, faux Executor |
| Bridge | Python, rclpy, paho-mqtt | ROS 2 → MQTT signé ; santé des robots (capteur muet / nœud planté) ; commandes vérifiées → Executor |
| Visualisation Foxglove | Python, foxglove_msgs | carte GeoJSON, positions GPS, diagnostics par cible |
| Broker | Mosquitto 2 | QoS 1, sessions persistantes : rien n'est perdu pendant une coupure |
| Serveur | NestJS 11 | vérifie, valide, calcule la fraîcheur, authentifie, pousse l'état, signe les commandes, journalise |
| IA | Python | score explicable (somme des contributions), ordre de visite, incohérences |
| Dashboard | Next.js 15, Astro UXDS, Leaflet | interface de l'opérateur, servie par NestJS, utilisable hors ligne |

## Vie d'un événement

```mermaid
sequenceDiagram
  participant W as Writer
  participant B as Bridge (ONA)
  participant M as Mosquitto
  participant IA as Service IA
  participant N as NestJS
  participant D as Dashboard
  participant E as Executor
  W->>B: /ona/beacons : victime marquée
  B->>M: beacons/B-5 + events/... (signés, QoS 1)
  M->>N: messages
  N->>N: signature, anti-rejeu, schéma, fraîcheur
  M->>IA: beacons/B-5
  IA->>M: cp/ai/priorities (scores + explications)
  M->>N: priorités
  N->>D: instantané chaque seconde (WSS)
  D->>N: l'opérateur valide le plan (JWT, rôle opérateur)
  N->>M: cmd/assign-plan (signé par le poste)
  M->>B: commande
  B->>B: vérifie la signature du poste
  B->>E: /executor/mission (étape 1)
  E->>B: /executor/status : done
  B->>M: missions/M-n : done, puis étape suivante
```

## Fraîcheur et vieillissement

Réglés dans `config/event-types.json`, partagé par le serveur, l'IA et la visualisation Foxglove :

| Type | À jour | Vieillit | Perdue | Demi-vie de la confiance | Croissance de l'incertitude |
|---|---|---|---|---|---|
| Victime | < 30 s | 30 à 120 s | > 120 s | 120 s | 0,5 m/min |
| Feu | < 10 s | 10 à 45 s | > 45 s | 30 s | 3 m/min |
| Gaz | < 15 s | 15 à 60 s | > 60 s | 45 s | 4 m/min |
| Danger | < 15 s | 15 à 60 s | > 60 s | 60 s | 2 m/min |
| Effondrement / obstacle | < 60 s | 60 à 300 s | > 300 s | 600 s | 0 |
| Cible sans type | < 10 s | 10 à 30 s | > 30 s | 60 s | 1 m/min |
| **Balise** (tout type) | < 5 min | 5 à 30 min | > 30 min ou expirée | 15 min | selon le type |

Une balise marque un lieu fixe : son information vieillit plus lentement qu'une cible suivie. L'incertitude est plafonnée à 50 m.

## Traduction du repère

Les robots travaillent dans un repère local (mètres). Le bridge, le serveur, l'IA et la visualisation utilisent
la même formule et le même point d'ancrage (`config/site.json`, `ANCHOR_LAT/ANCHOR_LON`) pour passer en GPS.
Le dashboard affiche ce point d'ancrage et le plan du bâtiment.

## Déploiement

| Machine | Ce qui tourne | Secrets présents |
|---|---|---|
| Une seule machine (démo) | `docker compose up` : broker, poste, IA, ROS 2 | tous (générés par `setup.py`) |
| VM Ubuntu (ONA) | ROS 2, bridge, visualisation, Foxglove Bridge | paquet ONA : certificat client `ona_bridge`, clé privée ONA, clé publique du poste |
| PC du poste de commandement | Mosquitto, NestJS + dashboard, IA | tout le reste |
| Navigateur / tablette | dashboard (`https://<PC>:3001`) | aucun (session dans l'onglet) |
| PC de débogage | Foxglove | certificat de l'autorité |
