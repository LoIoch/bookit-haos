# Bookit Auto ULiège — 1.0.0-beta.24

### Check-out individuel (beta.23)

Accueil → Présence aujourd’hui, ou Calendrier → jour en cours → **Libérer cette place (check-out)**. Le bouton est disponible pendant une réservation confirmée, non libérée, avec son code. Confirmez uniquement lorsque vous quittez effectivement la place. Le worker vérifie le formulaire officiel et sa politique de localisation, puis envoie le code sur la route de présence observée. Le succès exige une réponse JSON cohérente avec la date, la place et l'heure de début. Pas besoin du lien d'annulation. Le code historique est conservé.

L'état « Libérée (check-out) » est distinct d'une annulation ou d'un check-in. Une réponse incertaine reste à vérifier sur Bookit et n'est pas rejouée automatiquement ; les opérations de présence automatiques sont suspendues pour cette réservation. Si le serveur exige une adresse e-mail ou une localisation non prévue par la capture, utiliser le portail officiel. Les rapports ne contiennent ni code ni nom/adresse du titulaire. Aucune nouvelle réservation n'est créée automatiquement par le check-out.


### Places par jour et refus explicite (beta.22)

Calendrier → sélectionner le jour → **Places pour ce jour**. Enregistrer une liste ordonnée de 1 à 100 IDs ou liens, séparés par des espaces, virgules ou retours à la ligne. Le premier est prioritaire. Cette exception s'applique à la réservation récurrente, aux reprises de cette intention et aux valeurs proposées pour les nouvelles demandes immédiates/surveillances. Les intentions explicites déjà enregistrées ne sont pas modifiées. Rétablir les places habituelles n'efface pas les horaires du jour. Les places principales en conflit pour des créneaux chevauchants de deux comptes actifs sont refusées. Aucune réservation existante n'est modifiée par ce réglage.

Le serveur renvoie parfois HTTP 500 pour signaler explicitement une réservation simultanée chevauchante. Ce refus métier identifié apparaît dans les diagnostics et termine l'opération sans reprise inutile. Les autres réponses HTTP 500 à la confirmation restent incertaines. Les captures n'ont pas révélé l'ID officiel ou le lien d'annulation dans les échanges de création ; leur source reste le mail. Le check-out autonome par code est implémenté en beta.23 ; validation HAOS réelle à faire.


Application multi-compte expérimentale. Le planning importé est en pause à la première migration. Utiliser **Ouvrir l’interface web** pour gérer les comptes, horaires, préférences, e-mails et paramètres de présence. Le check-in automatique propose GPS ou coordonnées fixes (CHU), à utiliser uniquement en présence effective. Le check-out explicite est disponible dans l’application ; l’annulation individuelle d’une réservation future peut être réalisée depuis le calendrier après import de son lien. Pour la procédure complète et les limites, voir les fichiers README.md, MIGRATION.md, VALIDATION.md à la racine du dépôt.

Le calendrier central permet les ajustements de planning, l’affichage du code et les demandes de réservation immédiate sur une date ouverte. Les reprises sont bornées et persistantes.

Le calendrier offre une surveillance ponctuelle d’un créneau à début flexible, avec réservation automatique explicite et arrêt borné.


### Réservations indépendantes (beta.20)

Le verrou de date et le délai local d’une minute entre deux demandes terminées sont supprimés. Les anciennes réservations, codes et annulations sont conservés séparément. Une nouvelle demande ne remplace pas l’ancienne. Le coordinateur planifie une seule opération par compte à la fois et le serveur conserve ses limites. Une soumission incertaine de la même opération n’est pas automatiquement rejouée.

### Annulation individuelle et identité officielle (beta.21)

