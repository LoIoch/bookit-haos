# Bookit Auto ULiège — 1.0.0-beta.3

Application locale Home Assistant OS (Ingress), destinée à l'administration de quelques comptes Bookit ULiège, avec l'accord de chacun des titulaires. Version candidate expérimentale : **ne pas activer sans validation sur HAOS**. L'application utilise les opérations autorisées du service, ne réserve qu'un créneau complet effectivement voulu et ne déclare pas de présence fictive.

## Installation / mise à jour

1. Sauvegarder l'application actuelle et arrêter la 0.8.0. Lire `MIGRATION.md` ; ne jamais lancer deux versions sur la même installation.
2. Mettre à jour le dépôt d'applications HAOS (même slug `bookit_auto`). Recharger le dépôt, installer la version bêta, lancer l'application. Le nouveau point d'entrée est `main_v1.py`.
3. Ouvrir l'interface web via Ingress. Le compte principal et ses paramètres historiques sont importés une fois, **planning en pause**. Les dossiers de réservation ne sont ni copiés ni effacés.
4. Dans Comptes, vérifier l'identifiant, le consentement et l'adresse de routage IMAP. Ajouter les autres comptes en pause. Dans Planning, contrôler jours, heures, préférences, et activer le mode Automatique uniquement après validation.
5. Dans Réglages, configurer IMAP et, si souhaité, MQTT. Redémarrer après changement de l'entrée IMAP. Le catalogue GPS contient le CHU par défaut ; ajouter les autres sites seulement avec leur véritable lid et leurs coordonnées de référence vérifiées.

## Usage

- **Accueil** : état local, prochaines actions, historique, import manuel d'un code (non affiché dans le formulaire), liens vers les portails officiels.
- **Planning** : horaires récurrents (semaine, samedi, dimanche), liste de places ordonnée, tâches ponctuelles, exceptions datées et calendrier de 14 jours. Ignorer une date n'annule pas une réservation déjà confirmée.
- **Places** : favoris, liens vers les plans officiels du CHU et de Léon Graulich, consultation ponctuelle en lecture seule d'un créneau complet. Les disponibilités sont un instantané, pas une promesse de réservation. Une consultation maximum par minute pour l'installation ; huit places maximum.
- **Comptes** : ajout et modification, administrateur unique, compte principal prioritaire lors d'un conflit local simultané. Maximum 12 comptes configurés, quatre opérations simultanées maximum. Ne pas utiliser un compte tiers sans consentement. Un identifiant déjà lié à un historique ne peut être remplacé par un autre utilisateur.
- **Réglages** : source GPS ou coordonnées fixes (CHU), catalogue, entrée IMAP et capteurs MQTT facultatifs. Pas de notification par défaut (notifications non implémentées dans cette bêta).
- **Diagnostics** : rapports JSON expurgés et chronométrage. Les rapports historiques restent au format existant.

Le moteur de réservation SSO/HTTP et les verrous durables historiques sont conservés. Une réservation incertaine ne fait jamais l'objet d'une nouvelle soumission automatique. Une annulation reçue par mail est visible mais ne supprime pas le verrou de date. Une opération déjà confirmée chez un ami n'est pas annulée pour favoriser le compte principal. Le planificateur ne bloque pas entre comptes différents, mais le même compte est sérialisé et la concurrence est bornée. Un compte peut manquer la fenêtre d'ouverture lorsque les quatre travailleurs sont occupés ou en conflit.

## Présence et check-out

Le check-in automatique peut fonctionner sans ouvrir le tableau de bord ni MQTT. En mode GPS il requiert une position récente, précise et dans le périmètre réservé. Le mode historique `fixed` (CHU) est de nouveau disponible dans Réglages, avec activation explicite et coordonnées configurées. Il ne mesure pas la présence : utiliser uniquement en présence effective. Le CHU est le seul site étudié avec les captures existantes ; les autres implantations nécessitent une validation locale. Les comptes déjà migrés ne sont pas réactivés automatiquement. Les liens officiels permettent de confirmer ou libérer la place directement. Aucun POST de check-out ou d'annulation n'est ajouté dans cette bêta : le contrat de réponse métier reste insuffisamment vérifié. Le remplacement de place, le report d'arrivée et les réservations alternées de places ne sont pas exécutés.

