# 0.5.2

- Décalage par défaut J+4 à 21 h, configurable de 1 à 4 jours.
- Nouveau champ `booking_days_ahead` : l'ancien `days_ahead` est ignoré ; pas de réinitialisation des autres options ni des données persistantes.
- Tests de régression pour samedi 12 et dimanche 13 décembre 2026.

# 0.5.1

- Place configurable par lien Bookit, avec paramètres techniques de zone et contrôles de cohérence.
- Sept interrupteurs de jours de réservation, tous désactivés par défaut ; resélectionner les jours après mise à jour.
- Horaires indépendants pour la semaine, le samedi et le dimanche.
- Historique de diagnostics sauvegardé à chaque événement, rétention configurable, téléchargement via Ingress.
- Conservation du mode diagnostic et du verrou contre les doubles confirmations.
