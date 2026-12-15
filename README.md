# Bookit Auto ULiège — 1.0.0-beta.9

Application locale Home Assistant OS (Ingress), destinée à l'administration de quelques comptes Bookit ULiège, avec l'accord de chacun des titulaires. Version candidate expérimentale : **ne pas activer sans validation sur HAOS**. L'application utilise les opérations autorisées du service, ne réserve qu'un créneau complet effectivement voulu et ne déclare pas de présence fictive.

## Installation / mise à jour

1. Sauvegarder l'application actuelle. Si vous venez de 0.x, migrer et démarrer une bêta 1.0 antérieure (beta.1 à beta.3) avant cette version ; les options HAOS ont été retirées. Lire `MIGRATION.md`.
2. Mettre à jour le dépôt d'applications HAOS (même slug `bookit_auto`). Recharger le dépôt, installer la version bêta, lancer l'application. Le nouveau point d'entrée est `main_v1.py`.
3. Ouvrir l'interface web via Ingress. Le compte principal et ses paramètres historiques sont importés une fois, **planning en pause**. Les dossiers de réservation ne sont ni copiés ni effacés.
4. Dans Comptes, vérifier l'identifiant et le consentement. Ajouter les autres comptes en pause. Dans Planning, contrôler jours, heures, préférences, et activer le mode Automatique uniquement après validation.
5. Dans Réglages, configurer IMAP et, si souhaité, MQTT. Les réglages IMAP prennent effet à chaud. Le catalogue GPS contient le CHU par défaut ; ajouter les autres sites seulement avec leur véritable lid et leurs coordonnées de référence vérifiées.

## Usage

- **Accueil** : état local, prochaines actions, historique, codes visibles et modifiables, liens vers les portails officiels. Les incidents des sept derniers jours de tous les comptes sont signalés en rouge, même si une reprise a finalement confirmé la réservation. Le résumé est écrit après la tentative, sans charger les gros rapports à chaque affichage.
- **Planning** : horaires récurrents (semaine, samedi, dimanche), liste de places ordonnée, tâches ponctuelles, exceptions datées et calendrier mensuel éditable. Sélectionner une date pour visualiser le créneau hérité, ajuster ses horaires, ajouter un jour hors des jours habituels ou revenir au planning habituel. Les tâches ponctuelles peuvent aussi être modifiées avant leur préparation ; les dates déjà revendiquées/soumises ne sont pas modifiées. Ignorer une date n'annule pas une réservation déjà confirmée.
- **Places** : favoris, liens vers les plans officiels du CHU et de Léon Graulich, consultation ponctuelle en lecture seule d'un créneau complet. Les disponibilités sont un instantané, pas une promesse de réservation. Une consultation maximum par minute pour l'installation ; huit places maximum.
- **Comptes** : ajout et modification, administrateur unique, compte principal prioritaire lors d'un conflit local simultané. Maximum 12 comptes configurés, quatre opérations simultanées maximum. Ne pas utiliser un compte tiers sans consentement. Un identifiant déjà lié à un historique ne peut être remplacé par un autre utilisateur.
- **Réglages** : heure commune de première interrogation pour tous les comptes (à la seconde, à partir de 21 h), source GPS ou coordonnées de la bibliothèque réservée, catalogue, entrée IMAP et capteurs MQTT facultatifs. Pas de notification par défaut (notifications non implémentées dans cette bêta).
- **Diagnostics** : rapports JSON expurgés et chronométrage. Les rapports historiques restent au format existant. Le bouton **Télécharger tous les diagnostics (ZIP)** exporte les rapports conservés de tous les comptes (y compris ceux qui ne sont plus affichés dans les 30 derniers), un dossier par compte et un manifeste sans noms ni identifiants de connexion. Aucun fichier de configuration, de session, de codes ou de réservation brute ne fait partie du ZIP. Les échanges des trois API publiques avant la confirmation sont journalisés avec masquage des champs sensibles, des limites explicites de capture et des raisons d’attente par compte. Aucun corps d’authentification SSO ou en-tête de cookies n’est enregistré. Les rapports et leur traitement détaillé restent en RAM jusqu’à la fin de la tentative, réussie ou non ; un arrêt brutal peut perdre le rapport en cours. Les verrous et le résultat métier sont toujours persistés indépendamment. Le planning récurrent et ponctuel accepte les secondes (ex. 21:00:01), sans interrogation avant l’heure configurée. Les reprises de grille restent limitées (1 s puis 2 s, seulement si l’ouverture semble non visible).