## E-mails centralisés

Utiliser une boîte dédiée et un alias identifiable par compte, alimenté par les règles de transfert consenties. Les règles de messagerie doivent n'accepter que les messages Bookit authentifiés, sans faire confiance à une adresse dans le corps du message. Configurer l'intégration IMAP HA pour le dossier `bookit`, relever son `entry_id`, définir dans Comptes les adresses de routage distinctes. Exemple de template **à adapter au serveur de messagerie** : `bookit_auto/examples/imap-template.jinja` (format CHU). L'en-tête Delivered-To doit réellement identifier l'alias ; si le serveur le réécrit, employer un en-tête fiable ajouté par ce serveur ou un autre mécanisme de routage. Ne pas activer l'import multi-compte avant de tester trois messages de chaque compte.

L'événement `imap_content` doit contenir `initial=true`, le bon `entry_id`, le dossier `bookit`, le sujet officiel (préfixe de transfert accepté) et `custom` : `account`, `place`, `library`, `horaire`, `code` (confirmation seulement). L'association exige compte, date, horaires, bibliothèque et place concordants avec le journal local. Les confirmations peuvent résoudre un état de soumission incertain. Les messages ambigus restent en attente ou à revoir ; pas de rattachement par hasard. Les messages reçus sont mis en file SQLite durable, dédupliqués. **La file ne récupère pas les événements jamais reçus pendant une panne de HA** ; une resynchronisation du dossier reste à faire. Les réservations réalisées ailleurs ne sont pas automatiquement créées si le moteur ne possède pas un identifiant de place vérifié. Les codes peuvent apparaître dans les événements HA : exclure `imap_content` du recorder si compatible avec l'installation, ne pas exposer les journaux et désactiver le stockage du corps brut.

## MQTT

Activer dans Réglages si l'intégration MQTT Home Assistant est configurée. L'application publie via le service Core `mqtt.publish` avec le token Supervisor ; elle ne demande pas les identifiants du broker. Quatre capteurs par compte (place actuelle, état de réservation, check-in, prochaine action) sont annoncés avec des identifiants stables, états non retenus et expiration. Les annonces Discovery sont retenues ; après désactivation, retirer manuellement les entités si nécessaire. Aucun mot de passe, code, coordonnées ou lien privé n'est publié. Aucun bouton de check-out ni notification dans cette bêta.

## Stockage / confidentialité

`/data/bookit/accounts.sqlite3` (WAL) contient la configuration chiffrée et la file e-mail. `accounts.key` local permet de la déchiffrer : protéger le volume **et les sauvegardes**, ce n'est pas un chiffrement contre quelqu'un ayant le volume complet. Les noms, adresses de routage et identifiants de connexion nécessaires à l'index sont visibles dans SQLite. Les anciens `options.json` et fichiers de codes restent sur le volume ; ils ne sont pas rendus secrets par cette migration. Le compte principal conserve les chemins d'origine ; les autres comptes utilisent `/data/bookit/accounts/<id>/`. Les protections de soumission restent des fichiers atomiques distincts par compte (migration SQLite du journal complet reportée). Accès Ingress uniquement ; tout utilisateur HA autorisé à accéder à cet Ingress peut administrer les comptes. Ne pas donner cet accès aux amis.

## Développement

```sh
cd bookit_auto/core
python -m unittest discover -v
python -m compileall -q .
# depuis la racine du dépôt
python tools/benchmark.py
```

La suite utilise des mocks, des fichiers temporaires et un serveur local. Aucun accès au vrai service n'est nécessaire. Python 3.12 en image ; la validation locale a utilisé Python 3.13 et les versions de bibliothèques déjà installées. Voir `VALIDATION.md`. Documentation historique conservée dans Git et les rapports `*-0.8.0.md`. Licence : voir `bookit_auto/LICENSE`.