Le client Gmail direct en lecture seule extrait le lien d’annulation des confirmations et, lorsqu’il existe une pièce jointe ICS concordante, l’UID numérique `LibCal-Equipment-…`. Trois pages de confirmation d’annulation attestent la correspondance avec l'ID d'une réservation ; la réponse HTTPS de création ne le contenait pas dans les cinq succès étudiés. Les références exploitables ne sont affichées ni dans le HTML ni dans les exports ; elles sont stockées chiffrées et associées à la réservation individuelle. Les mails déjà importés par Home Assistant peuvent être enrichis sans dupliquer leur code. Au premier lancement beta.21, le curseur du client direct est recalculé une fois sur les sept derniers jours, en lecture seule ; les références des réservations actuelles sont réimportées progressivement.

Calendrier → sélectionner le jour → **Annuler cette réservation** → confirmer explicitement. Le bouton apparaît pour une réservation locale confirmée, non annulée, avant son début et avec une référence vérifiée. Le worker consulte la page officielle, vérifie la place et les horaires exacts et l’ID si disponible, puis envoie uniquement le POST individuel. Il n'utilise jamais « Annuler toutes les réservations ». Seul un succès métier explicite entraîne l’état annulé ; en cas de réponse inconnue, vérifier la réservation (le mail d’annulation peut la réconcilier). Le check-in est suspendu pour cette réservation tant que son annulation est incertaine. Rapports d’annulation expurgés accessibles dans Diagnostics. Les réservations externes non rapprochées ne sont pas importées arbitrairement. Le check-out de présence est implémenté en beta.23. La transaction de remplacement reste à valider.

### Import IMAP direct et diagnostic (beta.24)

Dans **Réglages → Import IMAP direct · tous les comptes**, activer l'import et renseigner l'adresse Gmail, le nom exact du dossier (par ex. `Bookit`) et un mot de passe d'application Gmail de 16 caractères. Si le client direct était déjà configuré, ses paramètres et son activation sont repris. Autoriser les transferts uniquement depuis un dossier dédié et de confiance. Le mot de passe d'application est chiffré avec la clé locale, jamais renvoyé dans le HTML ou les exports. Aucun alias individuel, identifiant HA ou template n'est requis. L'ancien écouteur HA a été retiré ; historique et messages en attente sont conservés.

Lecture seule TLS de Gmail, jusqu'à 30 nouveaux UID par passage, normalement chaque minute. Une synchronisation est demandée après une réservation confirmée ou incertaine ; le bouton dans Diagnostics permet également de demander une lecture sans attendre le passage périodique. Les lectures respectent la fenêtre critique (trois minutes avant et une minute après l'heure de réservation commune) et le délai progressif en cas d'erreur. Après redémarrage, reprise à partir du dernier UID durable ; si UIDVALIDITY ou boîte change, nouvelle recherche sur les sept derniers jours. Les messages passés, non reconnus ou trop grands sont ignorés et journalisés. Les mails reconnus sont dédupliqués, puis rapprochés avec une réservation unique par référence vérifiée ou par date, heures, lieu et place. Les pièces volumineuses ou les formats non reconnus ne sont pas importés automatiquement. Le client ne marque pas les messages comme lus et n'écrit pas dans Gmail. La validation sur la boîte réelle reste nécessaire ; la configuration HA elle-même n'est pas modifiée par la mise à jour.

Diagnostics → Historique IMAP contient les étapes des messages et la dernière lecture réussie. Le ZIP inclut `mail-audit.json` s'il y a des événements. Les nouvelles réservations incluent des événements `http_exchange` et les erreurs réseau ; les anciens rapports ne sont pas réécrits. Structure HTML/JSON et empreintes HMAC des références explicites (p. ex. lien d'annulation), sans valeur brute ni secrets. Capture bornée à 512 Kio par réponse, 4 Mio de réponses par session, environ 2 Mio de structures complémentaires par rapport. Les trois API déjà détaillées conservent leurs traces spécifiques. Aucun nouvel appel HTTP Bookit pour cette instrumentation. Un arrêt brutal peut perdre les traces encore en RAM. Dans les captures complètes du 21 décembre, aucun ID commun avec le mail n'apparaît dans les échanges de création étudiés ; pas de rapprochement forcé par ID.

