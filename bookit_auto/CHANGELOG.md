# 0.6.2

- Configuration de place simplifiée : lien Bookit uniquement, extraction automatique des paramètres internes.
- Arrêt explicite pour les places non reconnues ou ambiguës ; secours limité à la place ROUGE-059 déjà validée.
- Suppression du laboratoire Windows, DPAPI, captures, menus console, code de podcasts et diagnostics obsolètes. Télémétrie regroupée et tests exclus de l'image Docker.
- Tableau de bord : type d'exécution explicite, dernière place, grille repliable, paramètres internes masqués.
- Documentation consolidée. Configuration utile, cache, historique, planification et verrous inchangés.

# 0.6.1

- Détection prudente des identifiants de place depuis la page publique.
- Tests manuels depuis Ingress, diagnostic ou confirmation explicite ; verrou partagé.

# 0.6.0

- Préparation 30 s avant le déclenchement, fenêtre de lancement limitée, grille jamais consultée avant ouverture.
- Deux nouvelles consultations au maximum (3 puis 5 s) si créneau absent/inconnu, jamais si occupation explicite, limite ou erreur serveur.
- Cookies sauvegardés dès la connexion validée ; authentification fraîche si le cache planifié est ancien.
- Chronométrage des étapes et des réponses HTTP, interface de statut et historique lisible.
- Aucun changement des clés de configuration de 0.5.2, des verrous ni des rapports.

# 0.5.2

- J+4 à 21 h. Nouveau champ `booking_days_ahead`.

# 0.5.1

- Place configurable par lien Bookit, avec paramètres techniques de zone et contrôles de cohérence.
- Sept interrupteurs de jours de réservation, tous désactivés par défaut ; resélectionner les jours après mise à jour.
- Horaires indépendants pour la semaine, le samedi et le dimanche.
- Historique de diagnostics sauvegardé à chaque événement, rétention configurable, téléchargement via Ingress.
- Conservation du mode diagnostic et du verrou contre les doubles confirmations.
