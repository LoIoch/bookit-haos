# Bookit Auto ULiège — guide d'utilisation

## Installation et mise à jour

Ajouter le dépôt GitHub `https://github.com/LoIoch/bookit-haos` dans le magasin d'applications de Home Assistant, puis installer Bookit Auto ULiège. Le premier build intègre les dépendances Python. Aucun Samba, SSH, HACS ni navigateur requis.

Pour passer de 0.6.2 à 0.7.0, utiliser **Mettre à jour**, sans désinstaller. Les clés de configuration utiles sont inchangées, ainsi que `/data/bookit`. Les trois anciens identifiants techniques `equipment_id`, `group_id` et `location_id` ne sont plus requis ; ils sont ignorés si une ancienne configuration les contient encore. Si le Supervisor signale des champs obsolètes, enregistrer les options sans ces champs. Les rapports et verrous ne sont pas supprimés. Le build et la migration sur HAOS doivent être vérifiés après mise à jour.

## Configuration

| Réglage | Utilisation |
| --- | --- |
| Identifiant et mot de passe | Compte personnel ULiège. Saisir exclusivement dans HAOS. |
| Place | Coller le lien `https://bookit.lib.uliege.be/seat/<numéro>` ou le numéro. |
| Mode | `idle` : pause de la planification ; `diagnostic` : test au démarrage sans confirmation ; `schedule` : réservations réelles planifiées. Les tests manuels restent disponibles avec des identifiants valides. |
| Jours | Cocher les jours à réserver, pas les jours de déclenchement. |
| Horaires | Une plage pour les jours de semaine, une pour le samedi et une pour le dimanche. |
| Déclenchement | 21:00 par défaut, heure Europe/Brussels. |
| Anticipation | J+4 par défaut, modifiable de 1 à 4. |
| Consentement | Activer uniquement après avoir lu et accepté le consentement officiel Bookit/LibAuth. |
| Rétention | 100 rapports par défaut (10 à 365). |

Exemple : mardi à 21 h, J+4 correspond au samedi. Si samedi n'est pas coché, aucune tentative. Les plages doivent correspondre aux heures d'ouverture et aux créneaux disponibles. La plage exacte n'est jamais raccourcie ; les programmations ponctuelles peuvent choisir une autre place parmi les liens explicitement configurés. Après changement des options, redémarrer l'application. Activer le démarrage automatique pour une planification permanente.

La détection extrait les identifiants de place, équipement, groupe et localisation depuis la page publique Bookit. Une autre zone de Santé-CHU et une autre bibliothèque ont été testées avec succès sur HAOS (0.6.1). Une correspondance ambiguë ou non reconnue arrête le moteur, sans recherche brute ni réservation d'une autre place. Seule ROUGE-059 (159820), dont les valeurs sont connues, dispose d'un secours limité si la page officielle correspond mais ne fournit pas de correspondance unique exploitable (zéro candidat, jamais plusieurs). La grille, le panier et l'URL de retour restent vérifiés avant confirmation.

## Tableau de bord et tests

Cliquer sur **Ouvrir l'interface web**. Le tableau de bord affiche les réglages non sensibles, la prochaine réservation, les derniers résultats, les temps par étape et l'historique téléchargeable.

