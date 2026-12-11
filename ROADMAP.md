# Feuille de route après 1.0.0-beta.1

| Priorité | Sujet | Prérequis / risque |
|---|---|---|
| P0 | Validation sur une installation HAOS en pause, Ingress, MQTT, import IMAP centralisé | HAOS et broker non disponibles ici ; tester les vrais en-têtes d'alias et le template |
| P0 | Check-out / annulation autorisés | Réponse métier explicite de la procédure officielle ; tests simulés et contrôle réel volontaire par le titulaire |
| P0 | Reprise après perte du WebSocket IMAP | Récupération autorisée des messages non reçus via intégration ou boîte dédiée ; déduplication et ordre |
| P1 | Journal complet SQLite et cycle de vie avec plusieurs opérations par date | Migration transactionnelle des anciens verrous, identité exacte de chaque réservation, réconciliation des réponses incertaines |
| P1 | Décaler l'arrivée / libérer la place / remplacer sa réservation | Procédure officielle confirmée et compensation prudente ; jamais de contournement de quota ou de session |
| P1 | Plans cliquables et groupes favoris | Vraie correspondance plan / IDs / prises ; import d'un catalogue vérifié. Liens vers plans disponibles actuellement |
| P1 | Catalogue prérempli des bibliothèques | Vérifier les lids, zones et coordonnées publiques ; tester la présence sur place |
| P1 | Boutons HA et notifications facultatives | Contrat de check-out, ACL MQTT, commandes non retenues ; préférences individuelles |
| P2 | Vue statistiques agrégées, export ICS, calendrier plus riche | Données locales et pièces jointes autorisées ; aucun besoin de Google Calendar pour l'instant |
| P2 | Consultation de disponibilités périodique optionnelle | Autorisation et limites explicites du service, arrêt automatique, pas de monopolisation ni de rafale ; la bêta ne propose que la consultation unique |
| P2 | Redémarrage plus rapide du pool, métriques CPU/RAM/disque sur HAOS | Mesurer sur le vieux PC portable ; le benchmark synthétique ne mesure pas Bookit réel |
| Non retenu | Réservation alternée de deux places avec un compte, maintien de place pour un autre, check-in sans présence établie | Incompatible avec l'usage équitable et la confirmation de présence réelle |
