# Bookit Auto ULiège — dépôt Home Assistant

Projet personnel non officiel. Réservation d'une place individuelle, dans les limites du règlement de la bibliothèque. Version expérimentale 0.5.0, moteur HTTP validé sous Windows ; installation Docker/HAOS non encore validée.

## Installation depuis GitHub

1. Créer un dépôt GitHub public, par exemple `bookit-haos`, sans fichier d'initialisation.
2. Déposer le contenu de cette archive à la racine du dépôt (`repository.yaml`, `README.md`, `.gitignore`, dossier `bookit_auto/`). Ne pas déposer le ZIP lui-même.
3. Dans Home Assistant : Paramètres > Applications (ou Modules complémentaires) > magasin > menu ⋮ > Dépôts. Ajouter l'URL HTTPS du dépôt GitHub.
4. Installer **Bookit Auto ULiège**, saisir les identifiants exclusivement dans la configuration privée de HAOS, puis choisir `diagnostic` pour le premier essai. Aucun checkout définitif en mode diagnostic.

Documentation de configuration : [DOCS.md](bookit_auto/DOCS.md).

Pour une mise à jour, publier les fichiers modifiés dans ce dépôt et augmenter `version` dans `bookit_auto/config.yaml` (et la version par défaut du Dockerfile le cas échéant). HAOS peut alors proposer la mise à jour.

Ne jamais publier de mots de passe, cookies, rapports non vérifiés, fichiers HAR ou sauvegardes HAOS. Le mode par défaut est `idle`. Le dépôt ne contient pas de données de connexion personnelles.
