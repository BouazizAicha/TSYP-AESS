# The Living Map · Poste de commandement et ONA

TSYP14 · IEEE RAS × IEEE AESS Tunisia · Environnement : **Urban Search & Rescue**

Dans un bâtiment effondré, la radio ne passe pas. Les **Writers** explorent, détectent un feu ou un blessé et
déposent des **balises RFID** au sol. L'**ONA** (Outside Network Area), à l'entrée, récupère ces données quand un
Writer passe près d'un relais, les traduit en GPS et les transmet au **poste de commandement**. L'**Executor** entre
ensuite sans aucune radio et se guide avec les balises. Si un robot est détruit, ses balises restent :
**le robot meurt, la mémoire survit.**

Ce dépôt contient tout le système : la simulation des robots (`living_map_ws/`, Gazebo), le pont ROS 2 → MQTT
de l'ONA, le broker, le serveur et le **dashboard du poste de commandement**.

![Dashboard du poste de commandement](docs/img/dashboard-phase2.png)

## Le poste de commandement en bref

| Fonction | Détail |
|---|---|
| Carte construite en direct | aucun plan fourni à l'avance : la carte se dessine avec les **scans LiDAR** des robots, par morceaux, à chaque passage près d'un relais (zéro radio dans la zone) ; position GPS calée sur l'origine envoyée par l'ONA |
| Cibles et balises | feu, blessé, danger ; **ellipse d'incertitude** et confiance qui vieillissent avec le temps (calcul de l'ONA, le même que reçoit l'Executor) ; traces des balises RFID de chaque Writer |
| IA explicable | classe les cibles (0 à 100) ; **Pourquoi ?** montre en une seconde ce qui fait monter ou baisser chaque cible ; elle aide à comprendre, elle ne commande rien |
| Mission (lecture seule) | **les robots décident seuls** : le poste affiche le briefing que l'ONA a remis à l'Executor et suit la mission (briefing reçu → en mission, zone sans radio → revenu à l'entrée) |
| Robots | position au dernier contact radio ; « hors de portée » entre deux relais (normal), « sans contact » après 2 min |
| Données enregistrées | chaque message reçu est sauvegardé (`logs/missions/`), téléchargeable depuis l'onglet Journal ; la carte survit à un redémarrage ; bouton **Réinitialiser** |
| Sécurité | TLS mutuel, signatures Ed25519 de bout en bout, anti-rejeu, JWT avec rôles (opérateur / observateur), journal d'audit chaîné ; le poste n'envoie **aucun ordre** aux robots |

Correspondance point par point avec le cahier des charges : **[docs/CONFORMITE.md](docs/CONFORMITE.md)**.

---

## Faire tourner la démo complète (Windows + VM Ubuntu)

Le **poste de commandement** tourne sur Windows (Docker). Les **robots** (Gazebo) et l'**ONA** (ROS 2) tournent sur
la VM Ubuntu. Les deux communiquent par une connexion chiffrée.

### Prérequis

| Machine | À installer |
|---|---|
| Windows | **Docker Desktop**, **Git** |
| VM | **Ubuntu 22.04**, **ROS 2 Humble**, **Git** ; réseau de la VM en NAT (VMware) ou « Réseau privé hôte » |

### Première fois seulement

**1. Windows : récupérer le projet et lancer le poste**
```bat
git clone https://github.com/BouazizAicha/TSYP-AESS.git
```
Dans le dossier `TSYP-AESS`, double-clic sur **`DEMARRER-AVEC-VM.bat`**. Il crée les certificats et les mots de
passe, demande une fois de faire confiance au certificat (cliquez **Oui**), puis affiche les identifiants du
dashboard. Attendez la ligne **« Maintenant, sur la VM Ubuntu… »**.

**2. Windows : ouvrir le pare-feu pour la VM**

Menu Démarrer → clic droit sur « Invite de commandes » → **Exécuter en tant qu'administrateur**, puis :
```bat
netsh advfirewall firewall add rule name="Living Map (VM)" dir=in action=allow protocol=TCP localport=8883,8099,8765 remoteip=localsubnet profile=any
```
Seules les machines du réseau local (dont la VM) peuvent se connecter ; le broker reste protégé par certificat et mot de passe.

**3. VM : récupérer le projet**
```bash
git clone https://github.com/BouazizAicha/TSYP-AESS.git
cd TSYP-AESS
```
(Si le code est sur une autre branche que `main` : `git checkout <nom de la branche>`.)

**4. VM : trouver l'adresse du PC**
```bash
hostname -I
```
L'adresse du PC est la même avec **`.1`** à la fin (exemple : VM en `192.168.190.128` → PC en `192.168.190.1`).
La fenêtre de `DEMARRER-AVEC-VM.bat` affiche aussi les adresses du PC.

**5. VM : premier lancement**
```bash
bash DEMARRER-VM.sh 192.168.190.1 --gazebo
```
- Le script demande un **code** : sur Windows, double-clic sur **`PREPARER-VM.bat`** et tapez le code affiché.
  La VM récupère ainsi les clés de chiffrement directement auprès du PC (elles ne passent jamais par GitHub).
- Il installe ensuite Gazebo et compile la simulation : **5 à 15 minutes**, le mot de passe de la VM est demandé.

### À chaque démo

1. **Windows** : Docker Desktop ouvert, double-clic sur **`DEMARRER-AVEC-VM.bat`**, attendre « Maintenant, sur la VM Ubuntu… ».
2. **VM** :
   ```bash
   cd ~/TSYP-AESS
   bash DEMARRER-VM.sh 192.168.190.1 --gazebo
   ```
   RViz s'ouvre et montre les robots. Pour voir aussi la fenêtre 3D de Gazebo : `--gazebo-gui` (plus lourd).
3. **Dashboard** : https://localhost:3001 dans Chrome ou Edge, identifiants dans `secrets\dashboard-credentials.txt`.
   Cliquez sur **Réinitialiser** pour partir d'une carte vide.
4. **Regarder la mission** : les Writers explorent, la carte se dessine à chaque passage près d'un relais, le feu et
   le blessé apparaissent ; l'Executor reçoit son briefing de l'ONA et part seul (onglet **Mission**).

**Arrêter** : `Ctrl+C` dans le terminal de la VM, puis **`ARRETER.bat`** sur Windows.

**Mettre à jour** : Windows `git pull` puis `DEMARRER-AVEC-VM.bat` ; VM `git pull` puis
`cd living_map_ws && colcon build --symlink-install && cd ..`.

### Foxglove (débogage)

Foxglove → *Open connection* → *Foxglove WebSocket* → `wss://<IP de la VM>:8765` (adresse affichée par
`DEMARRER-VM.sh`), puis importez les layouts du dossier `foxglove/`. Si Foxglove voit les données mais pas le
dashboard, le problème est entre le pont et le poste ; s'il ne les voit pas non plus, il est côté ROS 2.
Voir [docs/FOXGLOVE.md](docs/FOXGLOVE.md).

### Si quelque chose ne marche pas

| Symptôme | Cause probable | Que faire |
|---|---|---|
| VM : « Poste de commandement introuvable » | `DEMARRER-AVEC-VM.bat` pas terminé, ou pare-feu | attendre « Maintenant, sur la VM… » ; refaire l'étape 2 ; donner l'adresse à la main (`bash DEMARRER-VM.sh <IP du PC> --gazebo`) |
| VM : « Code refusé » | code mal recopié ou expiré (15 min) | relancer `PREPARER-VM.bat` et retaper le nouveau code |
| VM : « Il manque .env » | clés pas encore récupérées | relancer `bash DEMARRER-VM.sh …` : il redemande le code |
| Dashboard : « Lien en attente », carte vide | la VM n'envoie rien | regarder le terminal de la VM ; Gazebo : `logs/gazebo.txt` |
| Dashboard : « IA indisponible » | service IA arrêté | relancer `DEMARRER-AVEC-VM.bat` |
| Avertissement de certificat dans le navigateur | certificat pas installé | relancer `DEMARRER-AVEC-VM.bat` et cliquer **Oui** |
| Windows : la fenêtre noire bloque | elle est en pause (texte sélectionné) | cliquer dedans et appuyer sur Entrée |

En cas d'échec au démarrage, `diagnostic.txt` et `logs\demarrage.txt` décrivent l'état de tous les services.

---

## Autres façons de lancer

| Fichier (Windows) | Ce qu'il fait |
|---|---|
| **`DEMARRER.bat`** | poste + simulation légère, **sans VM ni ROS** : le plus rapide pour montrer le dashboard (2 min) |
| **`DEMARRER-AVEC-ROS.bat`** | poste + ROS 2 dans Docker (simulateurs de la phase 1, Foxglove) |
| **`DEMARRER-AVEC-VM.bat`** | poste seul, les données viennent de la VM (démo complète ci-dessus) |
| **`ARRETER.bat`** | arrête tout |

Sur la VM : `bash DEMARRER-VM.sh <IP>` sans `--gazebo` lance les simulateurs simples de la phase 1 ;
`--reels` n'en lance aucun (vrais robots : chaque Writer publie `/<nom>/scan` et `/<nom>/odom`).

## Réglages pour le jour J

- **GPS de l'entrée** : `living_map_ws/src/living_map/config/mission.yaml` → `origin_lat`, `origin_lon` (vraies
  coordonnées de la salle). Le poste les reçoit de l'ONA et cale la carte dessus.
