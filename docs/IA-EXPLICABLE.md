# IA explicable : pourquoi le bouton « Pourquoi ? »

## Le problème

Dans un système de commandement critique, une IA qui dit seulement « Allez vers la cible B » sans justification crée deux modes de défaillance :

- **Confiance aveugle** : l'opérateur suit une mauvaise recommandation, par exemple causée par une donnée périmée.
- **Défiance totale** : l'opérateur ignore l'IA et refait tous les calculs à la main.

Dans les deux cas, l'IA n'apporte rien. Notre IA (règles explicables, `ai/scoring.py`) propose toujours un classement **avec ses raisons**, et c'est l'opérateur qui décide.

## Ce que ça apporte à l'opérateur

### 1. Vérifier plus vite

Sans explication, l'opérateur doit croiser à la main les horodatages, les pourcentages de confiance et les distances aux dangers sur plusieurs points de la carte.

Avec le dashboard :

- chaque fiche affiche directement l'essentiel, par exemple : *« Victime détectée · confiance 94 % · il y a 8 s »* ;
- un clic sur **Pourquoi ?** montre ce qui fait monter et baisser la cible, en mots simples, avec les points de chaque facteur.

Nous le mesurons pendant le test avec 5 utilisateurs : temps pour choisir la première cible, avec et sans le classement de l'IA.

### 2. Rattraper les cas que les règles n'ont pas prévus

L'opérateur voit pourquoi une cible a été pénalisée ou remontée, par exemple : *« Classée #3 surtout à cause de l'âge de l'info (3 min) »*.

Un humain qui sait que le lien satellite vient de couper peut alors apporter le contexte qui manque à l'algorithme. Le panneau le lui signale (encadré **« Ce que l'IA ne sait pas »**) quand :

- le lien ONA est coupé ou dégradé depuis assez longtemps pour expliquer l'âge de l'information ;
- le Writer est perdu, donc personne ne peut rafraîchir l'information.

L'opérateur peut alors **passer outre** en un clic (**Passer en tête de la mission**). La mission modifiée est marquée « ajout opérateur » et le plan envoyé est enregistré comme « modifié » dans le journal d'audit.

## Comment c'est garanti

| Principe NIST IR 8312 | Dans notre dashboard |
|---|---|
| Explication | Chaque score est accompagné de ses facteurs (bouton « Pourquoi ? »). |
| Compréhensible | Phrases simples (« Information vieille de 3 min : la situation a pu changer »), pas de jargon. |
| Exactitude de l'explication | Le score **est** la somme des lignes affichées (« Détail du calcul »). Les phrases ne font que reformuler ces lignes. |
| Une seule vérité | La confiance, l'incertitude et le statut RESCOUT viennent du Staleness Engine de l'ONA : l'IA, l'opérateur et l'Executor voient les mêmes valeurs. |
| Limites connues | Incohérences, détections peu sûres et données trop anciennes sont affichées comme « Limite » ou « Incohérence ». |

Contrôle humain : une cible que l'ONA juge trop vieille (RESCOUT) n'est jamais proposée par l'IA, mais l'opérateur peut l'ajouter en connaissance de cause ; elle part alors comme active. L'IA propose l'ordre de la mission, l'opérateur le garde, le modifie ou le remet à zéro (« Revenir à l'IA ») avant l'envoi.
