# Audit technique — Bookit Auto 0.7.5 → 0.8.0

Date : 10 décembre 2026. Référence : `2136aabb0ef0684666c84e1aa0b8d753792e67c1`. Le contenu de l’archive source et du bundle Git (11 commits initiaux) est identique hors métadonnées Git. La version initiale passe 104 tests (19 sous-tests pytest). Analyse statique, historique ciblé, documentation officielle et tests locaux ; aucun accès au compte réel, à HAOS ou à Bookit.

## Référence fonctionnelle à préserver

| Fonction | Référence observée dans le code 0.7.5 | Choix 0.8.0 |
|---|---|---|
| Installation | Application HAOS autonome, Supervisor, Ingress, options YAML, `/data/bookit` | Même application, slug, options, port et stockage |
| Réservation | Ouverture J+4 à 21 h Europe/Brussels, profils par jour, jobs ponctuels et alternatives ordonnées | Conservé ; correction de la priorité après revendication |
| Authentification | SSO myULiège puis LibAuth, sessions/cookies, réauthentification bornée, vérifications des destinations | Conservé ; environnement proxy/netrc non hérité |
| Soumission | Garde persistante par date avant POST ; confirmation stricte ; aucun rejeu aveugle après perte de réponse | Conservé et renforcé côté stockage |
| Diagnostic | Simulation et parcours de diagnostic sans confirmation finale ; un panier peut temporairement réserver une place | Conservé ; ne pas assimiler à un test purement passif |
| Check-in | Réservation confirmée, code, CHU, fenêtre -10/+30 min, localisation HA ou mode fixe explicitement configuré | Conservé ; calcul UTC, heures ambiguës refusées, distinction présence/diagnostic |
| Import de code | Événements `imap_content` via WebSocket HA, rapprochement date/heure/place ; saisie manuelle | Même rapprochement ; file mémoire bornée et publication coordonnée |
| Interface | Ingress privé, formulaires POST avec CSRF, historique, rapports, actions manuelles | Réorganisation, états explicites, affichage mobile, mêmes routes |

## Architecture et parcours

`config.yaml` et le Dockerfile installent l’application ; `haos.py` valide les options, prépare le stockage et démarre les workers HTTP, planification et IMAP. Le serveur `report_web.py` assemble l’interface à partir des états persistants ; les formulaires déclenchent des callbacks, sans dupliquer la logique métier. `scheduling.py`/`job_plan.py` déterminent les échéances. `reservation.py` orchestre la réservation, `university_auth.py` et le client LibAuth réalisent les échanges externes. `booking_history.py` rapproche les réservations et codes ; `checkin.py` applique les conditions de présence et d’éligibilité. `mail_import.py` utilise HA WebSocket et les événements IMAP. Les options persistent côté Supervisor ; les fichiers d’état restent dans le volume privé. Les options prennent effet au redémarrage, pas par édition concurrente depuis le frontend.

L’architecture cible conserve ces frontières, ajoute `configuration.py` pour la validation et `persistence.py` pour les primitives de publication. Les interfaces de communication externes et règles métier sont conservées. Pas de nouvelle base de données, framework web, frontend compilé ou dépendance supplémentaire en production.

## Historique : enseignements

| Commit | Enseignement retenu |
|---|---|
| `66509ef` | Correction de l’ouverture : attention aux dates limites |
| `aca7e42` | Préauthentification et tentatives bornées : éviter les boucles et le temps perdu |
| `e0b7d2e` | Résolution conservatrice des places : ne pas substituer une place au hasard |
| `24d1379` | Nettoyage des mécanismes anciens |
| `791d50c` | Élargissement du HTTP et du check-in : préserver les contrôles d’éligibilité |
| `6ee266c` | Mode localisation fixe : choix utilisateur existant, non preuve de présence |
| `c4fbc71`, `2136aab` | Ajout IMAP puis correction de casse : conserver le rapprochement strict |

