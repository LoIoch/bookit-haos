# Audit 1.0 — deuxième étape de refactorisation

## Base et preuves

Base : commit de livraison 0.8.0 (voir historique Git). Les 119 tests d'origine passent avant modification. Analyse des modules `haos.py`, `app.py`, `engine.py`, `reservation.py`, `checkin.py`, `mail_import.py`, `report_web.py`, `scheduling.py`, `persistence.py`. L'archive des sept captures structurées a été vérifiée : ZIP valide, sept empreintes SHA-256 conformes. Les captures n'ont pas été ajoutées au dépôt. Le scénario de check-out contient un POST `/r/checkout` mais ne démontre pas à lui seul un succès métier. Aucune capture d'annulation volontaire complète, de modification atomique ou de correspondance plan–identifiants n'est disponible. Les trois e-mails couvrent confirmation, annulation pour absence, et annulation volontaire/administrative ; le mail de confirmation contient un code, un lien d'annulation et un calendrier ICS. Les exemples privés ne sont pas distribués.

## Constats et décisions

| Constat 0.8.0 | Décision 1.0 bêta | Justification |
|---|---|---|
| `app.IDS` et `app.SEAT` globaux | Exécuteur de processus spawn, quatre travailleurs maximum | Éviter la contamination concurrente des identifiants sans réécrire le protocole SSO |
| Verrou global et un compte | Coordination centrale, activité et chemins isolés par compte | Les requêtes d'un compte ne bloquent pas systématiquement les autres |
| Fichiers d'état historiques fiables | Conserver les gardes atomiques | Une migration destructive du journal serait plus risquée qu'un stockage hybride temporaire |
| Options YAML difficiles au quotidien | SQLite + formulaire Ingress | Mise à jour à chaud, validation avant enregistrement |
| Mails importés en mémoire | File durable et routage explicite | Reprise après réception, aucun code sur mauvais compte en cas d'ambiguïté |
| CHU codé en dur | Catalogue lid et zones GPS configurables | Pas d'hypothèse géographique inventée ; présence réelle uniquement |
| Place fixe, quelques tâches ponctuelles | Favoris ordonnés, exceptions et consultation unique | Réserver le créneau complet ; pas de maintien de place inutile |
| Tableau de bord technique | Pages accueil/planning/places/comptes/réglages/diagnostics | Interface orientée usage |
| Pas d'entités natives | MQTT via API Core | Pas de dépendance Paho ni de mot de passe du broker |

## Alternatives

Go/Rust : réécriture SAML/HTTP, risques et maintenance disproportionnés pour 2–12 utilisateurs. Python + threads avec données de contexte aurait nécessité de modifier tous les accès aux globaux, plus risqué pour les régressions. Processus isolés : coût mémoire et démarrage à froid, avantage isolation. SQLite pour configuration et file, mais pas de migration immédiate des verrous de soumission. Les rapports et verrous demeurent les artefacts canoniques du moteur existant.

Le principe de priorité locale est volontairement conservateur : un compte de rang inférieur n'utilise pas les candidats d'une demande de rang supérieur simultanément active. Une place déjà confirmée ou incertaine n'est pas préemptée. Des conflits et un pool saturé peuvent faire manquer une fenêtre ; aucun dépassement automatique du budget serveur.

## Sources externes vérifiées

- Home Assistant : https://developers.home-assistant.io/docs/apps/presentation/ (Ingress).
- https://www.home-assistant.io/integrations/imap/ (événements, `custom`, `entry_id`, `fetch_part`, recorder).
- https://www.home-assistant.io/integrations/mqtt/ (Discovery, annonces, expiration, messages retenus).
- Bookit : https://bookit.lib.uliege.be/ ; https://bookit.lib.uliege.be/spaces?gid=1504&lid=878 ; https://bookit.lib.uliege.be/seats?gid=8968&lid=966 (plans et disponibilités publics). Le mail confirme le lien officiel du plan CHU. Les pages ne donnent pas une cartographie complète des identifiants ; aucun point de plan inventé.

## Limites / dette restante

Bêta partielle, pas une refonte fonctionnelle achevée. Les tests de la version 0.8.0 ont été conservés, mais ils ne valident pas les services réels. L'interface ne possède pas encore d'éditeur de groupes nommés ou de plan cliquable avec les vraies coordonnées de chaque place. L'import IMAP ne rejoue pas les messages non reçus. Le modèle d'une soumission par date limite les annulations/replanifications ; le cycle de vie doit être étendu de façon transactionnelle après validation des contrats externes. Le moteur conserve son cache de session et ses diagnostics. Certains tests historiques concernent l'ancienne interface et ne valident pas la nouvelle. Voir `ROADMAP.md` et `VALIDATION.md`.
