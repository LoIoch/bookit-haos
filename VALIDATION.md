## Correctif 1.0.0-beta.2

- Suite locale hors ligne : 144 tests, incluant la sauvegarde UI, le contrôle du périmètre et le déclenchement multi-compte du mode fixe avec soumission simulée unique. Aucun appel de check-in réel. Installation HAOS non vérifiée.

# Validation — 1.0.0-beta.1

## Résultats réellement obtenus

- Base 0.8.0 : 119 tests `unittest` réussis avant refactorisation.
- Version bêta : 141 tests réussis, dont 22 nouveaux tests. Dernière exécution locale : 3,883 s (Python 3.13).
- Compilation Python (`compileall`) : réussie.
- YAML HAOS : ensemble des clés `options`/`schema` identique, version cohérente entre `config.yaml`, `Dockerfile` et `haos.py` ; fichiers de traduction et dépôt analysables.
- Archive des captures : ZIP valide et 7/7 empreintes SHA-256 conformes.
- Tests HTTP réels sur serveur local : chargement Ingress simulé, refus d'un CSRF invalide, POST d'ajout de compte et vérification dans SQLite.
- Chromium : rendu des 6 pages à 320, 390 et 1440 px, sans débordement horizontal constaté ; saisie d'un champ vérifiée. Le navigateur de cet environnement bloque la navigation HTTP locale (`ERR_BLOCKED_BY_ADMINISTRATOR`) : les captures ont été produites en lui passant le HTML réellement servi via `requests`, sans navigation ni soumission dans Chromium. Les POST HTTP ont été testés séparément avec `requests`.
- Concurrence : deux processus réellement simultanés, barrière de synchronisation, PID distincts et état global `app.IDS` isolé. Tests de priorité locale, alternatives, exclusion, gardes après échec.
- Import : tests de routage, déduplication persistante, sujets, confirmation d'un état incertain, annulation et refus de bibliothèque incohérente. Aucun message réel envoyé ou transféré.
- Présence : test GPS fictif dans une autre zone, rejet hors zone et refus du mode fixe par le nouveau travailleur.
- MQTT : structure des annonces et absence de secrets testées hors ligne ; broker non utilisé.
- Disponibilité : requêtes simulées vers les seules pages de place et grille, sans préparation du panier.

## Benchmark local synthétique

Chaque tâche simule 200 ms d'attente (aucun HTTP). Pool de quatre processus déjà démarrés ; les temps de lancement à froid sont exclus. Résultats dans `BENCHMARK.csv`, script `tools/benchmark.py`.

| Tâches | Séquentiel (s) | Concurrent (s) | Accélération |
|---:|---:|---:|---:|
| 1 | 0,200 | 0,201 | 1,00× |
| 2 | 0,400 | 0,201 | 1,99× |
| 5 | 1,001 | 0,402 | 2,49× |
| 10 | 2,002 | 0,603 | 3,32× |
| 20 | 4,003 | 1,004 | 3,99× |

Ces chiffres montrent la concurrence bornée des attentes, pas une accélération réelle du serveur Bookit. Ils ne mesurent ni RAM/CPU du PC HAOS, ni la latence SSO, ni les écritures sur disque externe. L'interface limite la configuration à 12 comptes, indépendamment de ce benchmark.

## Non vérifié dans cet environnement

- Installation Docker/HAOS, Supervisor, Ingress réel, permissions et démarrage sur le matériel cible.
- Installation des versions épinglées des dépendances : tests effectués avec Requests 2.32.5, Cryptography 46.0.4, BeautifulSoup 4.14.3 et websocket-client 1.9.0, déjà disponibles. Le Dockerfile conserve Python 3.12 et les dépendances cibles de la 0.8.0. CI GitHub non exécutée ici.
- SSO, réservation, consultation de disponibilité, check-in réels ; aucun appel de réservation/check-in/check-out/annulation n'a été exécuté pendant la validation.
- Boîte centrale de l'utilisateur, format de l'en-tête d'alias et rendu effectif du template Jinja dans Home Assistant ; le template fourni est un exemple à adapter et vérifier. La récupération des messages émis lorsque le WebSocket est déconnecté n'est pas implémentée.
- MQTT Discovery sur un broker réel, publication via API Supervisor et comportement de récupération après redémarrage.
- Données d'autres bibliothèques et check-in sur place ; plans cliquables non implémentés. Les captures n'ont pas établi le contrat de réponse métier du check-out ni le parcours d'annulation complet.

## Contrôle recommandé avant activation

Installer en pause, vérifier les comptes et les journaux hérités, tester les trois types d'e-mail avec chaque alias, vérifier les capteurs MQTT, valider la présence réelle, effectuer une réservation réellement souhaitée par un seul titulaire via le mode planifié. Puis activer les autres comptes progressivement. En cas d'état incertain, vérifier Bookit et ne pas supprimer un verrou de soumission. Voir `MIGRATION.md`.
