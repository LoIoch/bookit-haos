# Validation de Bookit Auto 0.8.0

Date : 10 décembre 2026. **Candidate expérimentale : vérifications hors ligne réussies, déploiement HAOS et dépendances cibles non certifiés.** Aucune réservation, aucun check-in ni requête au service Bookit réel n’a été déclenché. Les tests utilisent des simulations, des fichiers temporaires et, pour HTTP, une boucle locale.

## Résultats effectivement obtenus

| Vérification | État initial 0.7.5 | État final 0.8.0 |
|---|---|---|
| `python -m pytest -q` depuis `bookit_auto/core` | 104 réussis, 19 sous-tests | 119 réussis, 24 sous-tests |
| `python -m unittest discover -q` | — | 119 tests, OK |
| Compilation Python `compileall` | — | OK |
| YAML manifeste, traduction, dépôt et CI | — | OK (lecture YAML) |
| Concordance version manifeste / Python / Dockerfile ; clés options / schema | — | OK |
| Interface Chromium locale, données fictives | — | 1440px clair, 390px sombre, 320px clair ; pas de débordement horizontal constaté, navigation, formulaires et historique repliable vérifiés sur la refonte |
| CI GitHub, audit pip-audit, build Docker, HAOS réel | — | Non exécutés |
| SSO, protocole Bookit, GPS et IMAP réels | — | Non exécutés |

Python local 3.13.5 ; versions réellement utilisées : Requests 2.32.5, BeautifulSoup 4.14.3, cryptography 46.0.4, tzdata 2026.2, websocket-client 1.9.0. Les pins finaux Requests 2.34.2 et cryptography 51.0.1 n’ont pas pu être installés (index réseau de paquets indisponible dans cet environnement). Python 3.12 et Docker absents. Les résultats ne prouvent donc pas le comportement de la nouvelle image. Le workflow CI ajouté doit vérifier les deux versions de Python, les nouveaux pins et l’audit des dépendances ; il n’a pas été exécuté sur GitHub.

## Couverture ajoutée

Les 104 tests historiques sont conservés sans modification. Les 15 nouveaux tests dans `core/test_reliability_080.py` protègent :

- la libération de la priorité après revendication d’une ouverture ; le blocage par une réservation existante ; la sélection effective du check-in par la boucle ;
- la revendication concurrente (12 threads), les permissions privées, l’échec de synchronisation disque avant POST, le lien symbolique cassé et la visibilité d’une garde invalide ;
- une réponse checkout perdue et l’absence de rejeu après redémarrage simulé ; un code illisible qui ne doit pas masquer la réservation ;
- une configuration non valide, la mise en attente d’IMAP et le non-écrasement d’un code existant ;
- les minutes réelles et l’heure locale ambiguë au changement d’heure ; l’intervalle réellement sélectionné dans le dashboard ;
- le câblage des callbacks de démarrage et le HTTP local effectif avec simulation du pair Ingress, CSRF et callback.

Les tests ne simulent pas une coupure électrique matérielle ni le stockage HAOS réel. Le scénario de coupure réseau vérifie l’état local et la non-répétition, pas l’existence de la réservation externe. Le contrôle Chromium porte sur la présentation et la navigation avec données fictives, pas un navigateur dans HAOS Ingress ; ce n’est pas un test de bout en bout avec Bookit.

## Reproduction

Depuis la racine du dépôt, dans un environnement virtuel Python 3.12 ou 3.13 :

```sh
python -m pip install -r bookit_auto/requirements.txt
python -m pip check
python -m compileall -q bookit_auto/core
cd bookit_auto/core
python -m unittest discover -v
# Alternative : installer pytest, puis python -m pytest -q
```

La configuration GitHub Actions effectue également une lecture YAML et un contrôle de cohérence des versions et des options. L’analyse des vulnérabilités des dépendances est un job séparé. Les tests locaux ne nécessitent pas d’identifiants. Ne pas utiliser de données ou de cookies personnels dans les fixtures.

## Contrôles sur une installation réelle (restant à faire)

1. Exécuter CI, vérifier les avis de sécurité, construire l’image 0.8.0 et vérifier le démarrage sans erreur en `idle`. Ne pas démarrer en mode automatique avant ces contrôles.
2. Sauvegarder 0.7.5 et ses gardes, vérifier options, permissions, historique et absence de données perdues après mise à jour en suivant [MIGRATION.md](MIGRATION.md).
3. Vérifier l’Ingress depuis HA, le menu mobile/desktop, les rapports et les protections de formulaire ; confirmer qu’aucun accès direct au port n’est exposé.
4. Vérifier le traceur HA, les attributs de fraîcheur et le comportement de simulation du check-in sans soumission ; vérifier l’autorisation du mode fixe au regard des règles de présence.
5. Tester un événement IMAP synthétique avec une réservation fictive, puis la reconnexion WebSocket, sans utiliser de vrai code. Vérifier le comportement en `idle`, après redémarrage et sous saturation de la file.
6. Sur un environnement de test autorisé, simuler les sessions expirées, une perte de réponse après soumission, le redémarrage et le retour arrière, sans supprimer une garde avant réconciliation. Aucun POST réel ne doit être réalisé pour ces tests.
7. Une réservation ou un check-in réel relève d’une décision distincte de l’utilisateur, après vérification des règles et des conditions effectives. La candidate n’est pas déclarée prête pour un déploiement automatique sans ces contrôles.

## Relecture finale et limites

La nouvelle file IMAP reste volatile ; les demandes HTTP externes sont encore synchrones et peuvent retarder une autre échéance ; le verrou par date reste volontairement conservateur ; aucun mécanisme n’établit de manière indépendante si une réservation incertaine existe réellement. La refonte n’ajoute ni nouvelle API de réservation ni méthode de contournement. Les modes, formats et clés publiques restent compatibles, mais une restauration ancienne peut perdre des gardes : ne jamais écraser l’état récent sans réconciliation. Les conclusions et les pistes d’évolution sont détaillées dans [AUDIT.md](AUDIT.md) et [ROADMAP.md](ROADMAP.md).
