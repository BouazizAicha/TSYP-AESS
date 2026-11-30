# Sécurité du poste de commandement

En phase 1, le broker acceptait les connexions anonymes et rien n'était chiffré ni signé.
Principe de la phase 2 : **défense en profondeur**. Chaque couche se protège seule, sans supposer que la précédente a tenu.
Les mesures ci-dessous sont en place et vérifiées automatiquement par `python3 scripts/security_check.py` (15 tests, 16 avec `--lockout`).

## Menaces et contre-mesures

| Menace | Contre-mesure | Où | Vérifié par |
|---|---|---|---|
| Écoute du lien ONA ↔ poste de commandement | TLS 1.2+ sur MQTT (port 8883) | Mosquitto | connexion TLS obligatoire |
| Machine inconnue qui se connecte au broker | TLS mutuel : certificat client signé par notre autorité + mot de passe par composant | Mosquitto | tests 1.2 à 1.4 |
| Composant compromis qui publie hors de son rôle | Droits par topic (ACL), moindre privilège : l'ONA écrit l'état du terrain et lit les commandes ; le serveur lit tout et n'écrit que des commandes ; l'IA lit cibles et balises | `broker/acl` | test 2.1 |
| Fausse cible ou faux battement de cœur injecté | Signature Ed25519 de chaque message de l'ONA, vérifiée par le serveur et l'IA | `pycommon/signing.py`, `backend/src/signing.ts` | tests 3.3, 3.4 |
| Message modifié en route | La signature couvre tout le contenu | idem | test 3.7 |
| Rejeu d'un vieux message | Fenêtre de 10 minutes + nonce unique mémorisé | idem | tests 3.5, 3.6 |
| **Fausse mission envoyée à l'Executor** | Commandes (`cmd/#`) signées par le poste de commandement ; le bridge rejette toute commande non signée ou mal signée avant qu'elle n'atteigne ROS 2 | `ros2/ros_mqtt_bridge.py` | tests 4.1, 4.2 |
| Message malformé ou trop volumineux | Validation stricte (schémas zod), 256 Ko max (broker et serveur) | `backend/src/schemas.ts` | journalisé « format invalide » |
| Vol de mot de passe du dashboard | Hash scrypt, comparaison en temps constant, blocage après 5 échecs | `backend/src/auth.ts` | test 5.2 |
| Session volée ou oubliée | Jeton JWT signé (HS256), durée limitée, révoqué à la déconnexion, WebSocket fermés | `backend/src/auth.ts` | test 5.1 |
| Observateur qui envoie une mission | Rôles opérateur / observateur vérifiés à chaque action WebSocket | `WsRoleGuard` | refus journalisé |
| Abus du dashboard (rafale d'actions) | 10 actions max par 10 secondes et par session | `WsRoleGuard` | refus journalisé |
| Écoute entre navigateur et serveur | HTTPS et WebSocket chiffré (WSS) | `backend/src/main.ts` | — |
| Injection dans le navigateur | En-têtes Helmet (CSP, anti-clickjacking), CORS restreint, aucun HTML injecté depuis les données | `backend/src/main.ts` | — |
| Effacement de traces | Journal d'audit chaîné (SHA-256 de la ligne précédente) | `logs/audit.jsonl` | `scripts/verify_audit.py` |
| Fuite de secrets via GitHub | Secrets générés localement, exclus par `.gitignore`, `.env.example` sans valeur | `scripts/setup.py` | — |
| Foxglove utilisé pour agir sur les robots (en phase 1 : publication et services ouverts) | Foxglove Bridge en lecture seule, TLS, liste blanche de topics | `ros2/foxglove_bridge.yaml`, `ros2/launch/ona_stack.launch.py` | — |
| Dépendance vulnérable | `npm audit` : 0 vulnérabilité (zod 4, postcss forcé en 8.5.34) | `package.json` | `npm audit --omit=dev` |

## Pourquoi Ed25519 et pas seulement TLS

TLS protège le tuyau, la signature protège le message. Un message signé reste vérifiable même s'il a été
gardé pendant une coupure, relayé par plusieurs machines ou rejoué plus tard. Chaque côté ne détient que la
**clé publique** de l'autre : le poste de commandement ne peut pas fabriquer de fausses données ONA, et l'ONA ne
peut pas fabriquer de missions. Ed25519 est rapide et ses signatures font 64 octets, ce qui convient à un lien lent.

Pour les beacons eux-mêmes (côté robots, hors de notre track), le même principe peut s'appliquer avec un
algorithme léger comme Ascon (NIST SP 800-232, 2025), conçu pour les petits microcontrôleurs.

## Fichiers secrets (jamais commités)

| Fichier | Contenu | Machine |
|---|---|---|
| `.env` | mots de passe MQTT, secret JWT, chemins des clés | poste de commandement (et version réduite sur l'ONA) |
| `secrets/ca.key` | clé de l'autorité de certification | à garder hors ligne après la génération |
| `secrets/keys/ona_signing.pem` | clé privée de signature de l'ONA | ONA uniquement |
| `secrets/keys/cp_signing.pem` | clé privée de signature des missions | poste de commandement uniquement |
| `broker/certs/clients/*.key` | clés des certificats clients | chaque composant |
| `secrets/dashboard-credentials.txt` | mots de passe du dashboard | à transmettre puis supprimer |

`python3 scripts/setup.py --export-ona ona-bundle` prépare le paquet minimal pour la machine de l'ONA (sans les
secrets du poste de commandement).

## Vérifier

```bash
python3 scripts/security_check.py            # 15 tests (16 avec --lockout, qui bloque localhost 5 min)
python3 scripts/verify_audit.py              # intégrité du journal d'audit
python3 -m unittest discover -s tests        # tests des signatures
(cd backend && npm audit --omit=dev) ; (cd frontend && npm audit --omit=dev)
```

## Limites connues

- Les certificats sont auto-signés (autorité locale) : importez `broker/certs/ca.crt` dans les navigateurs et dans Foxglove.
- La dernière ligne du journal d'audit n'est protégée que si l'on note son empreinte (affichée par `verify_audit.py`).
- SROS 2 (chiffrement DDS entre nœuds ROS 2 sur la VM) n'est pas activé : le trafic ROS 2 reste local à la machine de l'ONA.
  Pour l'activer : `ros2 security create_keystore`, `ros2 security create_enclave` pour chaque nœud, puis
  `ROS_SECURITY_ENABLE=true`, `ROS_SECURITY_STRATEGY=Enforce`.
- Deux comptes dashboard fixes, définis dans `.env` ; pas d'interface de gestion des utilisateurs.