L’accumulation de correctifs n’est pas à elle seule une raison de supprimer une protection. Les gardes avant POST, l’arrêt sur réponse ambiguë, le contrôle d’identité de la place et la fenêtre de check-in sont des invariants, non du code mort. L’ancien helper local de credentials lié à DPAPI appartient à l’historique, pas au runtime actuel.

## Constats et traitements

| Gravité | Constat initial / risque | Traitement ou risque résiduel |
|---|---|---|
| Haute | Une ouverture récurrente déjà revendiquée restait active ; la boucle la sélectionnait à répétition et repoussait le check-in | Filtrage par état durable ; test de la boucle réelle après revendication |
| Haute | Écritures directes, plusieurs méthodes de publication ; risque de fichier tronqué, fuite de permissions et course de revendication | Temporaire privé, synchronisation fichier/répertoire, publication exclusive pour les gardes ; aucun POST si la garde ne peut pas être rendue durable |
| Haute | Une perte de réponse distante ne prouve pas l’échec | Garde existante maintenue ; état non confirmé ; test coupure après checkout. Réconciliation officielle non disponible |
| Haute | Résultat ambigu ou annulation externe ; garde indexée par date et non compte | Pas de libération/rejeu automatique ; migration prudente ; changement de compte nécessite contrôle manuel |
| Moyenne | IMAP reçu pendant une opération réelle : événement potentiellement perdu ; écritures manuelles et automatiques concurrentes | File en mémoire 50 éléments maximum, trois traités par passage ; même verrou d’opération pour publication. Pas de reprise après arrêt, ni rattrapage de la boîte |
| Moyenne | Heure civile ambiguë, calcul local autour de l’heure d’été | Temps écoulé en UTC ; heures locales ambiguës/inexistantes refusées pour check-in ; tests DST |
| Moyenne | Configuration incorrecte, erreurs silencieuses de stockage, verrous illisibles | Validation plus stricte, erreurs journalisées, garde invalide visible et bloquante |
| Moyenne | Le GPS HA `last_updated` ne prouve pas nécessairement la fraîcheur d’un fix ; mode fixe ne prouve aucune présence | UI indique la date du diagnostic, distinction explicite dans la documentation ; politique de présence à vérifier avant activation |
| Moyenne | Client SSO pouvait hériter proxies/netrc de l’environnement | `trust_env=False` ; TLS inchangé. Les déploiements nécessitant un proxy d’entreprise devront valider ce choix |
| Moyenne | Dépendances anciennes, absence de CI | Pins actualisés de manière ciblée ; CI et audit de dépendances ajoutés, mais pas exécutés ici avec les nouveaux pins |
| Moyenne | Documentation et UI divergeaient du check-in automatisé et de l’import IMAP réellement présents | README/DOCS corrigés, résumé et historique ordonné, diagnostic daté |
| Moyenne | Opérations réseau synchrones et délais par requête ; un job long peut toujours retarder le check-in | Sérialisation intentionnelle conservée ; délais globaux et politique de priorité reportés, pour ne pas interrompre un POST |
| Faible | Style HTML mélangé au serveur, validation des options et écritures dispersées | CSS isolé, validation et stockage mutualisés, temporaire SSO inutilisé supprimé |

## Sécurité et confidentialité

Les opérations HTTP restent privées via Ingress (filtrage du pair Supervisor, CSRF, formulaires POST et confirmations explicites). Le navigateur ne reçoit pas les identifiants SSO ni le jeton Supervisor ; aucun JS ajouté. Les liens restent relatifs, la politique de référent est restrictive et les rapports téléchargeables sont bornés et validés. Les nouveaux fichiers sensibles utilisent des droits privés ; les fichiers anciens ne sont pas chmod récursivement. Les sauvegardes peuvent contenir codes et cookies ; les diagnostics HA/Recorder et événements IMAP doivent être configurés en conséquence. La présence d’un sujet et d’un dossier attendus ne constitue pas une authentification cryptographique de l’expéditeur. Ne pas publier les rapports, données ou options privés.

