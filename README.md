# Bookit Auto ULiège — dépôt Home Assistant

Projet personnel non officiel. Réservation d'une place individuelle, dans les limites du règlement de la bibliothèque. Version expérimentale 0.6.0, moteur HTTP validé sous Windows ; installation Docker/HAOS non encore validée.

## Installation depuis GitHub

1. Dans Home Assistant : Paramètres > Applications (ou Modules complémentaires) > magasin > menu ⋮ > Dépôts. Ajouter l'URL HTTPS du dépôt GitHub.
2. Installer **Bookit Auto ULiège**, saisir les identifiants exclusivement dans la configuration privée de HAOS, puis choisir `diagnostic` pour le premier essai. Aucun checkout définitif en mode diagnostic.

Documentation de configuration : [DOCS.md](bookit_auto/DOCS.md).

Pour une mise à jour, publier les fichiers modifiés dans ce dépôt et augmenter `version` dans `bookit_auto/config.yaml` (et la version par défaut du Dockerfile le cas échéant). HAOS peut alors proposer la mise à jour.

Ne jamais publier de mots de passe, cookies, rapports non vérifiés, fichiers HAR ou sauvegardes HAOS. Le mode par défaut est `idle`. Le dépôt ne contient pas de données de connexion personnelles.

Version 0.5.1 : place configurable, jours individuels, horaires séparés semaine/samedi/dimanche et historique de diagnostics via Ingress. Après mise à jour, resélectionner explicitement les jours avant d’activer le mode schedule.

Version 0.6.0 : préauthentification, vérifications limitées de la grille, chronométrage et tableau de bord. J+4 à 21 h. Mettre à jour sans désinstaller.

Version 0.6.1 : détection expérimentale des identifiants à partir du lien et test manuel depuis le tableau de bord.
