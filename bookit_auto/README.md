# Bookit Auto ULiège — 1.0.0-beta.20

Application multi-compte expérimentale. Le planning importé est en pause à la première migration. Utiliser **Ouvrir l’interface web** pour gérer les comptes, horaires, préférences, e-mails et paramètres de présence. Le check-in automatique propose GPS ou coordonnées fixes (CHU), à utiliser uniquement en présence effective. Les actions de check-out et annulation s’effectuent sur le portail officiel. Pour la procédure complète et les limites, voir les fichiers README.md, MIGRATION.md, VALIDATION.md à la racine du dépôt.

Le calendrier central permet les ajustements de planning, l’affichage du code et les demandes de réservation immédiate sur une date ouverte. Les reprises sont bornées et persistantes.

Le calendrier offre une surveillance ponctuelle d’un créneau à début flexible, avec réservation automatique explicite et arrêt borné.


### Réservations indépendantes (beta.20)

Le verrou de date et le délai local d’une minute entre deux demandes terminées sont supprimés. Les anciennes réservations, codes et annulations sont conservés séparément. Une nouvelle demande ne remplace pas l’ancienne. Le coordinateur planifie une seule opération par compte à la fois et le serveur conserve ses limites. Une soumission incertaine de la même opération n’est pas automatiquement rejouée.

### Rattrapage Gmail et diagnostic (beta.19)

Si Home Assistant manque un mail arrivé simultanément à un autre, activez **Réglages → Rattrapage Gmail**. Saisissez votre adresse Gmail, le nom exact du dossier (par ex. `Bookit`) et un mot de passe d'application Gmail de 16 caractères. L'intégration HA reste en place avec son template et son identifiant facultatif ; le rattrapage est désactivé par défaut. Utilisez uniquement un dossier dédié et de confiance ; autorisez les transferts dans les réglages existants si nécessaire. Le mot de passe d'application est chiffré avec la clé locale, jamais renvoyé dans le HTML ou les exports.

Lecture seule TLS de Gmail, jusqu'à 30 nouveaux UID par passage, chaque minute hors fenêtre de préparation de 21 h (pause autour de 20:57–21:01, reprise avec délai progressif en cas d'erreur). Après redémarrage, reprise à partir du dernier UID durable ; si UIDVALIDITY ou boîte change, nouvelle recherche sur les sept derniers jours. Les messages passés, non reconnus ou trop grands sont ignorés et journalisés. Les mails reconnus sont dédupliqués avec ceux reçus par HA puis rapprochés avec les réservations locales comme auparavant. Les pièces volumineuses ou les formats non reconnus ne sont pas importés automatiquement. Le rattrapage ne marque pas les messages comme lus et n'écrit pas dans Gmail. La boîte et les paramètres HA existants ne sont pas modifiés.

Diagnostics → Historique IMAP contient les étapes des messages et la dernière lecture réussie. Le ZIP inclut `mail-audit.json` s'il y a des événements. Les nouvelles réservations incluent des événements `http_exchange` et les erreurs réseau ; les anciens rapports ne sont pas réécrits. Structure HTML/JSON et empreintes HMAC des références explicites (p. ex. lien d'annulation), sans valeur brute ni secrets. Capture bornée à 512 Kio par réponse, 4 Mio de réponses par session, environ 2 Mio de structures complémentaires par rapport. Les trois API déjà détaillées conservent leurs traces spécifiques. Aucun nouvel appel HTTP Bookit pour cette instrumentation. Un arrêt brutal peut perdre les traces encore en RAM. La présence d'un ID commun dans la confirmation et le mail reste à vérifier sur HAOS ; aucun rapprochement forcé par ID.

