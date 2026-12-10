# Bookit Auto ULiège

Application personnelle non officielle pour Home Assistant OS. Réserve une place individuelle Bookit via HTTPS, sans navigateur pour la réservation. Historique local et aide au check-in officiel sur place. À utiliser uniquement si le règlement de la bibliothèque le permet, pour les créneaux réellement nécessaires.

## Installation

1. Dans Home Assistant, ouvrir le magasin des applications (modules complémentaires), puis **⋮ → Dépôts**.
2. Ajouter `https://github.com/LoIoch/bookit-haos` et installer **Bookit Auto ULiège**.
3. Dans Configuration, saisir ses identifiants ULiège et le lien Bookit de la place. Choisir les jours et les horaires.
4. Effectuer un diagnostic depuis l'interface web, puis activer le mode `schedule` et le démarrage automatique si souhaité.

[Guide de configuration et utilisation](bookit_auto/DOCS.md) · [Historique des versions](bookit_auto/CHANGELOG.md) · [Notes de recherche SSO](SSO_RESEARCH.md)

**Mise à jour :** utiliser la fonction de mise à jour HAOS, sans désinstaller. Les réglages, rapports, caches et verrous existants sont conservés. Depuis 0.6.2, les anciens paramètres techniques de zone sont ignorés et retirés de la configuration.

## Développement

Le moteur HTTP et les tests manuels de la version 0.6.1 ont fonctionné sur HAOS pour des places de deux bibliothèques. La version 0.6.2 retire les anciens outils Windows et simplifie la configuration ; elle est testée hors ligne avant publication. La version 0.7.0 ajoute la connexion directe myULiège, des diagnostics allégés, des programmations ponctuelles et un historique de réservations. La connexion Python myULiège et le build 0.7.0 doivent être validés en conditions réelles ; la piste de pré-authentification LibAuth est documentée, mais non intégrée.

```sh
cd bookit_auto
python -m pip install -r requirements.txt
cd core
python -m unittest discover -v
```

Ne jamais publier les identifiants, cookies, fichiers HAR, rapports bruts ou sauvegardes HAOS. Le mode par défaut est `idle`.

La version 0.7.2 ajoute la lecture d’un `device_tracker` Home Assistant, un diagnostic de position et un test HTTP sur un serveur local simulé. Le check-in automatique réel, désactivé par défaut, exige une position GPS récente dans la zone CHU et une réservation confirmée de cette implantation. Voir [notes check-in](CHECKIN_RESEARCH.md). Le nouveau parcours réel reste à valider sur HAOS.

### Source de localisation (0.7.3)
Le mode `gps` reste le défaut. Pour le mode `fixed`, renseigner `fixed_latitude` et `fixed_longitude` en degrés décimaux et laisser `location_entity` vide. La restriction CHU et le périmètre local restent actifs. Les coordonnées fixes ne prouvent pas la présence réelle : ne les utiliser en production que si cette méthode est autorisée et si l'utilisateur est effectivement sur place. Redémarrer après configuration. Le mode `schedule`, `auto_checkin: true` et le code associé à la réservation restent requis pour le planificateur.


### Import des codes de check-in (0.7.4)
Activer `mail_import_enabled` après avoir configuré l’intégration IMAP Home Assistant sur le libellé Gmail `bookit`, avec le modèle personnalisé documenté dans [DOCS](bookit_auto/DOCS.md#-import-des-codes-avec-imap-home-assistant-074). Les codes sont associés aux réservations confirmées correspondantes ; aucun second mot de passe IMAP. Exclure `imap_content` du Recorder pour éviter la journalisation des codes. Le flux réel reste à vérifier sur HAOS.
