# Notes de recherche — SSO ULiège / Bookit / LibAuth

État au 9 décembre 2026. Captures effectuées par le propriétaire du compte dans son navigateur, puis filtrées localement. Les captures, secrets, jetons et données personnelles ne sont pas publiés. Cette note distingue observations et hypothèses.

## Parcours établis

- La connexion myULiège commence par `GET https://my.uliege.be/accueil/`, puis `/mellon/login`, l'IdP `idp.uliege.be`, la sélection LDAP, et le formulaire officiel `loginuserpass`. Le retour SAML passe par `my.uliege.be/mellon/postResponse` puis `/accueil/` (HTTP 200). Pas besoin de consulter les cours MyUniCast. Ce parcours a été observé dans Edge vierge ; l'adaptation Python est nouvelle en 0.7.0 et doit être validée sur HAOS.
- Pour une réservation de place, la grille fournit les disponibilités et les checksums légitimes. L'ajout au panier est suivi de `/ajax/space/times` puis `/spaces/auth`. Bookit redirige vers `eu.libauth.com/linker` puis `/login/saml`. La première authentification passe par les IdP fédéré et universitaire ainsi que le consentement, le cas échéant. Le serveur fournit ensuite son propre token de retour Bookit. Le checkout reste une requête distincte.
- Capture passive du 9 décembre à 09:45 : requêtes 79 et 97, même route `/login/saml`. Dans la première, la réponse 303 redirige vers l'IdP fédéré ; dans la deuxième, directement vers Bookit avec un token. Les captures V2 confirment trois tokens différents, alors que les cookies de session LibAuth restent identiques. Une session LibAuth de courte durée peut donc éviter le nouveau relais IdP. Sa durée réelle n'est pas établie ; l'expiration navigateur d'un cookie n'est pas la durée de vie serveur.

## Tests sans panier et limites

| Test | Observation |
| --- | --- |
| GET `/spaces/auth` directement, avant et après connexion universitaire | HTTP 400, pas de redirection LibAuth |
| V3 : page de la place et grille chargées avant GET `/spaces/auth` | HTTP 400, pas de nouveau cookie LibAuth |
| V4 : demande d'initialisation sans bookings, puis champ vide | HTTP 400, même réponse de 16 octets, pas de nouveau cookie |
| V5 : lecture du message et examen du JS public | Message exact « Valeur invalide. » ; pas de route de connexion indépendante identifiée |

Ces refus montrent que les formes testées ne suffisent pas. Ils ne démontrent ni les règles internes de validation ni l'impossibilité d'un autre point d'entrée officiel. Aucun besoin de falsifier des checksums, de fabriquer des réservations ou d'essayer des tokens anciens.

## Piste rendez-vous (à garder pour plus tard)

Capture V5 `20261209_121343`, requêtes 175–195 : une autre route Bookit (masquée par le filtre), liée vraisemblablement à la prise de rendez-vous, utilise la méthode 21, au lieu de 12 pour les places. À la requête 176, réponse 302 vers LibAuth ; après SAML et consentement, le cookie d'authentification est établi et la requête 194 renvoie un token, suivi d'un retour Bookit HTTP 200 (195). Ce parcours ne contient pas le POST `/ajax/space/times` de réservation de place. Une déconnexion ultérieure invalide la session.

À vérifier : le parcours officiel exact, si les deux méthodes partagent une session LibAuth et si la connexion peut être initiée sans immobiliser de rendez-vous. Ne pas réserver ou annuler un rendez-vous inutile pour amorcer le SSO. Si une connexion officielle indépendante du panier est disponible et autorisée, la tester sans soumission de rendez-vous et comparer les cookies pseudonymisés. Piste désactivée en 0.7.0 ; aucun code ne tente de l'exécuter.

## Performances et décisions 0.7.0

Le rapport du 8 décembre à 21 h (0.6.2) confirmait à 21:00:12.067 : première grille vide, délai de réessai volontaire de 3 s, seconde grille disponible, SSO après création du panier. Le cumul de `requests.Response.elapsed` était de 2,160 s pour 17 réponses après ouverture ; ce nombre mesure le délai jusqu'aux en-têtes et non l'intégralité du réseau. La différence avec le temps total ne permet pas de mesurer à elle seule le coût des écritures. En 0.6.2, chaque événement provoquait deux écritures JSON atomiques avec fsync. La 0.7.0 réduit ces écritures et enlève l'analyse HTML superflue du hook de télémétrie, en conservant les validations de protocole et le verrou avant checkout. Elle mesure le temps des points de sauvegarde précédents. Pas de promesse de gain exact avant mesure HAOS réelle.

## Pistes futures

- Chercher un portail officiel de compte/gestion des réservations ou une intégration API LibCal autorisée par la bibliothèque. N'utiliser que les interfaces légitimes et les identifiants accordés.
- Pour les codes de check-in : import via une boîte de réception autorisée (règle de transfert limitée aux confirmations Bookit, ou intégration e-mail HA). Associer par date, heure et place ; ne jamais essayer un code d'une autre réservation. Respecter la présence réelle et les contrôles du portail officiel. Les codes restent locaux, pas dans les rapports ou le dépôt.