Dans **Test manuel immédiat**, renseigner une place, une date (aujourd'hui à J+4) et une plage future. Deux possibilités :

- **Diagnostic sans confirmation** : teste la grille, le panier et l'authentification ; le panier peut bloquer temporairement un créneau, mais aucun checkout définitif n'est envoyé.
- **Réserver réellement** : saisir `RESERVER` et cliquer explicitement. Cette réservation est réelle. Choisir uniquement un créneau autorisé et réellement nécessaire.

Les tests manuels ne modifient ni la place habituelle ni le planning. Une seule opération à la fois, aucun test manuel dans les dix minutes précédant une ouverture planifiée. Le verrou de confirmation est commun à tous les modes et à toutes les places pour une date donnée, même après annulation externe ; choisir une date distincte d'une prochaine réservation planifiée. Le programme ne peut pas vérifier les réservations faites hors de cette application.

## Planification et sécurité

- Préparation 30 secondes avant l'heure choisie ; aucune consultation de la grille cible avant cette heure. Démarrage possible jusqu'à 60 secondes après, sans rattrapage ultérieur. Une tentative récurrente par jour, plus les programmations ponctuelles explicites, sérialisées.
- Jusqu'à deux nouvelles consultations de grille, après 3 puis 5 secondes, uniquement si les créneaux manquent ou sont inconnus dans les 20 premières secondes. Aucune répétition en cas d'occupation explicite, d'erreur HTTP ou de refus du serveur. Aucun panier ni checkout rejoué.
- Une soumission de mot de passe par exécution. Si le service demande un second LDAP, un MFA ou un consentement nouveau/inattendu, arrêt. En mode planifié, cache de plus d'une heure non réutilisé. Cookies sauvegardés dès la connexion validée, même si le créneau est indisponible.
- Une seule confirmation possible par date grâce au verrou persistant ; si la réponse est perdue ou inconnue, vérifier le compte Bookit, ne pas relancer ou effacer le verrou avant vérification. Check-in uniquement à l’arrivée sur place via le portail officiel.
- Les règles de réservation, disponibilités et limitations Bookit sont toujours respectées ; aucun contournement.

Le mot de passe est masqué dans l'interface HAOS, mais accessible au programme dans `/data/options.json`. Protéger cette configuration et ses sauvegardes. Les cookies SSO autorisés sont chiffrés avec Fernet et une clé dérivée du mot de passe ; un administrateur ayant accès à la configuration et au cache pourrait les déchiffrer. Aucun cookie de panier Bookit n'est conservé.

Les rapports sont mis en mémoire et enregistrés par points de sauvegarde (au plus toutes les deux secondes, hors début/confirmation/fin) dans `/data/bookit/reports/`, avec le dernier rapport dans `/data/bookit/last-report.json`. `complete: false` signifie exécution interrompue ou en cours. Les champs `elapsed_ms`, `duration_ms` et `http_elapsed_ms` distinguent temps global, étapes et réponse HTTP (jusqu'aux en-têtes). Le tableau de bord est accessible uniquement via Ingress ; les actions POST manuelles exigent un jeton de sécurité. Aucun envoi automatique de rapport. Vérifier tout rapport avant partage.

## Développement et validation

`python -m unittest discover -v` depuis `bookit_auto/core` après installation des dépendances. Les tests ne contactent pas les serveurs et ne réservent aucune place. Le moteur HTTPS et la détection interbibliothèques ont été validés par les essais réels de 0.6.1 ; le nettoyage 0.6.2 est testé localement, pas encore sur un nouveau build HAOS. La 0.7.0 passe 67 tests hors ligne ; vérifier la connexion myULiège en diagnostic avant d’activer le planning. Le code historique Windows reste disponible dans l'historique Git, mais n'est plus inclus dans l'application.

## Programmations ponctuelles

Dans les options de l'application, modifier `scheduled_jobs` (la liste est vide par défaut). Le mode `schedule` est nécessaire. Les jours récurrents peuvent tous rester décochés si la liste comporte des tâches. Modifier les options et redémarrer l'application. Exemple illustratif :

```yaml
scheduled_jobs:
  - at: "2026-12-10 07:30"
    date: "2026-12-10"
    start: "09:00"
    end: "18:00"
    seats: "https://bookit.lib.uliege.be/seat/159820, https://bookit.lib.uliege.be/seat/171974"
```

Les deux IDs de cet exemple sont des places déjà testées, mais ne correspondent pas nécessairement à deux places voisines ; remplacer par les liens officiels de tes places préférées. Un numéro affiché sur la chaise (p. ex. ROUGE-060) n'est pas l'identifiant d'URL. Ne pas déduire un ID par incrément.

- `at` : date et heure de déclenchement en heure belge. `date` : date réellement réservée, de J à J+4 du déclenchement ; J+4 à partir de 21 h. `start/end` : plage intégrale souhaitée, début après le déclenchement. 50 programmations au maximum, 8 places par tâche.
- La liste est parcourue dans l'ordre. Seule la grille de disponibilités est consultée pour une place indisponible ; une fois une place libre choisie, un seul panier et une seule confirmation. Si la place ou le protocole est ambigu, si Bookit refuse la demande, signale une limite ou si la confirmation est incertaine, arrêt sans autre tentative. Aucun contournement des règles.
- Une programmation ponctuelle a un verrou de tentative distinct. Le verrou de confirmation par date reste commun à tous les modes et à toutes les places. Pas de rattrapage après 60 secondes. Les tâches ponctuelles sont prioritaires si une tâche récurrente tombe dans la même fenêtre. Les rapports et les états des tâches sont visibles dans l'interface. Les anciennes tâches peuvent être retirées de la configuration ; cela ne supprime pas les réservations enregistrées.

## Historique et check-in

L'historique lit les fichiers de confirmation déjà présents dans `/data/bookit/bookings`. Il n'est pas effacé lorsque les rapports sont purgés. Une confirmation réussie ne prouve pas qu'une réservation est encore active : le programme ne synchronise ni annulations externes, ni réservations réalisées ailleurs. Les résultats incertains restent protégés.

Dans l'interface privée, saisir le code reçu par e-mail pour la réservation confirmée correspondante. Le champ accepte 1 à 32 lettres, chiffres et tirets ; vide pour supprimer. Les codes sont conservés dans `/data/bookit/checkin_codes` (fichiers 0600, non chiffrés ; protéger les sauvegardes HAOS), jamais inclus dans les rapports JSON. Le bouton ouvre le [check-in officiel](https://bookit.lib.uliege.be/r/checkin) sur l'appareil présent à la bibliothèque. Le règlement ULiège exige de confirmer sa présence à l'arrivée, dans les 30 minutes suivant le début de la réservation ; la place est sinon libérée. Aucun essai de codes d’autres réservations. Le check-out reste manuel. Voir ci-dessous pour le check-in automatique facultatif.

Une intégration mail future devra associer un message Bookit authentique à la réservation exacte (date, créneau, place), ne transférer que les informations nécessaires et conserver les secrets localement. Elle n'est pas encore implémentée.

## Recherche SSO et chronométrage

Voir [les notes de recherche](../SSO_RESEARCH.md). La connexion directe myULiège précède la réservation ; le relais LibAuth reste actuellement après le panier. La piste rendez-vous n'est pas intégrée. Le cumul HTTP mesure les en-têtes, pas toute la lecture réseau. `checkpoint_ms` et `checkpoint_count` comptabilisent les sauvegardes précédant celle qui écrit ces champs ; la toute dernière écriture n'y figure pas. La télémétrie n'analyse plus les corps de réponse ; en cas de problème réel, utiliser une capture filtrée à part.

### Diagnostic du check-in (0.7.1)

La fenêtre affichée est de 10 minutes avant à 30 minutes après le début du créneau (indication utilisateur). Le bouton de simulation évalue le créneau au début prévu, utilise le code associé à la réservation uniquement comme condition de présence de la donnée, et analyse une réponse fictive. Aucune requête HTTP réelle et aucune modification du statut de réservation. La confirmation réelle reste effectuée par le portail Bookit sur l’appareil présent. La future intégration Home Assistant devra utiliser une présence réelle, récente et vérifiable. Aucun check-out automatique.

### Localisation Home Assistant et test HTTP (mode GPS, introduit en 0.7.2)

- Dans Configuration HAOS, `location_entity` : identifiant exact `device_tracker.xxx` de ton appareil personnel. La permission `homeassistant_api` permet la lecture de cette entité via le proxy Supervisor ; le jeton interne ne quitte jamais ce proxy.
- Dans l’interface privée, **Vérifier la localisation HA** indique si la position est exploitable, sans afficher ni conserver ses coordonnées. La source doit être GPS, âgée de 120 s au maximum et précise à 50 m au maximum. Le cercle d’incertitude doit tenir dans un rayon local de 120 m autour du point de référence CHU ; ces seuils sont des choix conservateurs de l’application, pas les paramètres de Bookit. Si la localisation n’est pas disponible, utiliser le portail officiel à l’arrivée.
- **Tester le POST HTTP local** lance un vrai serveur HTTP temporaire sur 127.0.0.1 et envoie un POST encodé en formulaire avec les coordonnées de référence et un code fictif. Il vérifie le contrat et le traitement de réponse. Il ne teste pas le serveur Bookit et ne modifie aucun statut réel.
- `auto_checkin: true` + mode `schedule` active le check-in réel dans la fenêtre −10/+30 min, uniquement si une réservation confirmée contient l’identifiant d’implantation CHU vérifié (878), son propre code et une position GPS récente réellement fournie par HA. Les anciennes réservations sans implantation enregistrée restent manuelles, sauf la place exacte 159820 précédemment vérifiée au CHU. Aucun code ni coordonnées ne sont conservés dans le journal ; le résultat est dans `checkin_results`. Une seule tentative persistante, même après redémarrage. En cas d’incertitude ou refus, vérifier Bookit manuellement. Aucun check-out automatique.
- Le bouton **Faire le check-in réel** (en mode GPS, appareil requis) permet un test de production sur place, avec la même vérification de présence et le même verrou que le planificateur. Saisir `CHECKIN` explicitement. Les coordonnées simulées ne sont jamais utilisées dans ce parcours.
- Cette intégration HAOS et le POST de production doivent encore être validés en conditions réelles. Un appareil sans localisation exploitable ne déclenche pas de check-in automatique.

### Source de localisation (0.7.3)
Le mode `gps` reste le défaut. Pour le mode `fixed`, renseigner `fixed_latitude` et `fixed_longitude` en degrés décimaux et laisser `location_entity` vide. La restriction CHU et le périmètre local restent actifs. Les coordonnées fixes ne prouvent pas la présence réelle : ne les utiliser en production que si cette méthode est autorisée et si l'utilisateur est effectivement sur place. Redémarrer après configuration. Le mode `schedule`, `auto_checkin: true` et le code associé à la réservation restent requis pour le planificateur.


## Import des codes avec IMAP Home Assistant (0.7.4+, correctif 0.7.5)

1. Dans Gmail, classer les confirmations Bookit dans le libellé `bookit` (les messages peuvent être archivés).
2. Dans l’intégration IMAP de Home Assistant, surveiller le dossier `bookit` avec la recherche `ALL`. Activer le push. Ne pas inclure le texte intégral ni les en-têtes dans les événements.
3. Coller ce modèle de données personnalisées dans les options IMAP :

```jinja2
{% if 'Réservation effectuée' in subject %}
  {{ {
    'type': 'bookit_reservation',
    'code': text | regex_findall('Code de check-in/check-out:\\s*([A-Z0-9]{3,8})'),
    'lieu': text | regex_findall('Lieu\\s*:\\s*([^\\r\\n]+)'),
    'horaire': text | regex_findall('Heure et jour\\s*:\\s*([^\\r\\n]+)')
  } | to_json }}
{% else %}
  {{ {} | to_json }}
{% endif %}
```

4. Activer `mail_import_enabled: true` dans la configuration du module puis redémarrer. Le tableau de bord affiche l’état de l’écoute WebSocket et le dernier résultat. Aucun second mot de passe de messagerie. Le dossier est comparé sans distinction de casse (Bookit, bookit). Le compteur des événements reçus et le motif du dernier rejet facilitent le diagnostic. Facultatif : `mail_entry_id` limite l’écoute à l’identifiant `entry_id` vu dans l’événement ; par défaut aucun filtre supplémentaire.
5. Lorsque l’écoute est active, transférer à nouveau une confirmation authentique correspondant à une réservation locale future dont le code manque. Le code est enregistré dans le fichier privé existant de la date, sans être ajouté aux rapports. Un code déjà enregistré n’est jamais écrasé par l’import.

L’import reconnaît le dossier exact `bookit`, le sujet de confirmation, l’événement initial et les données `custom` (objet ou JSON). Il exige une réservation confirmée de Santé–CHU, la date et les heures exactes ainsi que la place correspondante. Les deux places historiques connues sont reconnues directement ; pour les autres, un GET public limité de leur page vérifie la place et l’implantation, sinon la saisie manuelle reste disponible. L’import ne crée pas de réservation, n’effectue pas de check-in, ne confirme pas une transaction incertaine et ne lit pas rétroactivement les messages reçus pendant une interruption. Réémettre un mail de confirmation si nécessaire. Pour les réservations manuelles non enregistrées et les annulations, vérifier Bookit manuellement. Le traitement réel des e-mails et des pages de nouvelles places doit encore être validé sur HAOS.

**Confidentialité :** le bus d’événements HA peut exposer le code aux utilisateurs administrateurs et au Recorder. Exclure `imap_content` du Recorder dans `configuration.yaml` (fusionner avec la configuration existante), avant d’activer l’import :

```yaml
recorder:
  exclude:
    event_types:
      - imap_content
```

Cette exclusion ne purge pas les anciens événements. Ne pas publier de capture, d’événement brut ou de code. Utiliser une localisation GPS réelle pour le check-in automatique. Documentation officielle : https://www.home-assistant.io/integrations/imap/ et https://developers.home-assistant.io/docs/apps/communication/.