La mise à niveau reprend une seule fois l’heure du compte principal si elle est à partir de 21 h (sinon 21:00:00) ; les horaires de déclenchement distincts par compte deviennent communs. Les déclenchements des tâches ponctuelles restent indépendants. Les données, profils, places et codes historiques restent conservés.

La préparation peut repartir d’une grille fraîche après un incident transitoire (JSON incomplet, panier incohérent, délai réseau ou certains HTTP 5xx/408) : deux reprises au maximum, après 2 et 4 secondes, dans une fenêtre de 30 secondes pour décider des reprises. Les API grille/panier ont un délai de connexion de 5 s et de lecture de 10 s. Un refus explicite, un créneau occupé ou en attente, une discordance de place/début, une réponse avec Retry-After ou HTTP 429 n’entraînent pas de répétition forcée. Le moteur de réservation SSO/HTTP et les verrous durables historiques sont conservés. Une réservation incertaine ne fait jamais l'objet d'une nouvelle soumission automatique. Une annulation reçue par mail est visible mais ne supprime pas le verrou de date. Une opération déjà confirmée chez un ami n'est pas annulée pour favoriser le compte principal. Le planificateur ne bloque pas entre comptes différents, mais le même compte est sérialisé et la concurrence est bornée. Un compte peut manquer la fenêtre d'ouverture lorsque les quatre travailleurs sont occupés ou en conflit.

## Présence et check-out

Le check-in automatique peut fonctionner sans ouvrir le tableau de bord ni MQTT. En mode GPS il requiert une position récente, précise et dans le périmètre réservé. Le mode `fixed` utilise automatiquement les coordonnées de la bibliothèque réservée, issues du catalogue par lid. Les anciennes coordonnées par compte sont ignorées ; le mode reste opt-in. Une implantation inconnue ne déclenche aucun check-in. Il ne mesure pas la présence : utiliser uniquement en présence effective. Le CHU est le seul site étudié avec les captures existantes ; les autres implantations nécessitent une validation locale. Les comptes déjà migrés ne sont pas réactivés automatiquement. Les liens officiels permettent de confirmer ou libérer la place directement. Aucun POST de check-out ou d'annulation n'est ajouté dans cette bêta : le contrat de réponse métier reste insuffisamment vérifié. Le remplacement de place, le report d'arrivée et les réservations alternées de places ne sont pas exécutés.

## E-mails centralisés

Utiliser une seule boîte et un dossier `bookit` de confiance pour tous les comptes. L'identifiant IMAP est un filtre facultatif ; aucun alias ni adresse individuelle n'est nécessaire. Activer « Autoriser les mails transférés » si l'expéditeur original n'est pas conservé, uniquement avec des règles de messagerie de confiance. L'ancien template CHU fonctionne pour les confirmations ; le nouveau `bookit_auto/examples/imap-template.jinja` sans alias traite aussi les annulations. Tester de vrais transferts avant usage.

L'événement `imap_content` doit contenir `initial=true`, le dossier `bookit`, le sujet officiel (préfixe de transfert accepté) et `custom` : `place`, `library`, `horaire`, `code` (confirmation seulement), ou l'ancien format CHU. Les mails sans compte sont conservés dans une file commune et attribués seulement si date, horaires, bibliothèque et place concordent avec exactement une réservation locale. Les alias historiques sont acceptés mais ne déterminent plus le compte. Les confirmations peuvent résoudre un état de soumission incertain. Les messages ambigus restent en attente ou à revoir ; pas de rattachement par hasard. Les messages reçus sont mis en file SQLite durable, dédupliqués. **La file ne récupère pas les événements jamais reçus pendant une panne de HA** ; une resynchronisation du dossier reste à faire. Les réservations réalisées ailleurs ne sont pas automatiquement créées si le moteur ne possède pas un identifiant de place vérifié. Les codes peuvent apparaître dans les événements HA : exclure `imap_content` du recorder si compatible avec l'installation, ne pas exposer les journaux et désactiver le stockage du corps brut.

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
