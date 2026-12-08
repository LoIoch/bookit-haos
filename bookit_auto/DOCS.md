# Bookit Auto ULiège — guide d'utilisation

## Installation et mise à jour

Ajouter le dépôt GitHub `https://github.com/LoIoch/bookit-haos` dans le magasin d'applications de Home Assistant, puis installer Bookit Auto ULiège. Le premier build intègre les dépendances Python. Aucun Samba, SSH, HACS ni navigateur requis.

Pour passer de 0.6.1 à 0.6.2, utiliser **Mettre à jour**, sans désinstaller. Les clés de configuration utiles sont inchangées, ainsi que `/data/bookit`. Les trois anciens identifiants techniques `equipment_id`, `group_id` et `location_id` ne sont plus requis ; ils sont ignorés si une ancienne configuration les contient encore. Si le Supervisor signale des champs obsolètes, enregistrer les options sans ces champs. Les rapports et verrous ne sont pas supprimés. Le build et la migration sur HAOS doivent être vérifiés après mise à jour.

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

Exemple : mardi à 21 h, J+4 correspond au samedi. Si samedi n'est pas coché, aucune tentative. Les plages doivent correspondre aux heures d'ouverture et aux créneaux disponibles. Il n'y a pas de réservation de remplacement si la plage exacte est indisponible. Après changement des options, redémarrer l'application. Activer le démarrage automatique pour une planification permanente.

La détection extrait les identifiants de place, équipement, groupe et localisation depuis la page publique Bookit. Une autre zone de Santé-CHU et une autre bibliothèque ont été testées avec succès sur HAOS (0.6.1). Une correspondance ambiguë ou non reconnue arrête le moteur, sans recherche brute ni réservation d'une autre place. Seule ROUGE-059 (159820), dont les valeurs sont connues, dispose d'un secours limité si la page officielle correspond mais ne fournit pas de correspondance unique exploitable (zéro candidat, jamais plusieurs). La grille, le panier et l'URL de retour restent vérifiés avant confirmation.

## Tableau de bord et tests

Cliquer sur **Ouvrir l'interface web**. Le tableau de bord affiche les réglages non sensibles, la prochaine réservation, les derniers résultats, les temps par étape et l'historique téléchargeable.

Dans **Test manuel immédiat**, renseigner une place, une date (aujourd'hui à J+4) et une plage future. Deux possibilités :

- **Diagnostic sans confirmation** : teste la grille, le panier et l'authentification ; le panier peut bloquer temporairement un créneau, mais aucun checkout définitif n'est envoyé.
- **Réserver réellement** : saisir `RESERVER` et cliquer explicitement. Cette réservation est réelle. Pour un essai, choisir un créneau autorisé et nécessaire ; annuler via Bookit ou son e-mail si le créneau ne sera pas utilisé.

Les tests manuels ne modifient ni la place habituelle ni le planning. Une seule opération à la fois, aucun test manuel dans les dix minutes précédant une ouverture planifiée. Le verrou de confirmation est commun à tous les modes et à toutes les places pour une date donnée, même après annulation externe ; choisir une date distincte d'une prochaine réservation planifiée. Le programme ne peut pas vérifier les réservations faites hors de cette application.

## Planification et sécurité

- Préparation 30 secondes avant l'heure choisie ; aucune consultation de la grille cible avant cette heure. Démarrage possible jusqu'à 60 secondes après, sans rattrapage ultérieur. Une tentative planifiée au maximum par jour.
- Jusqu'à deux nouvelles consultations de grille, après 3 puis 5 secondes, uniquement si les créneaux manquent ou sont inconnus dans les 20 premières secondes. Aucune répétition en cas d'occupation explicite, d'erreur HTTP ou de refus du serveur. Aucun panier ni checkout rejoué.
- Une soumission de mot de passe par exécution. Si le service demande un second LDAP, un MFA ou un consentement nouveau/inattendu, arrêt. En mode planifié, cache de plus d'une heure non réutilisé. Cookies sauvegardés dès la connexion validée, même si le créneau est indisponible.
- Une seule confirmation possible par date grâce au verrou persistant ; si la réponse est perdue ou inconnue, vérifier le compte Bookit, ne pas relancer ou effacer le verrou avant vérification. Pas de check-in automatique.
- Les règles de réservation, disponibilités et limitations Bookit sont toujours respectées ; aucun contournement.

Le mot de passe est masqué dans l'interface HAOS, mais accessible au programme dans `/data/options.json`. Protéger cette configuration et ses sauvegardes. Les cookies SSO autorisés sont chiffrés avec Fernet et une clé dérivée du mot de passe ; un administrateur ayant accès à la configuration et au cache pourrait les déchiffrer. Aucun cookie de panier Bookit n'est conservé.

Les rapports sont écrits progressivement dans `/data/bookit/reports/`, avec le dernier rapport dans `/data/bookit/last-report.json`. `complete: false` signifie exécution interrompue ou en cours. Les champs `elapsed_ms`, `duration_ms` et `http_elapsed_ms` distinguent temps global, étapes et réponse HTTP (jusqu'aux en-têtes). Le tableau de bord est accessible uniquement via Ingress ; les actions POST manuelles exigent un jeton de sécurité. Aucun envoi automatique de rapport. Vérifier tout rapport avant partage.

## Développement et validation

`python -m unittest discover -v` depuis `bookit_auto/core` après installation des dépendances. Les tests ne contactent pas les serveurs et ne réservent aucune place. Le moteur HTTPS et la détection interbibliothèques ont été validés par les essais réels de 0.6.1 ; le nettoyage 0.6.2 est testé localement, pas encore sur un nouveau build HAOS. Le code historique Windows reste disponible dans l'historique Git, mais n'est plus inclus dans l'application.