Recherche ciblée dans tous les commits de signatures usuelles de clés privées, tokens GitHub, clés AWS et JWT : aucune correspondance trouvée. Ancien helper local inspecté ; aucun secret reproduit ici. Ce contrôle par expressions régulières ne prouve pas l’absence de secrets sous d’autres formes, et aucun scanner exhaustif ni audit dynamique de sécurité n’a été exécuté. Si un secret est découvert, le révoquer avant de nettoyer l’historique.

## Alternatives et choix technologiques

- **Application HAOS + Ingress (retenu)** : conserve isolation, cycle Supervisor, stockage et dépendances, avec API HA natives pour les informations et événements. Coût faible ; limite : pas d’entités HA dédiées aujourd’hui.
- **Intégration personnalisée/HACS** : entités, config flow, diagnostics natifs et automatisations plus intégrées, mais migration de stockage et du moteur, gestion asynchrone des appels bloquants, packaging et cycle Core. Risque élevé pour un gain immédiat modeste. Un pont d’entités en lecture seule serait moins intrusif.
- **Dashboard Lovelace seul** : intéressant après exposition d’états natifs, mais ne remplace ni moteur ni interface de contrôle protégée. L’interface HTML actuelle est légère, accessible via Ingress, sans chaîne de build.
- **SQLite** : transactions multi-enregistrements et requêtes plus riches, utiles si historique ou file durable croissent. Les fichiers actuels et gardes atomiques sont suffisants à ce stade ; une migration risquerait de perdre les preuves de soumission.
- **Async global** : potentiellement utile pour la latence et l’arrêt propre ; ne garantit pas l’idempotence. Écarté sans test HAOS et protocole distant. Pas de nouvelle concurrence des POST.

## Cibles et sources externes consultées

Cible d’intégration : HAOS avec Home Assistant Core 2026.12.1 comme version de référence documentaire (pas une version minimum testée) ; Python 3.12 en image, CI 3.12/3.13 ; architectures du manifeste conservées. Les versions antérieures n’ont pas été certifiées. API Supervisor/Ingress, REST et WebSocket restent celles documentées ; pas d’API expérimentale ajoutée. Pas d’API publique Bookit vérifiée qui permette de remplacer de façon sûre le protocole actuel.

- Home Assistant : [applications locales](https://developers.home-assistant.io/docs/apps/tutorial/), [Ingress](https://developers.home-assistant.io/docs/apps/presentation/), [communication](https://contributors.home-assistant.io/apps/guides/communication/), [REST](https://developers.home-assistant.io/docs/api/rest/), [WebSocket](https://developers.home-assistant.io/docs/api/websocket/), [IMAP](https://www.home-assistant.io/integrations/imap/), [versions Core](https://github.com/home-assistant/core/releases).
- [Requests : historique des versions](https://requests.readthedocs.io/en/latest/community/updates/), [Requests 2.34.2](https://pypi.org/project/requests/2.34.2/), [cryptography : changelog](https://cryptography.io/en/latest/changelog/), [cryptography 51.0.1](https://pypi.org/project/cryptography/51.0.1/), [tzdata 2026.2](https://pypi.org/project/tzdata/2026.2/). Mise à jour ciblée pour correctifs sécurité et données horaires ; BeautifulSoup et websocket-client conservés, faute de bénéfice démontré à changer leur version. Les pins Requests/cryptography nouvellement choisis ne sont pas validés localement ; la CI et le build sont des prérequis à la mise en service.

## Bilan critique

La refonte réduit les mécanismes dupliqués, sans viser une réduction artificielle du nombre de lignes. La file mémoire introduit un état transitoire et la synchronisation disque peut ajouter de la latence à une ouverture très serrée ; ces coûts sont acceptés pour limiter perte d’événement et double soumission. Le nouveau refus des heures ambiguës et des erreurs de stockage privilégie l’absence d’action à une action incertaine. Les principales inconnues restent le protocole Bookit, la réalité GPS, la persistance HAOS sur le matériel cible et le comportement des nouvelles versions de dépendances. Voir [VALIDATION.md](VALIDATION.md) et [ROADMAP.md](ROADMAP.md).