- **Relais** : `strong_nodes` dans le même fichier ; pour le pont, variable `STRONG_NODES` si elles diffèrent.

## Tests

```bash
python3 -m pytest -q ros2/tests              # pont ROS 2 : conversion, carte LiDAR, règle zéro radio
python3 -m unittest discover -s ai           # IA explicable
python3 -m unittest discover -s tests        # signatures
python3 scripts/security_check.py            # 15 attaques tentées sur la chaîne en marche, toutes doivent échouer
python3 scripts/verify_audit.py              # intégrité du journal d'audit
```

## Documentation

| Document | Contenu |
|---|---|
| [docs/CONFORMITE.md](docs/CONFORMITE.md) | chaque exigence du challenge et du barème, et où on y répond |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | composants, flux, déploiement |
| [docs/ona-contract.md](docs/ona-contract.md) | contrat ROS 2 / MQTT : cibles, carte LiDAR, briefing, enveloppe signée |
| [docs/IA-EXPLICABLE.md](docs/IA-EXPLICABLE.md) | rôle de l'IA, bouton « Pourquoi ? », principes NIST |
| [docs/SECURITE.md](docs/SECURITE.md) | menaces et contre-mesures |
| [docs/FOXGLOVE.md](docs/FOXGLOVE.md) | Foxglove sécurisé, layouts, diagnostic |
| [docs/kill-demo-script.md](docs/kill-demo-script.md) | script de la démonstration « Kill » |
| [living_map_ws/README.md](living_map_ws/README.md) | simulation des robots (scénario, lancement seul) |

## Structure

```
living_map_ws/  simulation des robots (ROS 2, Gazebo) : Writers, Executor, sol RFID, ONA (ona_gateway)
ros2/           pont ROS 2 -> MQTT sécurisé (carte LiDAR, règle zéro radio), simulateurs phase 1, Foxglove
backend/        serveur NestJS du poste de commandement
dashboard/      dashboard Next.js
ai/             IA explicable + service MQTT + tests
pycommon/       .env, client MQTT sécurisé, signatures
config/         seuils, poids de l'IA, site (origine GPS)
mock/           ONA simulée sans ROS (DEMARRER.bat)
integration/    installation de la simulation sur la VM
scripts/        secrets, démarrage, appairage de la VM, tests de sécurité
foxglove/       layouts Foxglove
docs/           documentation
```

## Limites connues

- Testé de bout en bout avec la simulation Gazebo ; sur les robots physiques, chaque Writer doit publier son LiDAR
  (`/<nom>/scan`) et sa pose (`/<nom>/odom`) dans le repère de l'ONA.
- SROS 2 n'est pas activé : le trafic ROS 2 reste local à la machine de l'ONA.
