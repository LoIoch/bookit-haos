# 1.0.0-beta.25

- Moteur de réservation asynchrone natif (asyncio + HTTPX), un seul processus pour les réservations concurrentes ; sessions et contexte de place isolés, règles et reprise partagées avec le parcours synchrone historique.
- Réglage global de concurrence de 1 à 12 (4 par défaut) ; comptes et données existants conservés, tâches auxiliaires toujours isolées et bornées.
- Accès disque et dérivation de clé des sessions hors boucle, clé dérivée une seule fois par opération, traces et états durables conservés avant et après la confirmation.
- 346 tests hors ligne réussis, dont le scénario complet sur douze comptes, authentification/consentement, panier, confirmation, reprise et refus. Le benchmark simulé montre environ 1,21 s pour 12 parcours contre 1,02 s pour un seul avec 50 ms de latence artificielle par échange. Aucune opération réelle envoyée ; validation sur HAOS et Bookit encore nécessaire.

# 1.0.0-beta.24

- Import IMAP direct Gmail comme unique source automatique : retrait de l'écouteur d'événements Home Assistant, des réglages d'entrée IMAP et du template. Le client lit tous les nouveaux UID, indépendamment des arrivées simultanées.
- Migration non destructive : codes, historique, file d'import, références de réservation, configuration directe et curseur conservés ; reprise de la permission de transfert existante. Les installations qui utilisaient uniquement IMAP HA doivent configurer le client direct.
- Bouton de synchronisation dans Diagnostics, lecture demandée après réservation confirmée ou incertaine, cadence normale d'une minute ; fenêtre critique de réservation et backoff maintenus. Lecture seule et diagnostics sans corps de mail ni secrets.
- 334 tests hors ligne réussis, notamment migration et import groupé multi-compte. Validation réelle sur Gmail/HAOS encore à faire. Aucune modification de la configuration de Home Assistant elle-même.

# 1.0.0-beta.23

- Check-out réel explicite d'une réservation en cours depuis l'accueil ou le calendrier, avec le code de réservation existant ; vérification préalable du formulaire officiel, sans utilisation de coordonnées fictives ni connexion au compte.
- Confirmation vérifiée par la réponse de Bookit (place, début du créneau, date du départ) ; état individuel durable distingué de l'annulation, historique et code conservés, statut MQTT actualisé. Aucune nouvelle tentative automatique après soumission incertaine.
- Rapport de check-out expurgé et incident visible à l'accueil si la réponse n'est pas certaine. Si Bookit exige e-mail ou localisation, le parcours officiel reste nécessaire.
- 330 tests hors ligne réussis ; la réponse de la nouvelle capture a également été validée localement. Aucun check-out ni réservation réelle envoyé par les tests. Le remplacement de place reste à réaliser.

# 1.0.0-beta.22

- Préférences de places par date dans le calendrier : ordre persistant, reprise, défaut des nouvelles demandes immédiates/surveillances, rétablissement indépendant des horaires et validation des conflits de places principales.
- Refus explicite de réservation chevauchante (HTTP 500 observé) distingué d'une réponse inconnue ; journal et diagnostic clairs, sans nouvelle tentative de la même opération.
- Analyse complémentaire de 906 échanges : 5 créations confirmées, 2 refus explicites, aucune référence officielle ou d'annulation retrouvée dans les confirmations de création. Le check-out depuis le menu de check-in est observé ; le parcours autonome est encore attendu.
- 319 tests hors ligne ; aucune réservation ou annulation envoyée pour ces tests. Validation réelle HAOS à poursuivre.

# 1.0.0-beta.21

- Exploite les captures d'annulation du 21 décembre : vérification de la page officielle et POST individuel uniquement, avec confirmation explicite dans le calendrier avant le début du créneau.
- Extrait le lien d'annulation et l'ID officiel de l'ICS concordant dans le client IMAP direct ; références chiffrées par réservation, jamais exportées.
- Enrichit les messages importés antérieurement via Home Assistant et relit une fois les sept derniers jours, sans écrire dans Gmail.
- Rapports d'annulation expurgés, refus et incertitudes distingués ; pas de check-in automatique sur une réservation dont l'annulation est incertaine.
- 308 tests hors ligne réussis ; deux pages et deux résultats réels de capture rejoués localement. Pas de POST de présence check-out ni de remplacement automatique avant capture et validation.

# 1.0.0-beta.20

- Supprime le verrou global par date pour les demandes immédiates, le planning et la surveillance ; retire le délai d'une minute entre demandes terminées.
- Enregistre chaque soumission séparément et conserve les fichiers historiques, codes, annulations et résultats de check-in ; les anciennes données restent lisibles.
- Rapprochement mail par réservation individuelle, sans attribution arbitraire si plusieurs enregistrements correspondent.
- Le coordinateur planifie les opérations et conserve leur état ; les refus du serveur restent terminaux et la même soumission incertaine n'est pas rejouée automatiquement.
- 300 tests hors ligne réussis ; validation réelle HAOS à poursuivre.

# 1.0.0-beta.19

- Rattrapage Gmail optionnel : lecture de la boîte centralisée en IMAP TLS, dossier sélectionné en lecture seule et `BODY.PEEK[]`, curseur durable UID/UIDVALIDITY, déduplication avec les événements Home Assistant. Récupération des messages des sept derniers jours concernant aujourd'hui ou plus tard. Configurer dans Réglages, sans modifier l'intégration HA actuelle.
- Lecture des corps MIME des confirmations, annulations volontaires et annulations pour absence ; rapprochement exact existant, aucun alias obligatoire. Les liens d'annulation et les codes ne sont pas exportés.
- Journal persistant des 3 000 dernières étapes IMAP (reçu/ignoré, doublons, attribution, traitement, erreurs et rattrapage), visible dans Diagnostics et exporté dans `mail-audit.json`.
- Évidence HTTPS étendue aux échanges du moteur de réservation et SSO, y compris le POST final : méthode, URL expurgée, statut, structure des champs et réponses HTML/JSON, noms d'en-têtes et empreintes HMAC des références explicites. Aucun cookie, valeur d'authentification, lien d'action exploitable ou corps SSO brut dans les rapports. Budget explicite ; traitement après la tentative.
- Aucun changement des transitions du moteur de réservation, de la fenêtre d'ouverture, ni des protections contre les soumissions multiples. Pas encore d'annulation/check-out piloté ni de corrélation automatique par ID : à valider sur de vraies réponses.

# 1.0.0-beta.18

- Ajustement des heures au premier/dernier créneau réellement proposé par une grille continue et sans ambiguïté, y compris les lignes occupées. Aucune réduction pour contourner une occupation.
- Horaires entièrement hors de la grille : résultat explicite, sans reprises inutiles si toutes les places ont été vérifiées.
- Horaires demandés et ajustés indiqués dans les diagnostics ; surveillance conservée sur son créneau exact.

# 1.0.0-beta.17

- Alertes individuelles ou globales effaçables durablement, sans supprimer les rapports, réservations, codes ni protections.

- Les créneaux indisponibles lors des réservations manuelles ne sont plus classés comme incidents techniques ; ancien index recalculé.

- Tentatives en cours uniquement dans le panneau de reprise ; historique des rapports repliable dans Diagnostics.


# 1.0.0-beta.16

- Place principale unique entre comptes : contrôle atomique lors de l’enregistrement, champ requis lors de l’ajout d’un compte et message d’erreur explicite. Les anciens doublons sont signalés en rouge ; le planning récurrent des comptes moins prioritaires est bloqué jusqu’à correction.
- Le coordinateur protège d’abord les premières places distinctes des demandes simultanées dont les horaires se chevauchent, puis filtre les alternatives. Quatre comptes aux places principales distinctes peuvent donc réserver en parallèle malgré une même liste d’alternatives. Les choix ponctuels identiques et alternatives communes restent arbitrés par priorité.
- À l’ouverture, seule la place principale est préparée à l’avance si son identité est vérifiable. Les autres places sont découvertes et testées dans l’ordre uniquement si le candidat précédent échoue. La courte revérification d'une grille d'ouverture non disponible reste autorisée pour le premier candidat, sans relancer les refus/limites.
- Tests hors ligne : quatre comptes avec 31 alternatives partagées, unicité et conflits hérités, horaires non chevauchants, refus HTTP explicite et absence de découverte des alternatives si la principale convient.

# 1.0.0-beta.15

- Panneau de surveillance unique en tête de la journée sélectionnée : état arrêté distinct, créneau explicite et ancienne vérification identifiée.
- Une surveillance en attente peut être éditée ou supprimée ; une surveillance terminée ou arrêtée peut être supprimée ou réactivée explicitement depuis ses paramètres préremplis. La réactivation crée une nouvelle demande et ne relance pas les anciennes tentatives.
- La suppression conserve les réservations, codes, protections de soumission et rapports ; une réservation liée en attente est arrêtée, une opération déjà en cours doit se terminer avant suppression. Les actions sur un ancien identifiant sont refusées.
- Tests hors ligne reproduisant une ancienne surveillance arrêtée de vendredi, édition/réactivation, suppression et protection contre les doublons.

# 1.0.0-beta.14

- Surveillance persistante visible dans le calendrier, l’accueil et les diagnostics, y compris avant le jour choisi et après la fin ; modification des horaires et places en attente.
- Première consultation le jour demandé, à ouverture de la bibliothèque + 30 min ; ouverture modifiable (08:00 prérempli), puis séries toutes les demi-heures, cinq passages au maximum à cinq secondes d’intervalle après chaque passage. Série bornée à 120 s avant nouvelle consultation de place, sans parallélisme, sans replay ; arrêt au premier créneau compatible ou refus/erreur.
- Jusqu’à 100 places en ordre de préférence dans les favoris, la réservation immédiate et la surveillance ; espaces, virgules, points-virgules, retours à la ligne. Validation explicite des doublons et IDs invalides, champ multiligne.
- Rapports JSON de cycle de vie et de chaque passage, avec dates, état, places consultées et résultats. Migration des surveillances actives sans abandonner la demande existante. Tests hors ligne sur 31 places, reprise, modification, cadence, limites et refus serveur.

# 1.0.0-beta.13

- Surveillance et réservation immédiate : accepte la demi-heure en cours si la grille officielle propose encore le créneau demandé (jusqu'au début + 30 minutes ou à la fin, selon la première échéance). Suppression du délai arbitraire de trois minutes avant début. La limite vaut aussi pour les reprises et la confirmation finale.
- Expiration de la surveillance après la dernière demi-heure acceptable, pas au début de celle-ci. Les anciennes demandes et gardes restent conservées.
- Check-in : réveil du routeur IMAP à la réception d'un nouveau message ; réveil de l’éligibilité après import ou saisie du code. Les contrôles d’identité, de présence, de consentement et de confirmation restent en vigueur ; affichage d'un rappel de check-in dû. Le mode Pause n’est pas modifié.
- Tests hors ligne sur les bornes : 9 h 01, 9 h 29 et 9 h 30. Le comportement réel du portail doit être validé sur HAOS.

# 1.0.0-beta.12

- Surveillance ponctuelle depuis le calendrier : début au plus tôt et au plus tard, fin fixe, favoris ordonnés. Une consultation initiale puis vérifications limitées le jour choisi vers :01 et :31.
- Vérification en lecture seule puis réservation réelle explicite via le même moteur et les gardes existants. Un seul créneau complet, pas de panier spéculatif. Arrêt sur confirmation, résultat incertain, refus/limite, échéance ou demande utilisateur.
- Journal persistant, reprise après redémarrage, limites par compte et installation, priorité aux réservations prévues ; affichage compact sur le calendrier et l’accueil. Les observations sont exportables dans Diagnostics après les opérations critiques.
- Tests ciblés hors ligne ; validation HAOS et comportement réel des libérations restent à vérifier.

# 1.0.0-beta.11

- Calendrier central : ajustements par date, anciennes demandes programmées, états des reprises, codes et liens officiels ; semaine habituelle repliable, favoris séparés. Pas de nouvelle programmation ponctuelle à une heure de lancement dans l’interface.
- Réservation réelle immédiate sur une date ouverte, même en pause, avec vérification de la fenêtre J+4 à 21 h, de l’intervalle, du consentement et des gardes. Journal local durable et mêmes reprises bornées ; retrait possible d'une demande en attente, pas d'une réservation déjà envoyée. Les réglages existants sont conservés.
- Panier : après une erreur et un état de grille occupé/en attente pour une place précédemment sélectionnée, possibilité de blocage temporaire propre au panier, non confirmée. Reprise bornée, pas de réutilisation d'anciens paniers et pas de deuxième confirmation. Journal conservé même après interruption.
- Accueil avec états des demandes dans les sept prochains jours, diagnostics de réception IMAP dans Diagnostics. Les modifications/annulations réelles et le check-out restent sur Bookit.
- Tests hors ligne supplémentaires. Validation sur HAOS et inspection visuelle réelle restent à effectuer.

# 1.0.0-beta.10

- Reprise complète persistante après anomalie temporaire ou interruption avant la confirmation : jusqu’à trois cycles (initial, +30 s, +60 s), fenêtre bornée à cinq minutes. Le verrou de planification devient un journal durable sans secrets ; les anciens verrous ne sont jamais rejoués. Remplacement d’un pool de processus défaillant et récupération après redémarrage dans la fenêtre. La soumission définitive reste strictement unique.
- Distinction entre chevauchement explicitement occupé, attente temporaire, disponibilités non vérifiables, refus et expiration. Reprise des alternatives, admission d’un lancement retardé et rapport du coordinateur si la fenêtre expire sans lancement.
- Réduction des pré-vérifications de places secondaires quand l’ouverture approche ; aucune suppression des étapes obligatoires du protocole Bookit.
- Accueil compact : sept jours avec codes directement visibles, historique repliable, incidents résumés ; détails IMAP et incidents dans Diagnostics/Réglages. État de reprise persistant visible dans Accueil/Diagnostics.
- 207 tests hors ligne. Réservation réelle et validation visuelle HAOS encore à faire ; refonte complète du calendrier, réservation immédiate et modification/annulation des réservations restent dans ROADMAP.md.

# 1.0.0-beta.9

- Reprise bornée de la préparation (grille/panier) après anomalies transitoires : maximum deux reprises, avec nouvelle grille et nouveaux checksums. Aucun rejeu SSO ou confirmation finale ; refus explicites, limites, créneaux occupés/en attente et Retry-After restent bloquants.
- Incidents récents de tous les comptes en rouge sur Accueil, y compris les réservations finalement confirmées ; résumés persistants après exécution. Statuts HTTP et types d’incidents réseau précisés.
- Calendrier mensuel par compte, prérempli par le planning habituel, exceptions et réservations ponctuelles. Ajustement des heures pour une date ou une tâche ponctuelle future, sans changer l’horaire hebdomadaire ni les dates protégées.
- Heure de déclenchement récurrente commune dans Réglages, reprise de l’heure du compte principal (21 h minimum) à la migration. Déclenchements ponctuels explicites conservés.
- 181 tests hors ligne, aucune réservation réelle effectuée pendant les tests.

# 1.0.0-beta.8

- Heure de première interrogation réglable à la seconde pour le planning récurrent et ponctuel (anciens horaires conservés). Deux reprises de grille uniquement, après 1 puis 2 secondes, lorsque la disponibilité n’est pas encore visible.
- Rapports détaillés et traitement des réponses publiques différés en RAM jusqu’à la fin de la tentative. Les verrous de soumission et le résultat métier restent durables ; une interruption brutale peut perdre le rapport en cours.

# 1.0.0-beta.7

- Journal enrichi des requêtes/réponses JSON publiques de disponibilité, panier et durée, avec masquage des secrets et limites distinctes par type. Aucun corps d’authentification SSO. Motifs des attentes du coordinateur et timestamps de soumission/démarrage des travailleurs. Aucun changement de la logique de réservation.

# 1.0.0-beta.6

- Diagnostics précis des réponses du panier (ajout, durée, mise à jour), raison de validation et structure limitée sans valeurs sensibles. Le protocole, les contrôles de disponibilité et la soumission unique restent inchangés.

# 1.0.0-beta.5

- Export ZIP global de tous les rapports de diagnostic conservés, séparés par compte, sans fichiers de configuration ni codes. Un manifeste indique les rapports invalides ignorés.

# 1.0.0-beta.4

- IMAP centralisé sans alias ni identifiant obligatoire : attribution par date, bibliothèque, place et heures exactes. File commune persistante, ambiguïtés isolées, transferts autorisables pour un dossier dédié.
- Options HAOS obsolètes retirées ; configuration uniquement via Ingress. Mise à niveau depuis une bêta déjà migrée. En mode fixe, coordonnées sélectionnées par lid de la réservation ; aucun check-in pour un site inconnu.

# 1.0.0-beta.3

- Codes visibles dans Accueil et Planning ; effacement explicite. Diagnostics IMAP, compatibilité mono-compte sans identifiant et configuration IMAP à chaud. Identifiant obligatoire pour le routage multi-compte.

# 1.0.0-beta.2

- Rétablissement du mode de check-in historique `fixed` dans les réglages par compte, opt-in. Coordonnées contrôlées dans le périmètre de la réservation ; mode CHU historique. Aucun changement de garde de soumission. Utiliser uniquement en présence effective.

# 1.0.0-beta.1

- Point d'entrée HAOS multi-compte ; exécuteur spawn borné à quatre processus ; priorité locale du compte principal, isolation des répertoires et sessions.
- Configuration graphique chiffrée dans SQLite ; migration une fois en pause, gardes de soumission historiques préservées.
- Nouveau tableau de bord, planning récurrent/ponctuel, exceptions, aperçu calendrier, favoris et consultation ponctuelle sans panier.
- File IMAP SQLite, trois sujets reconnus, rapprochement exact avec les réservations locales, annulations affichées sans effacer les gardes.
- Catalogue des implantations et validation de GPS réel, code manuel, liens officiels check-in/out. Le mode fixe historique est désactivé dans la nouvelle entrée de production.
- MQTT Discovery opt-in via service Core, quatre capteurs par compte ; pas de commandes sensibles.
- 22 tests de régression supplémentaires, benchmark synthétique, documentation et migration.
- Limitations : pas de check-out/annulation HTTP, de remplacement de place, de plan cliquable vérifié ni de reprise des messages IMAP non reçus. Version expérimentale.

# 0.8.0 — fiabilité et interface (expérimental)

- Planificateur : ignore les ouvertures déjà traitées, afin de laisser avancer le check-in.
- Écritures durables et exclusives partagées, import IMAP temporairement mis en attente, édition des codes sérialisée.
- Tableau de bord : prochain check-in, navigation, historique repliable, styles mobiles et alertes de verrou illisible.
- Configuration extraite, tests et CI. Aucun changement de format des données ou de slug.
- Dépendances cibles mises à jour ; build et tests avec les nouvelles versions de Requests/cryptography ainsi que validation HAOS réelle à effectuer.

# 0.7.5 — correctif IMAP
- Dossier Bookit accepté quelle que soit la casse, compteur des événements et motif de rejet sans données sensibles.
- Filtre facultatif par entry_id de l’intégration IMAP, vide par défaut.
- Régression testée hors ligne avec la structure réelle reçue, code fictif. Aucun changement de réservation ni de check-in.

# 0.7.4 — import des codes depuis IMAP Home Assistant
- Écoute WebSocket privée du dossier bookit, reconnexion automatique et indicateurs dans le tableau de bord.
- Association conservatrice à une réservation CHU confirmée (date, début, fin et place). Aucun écrasement de code existant.
- Aucun accès supplémentaire à Gmail, aucune modification du moteur de réservation ni du check-in.
- Validation réelle du flux IMAP sur HAOS à effectuer.

# 0.7.3 — source de coordonnées configurable
- Modes gps (par défaut) et fixed ; contrôles de plage et périmètre CHU conservés.
- Aucun appareil requis en mode fixed ; les coordonnées ne constituent pas une mesure de présence.
- Verrous, fenêtre et contrôle de réponse conservés. Validation réelle HAOS à effectuer.

# 0.7.2 — localisation HA et test HTTP

- Accès en lecture au tracker GPS explicitement configuré via le proxy HA. Contrôle de fraîcheur, précision et périmètre CHU, sans journalisation des coordonnées.
- Test de bout en bout HTTP sur serveur loopback avec données fictives ; pas de mutation Bookit.
- Check-in automatique optionnel désactivé par défaut, seulement pour une réservation CHU confirmée avec présence GPS réelle, code associé et fenêtre correcte. Verrou persistant avant la soumission et résultat sans données sensibles.
- Parcours de production et build HAOS à valider en situation réelle.

# 0.7.1 — validation locale du check-in

- Fenêtre de check-in de −10 à +30 minutes selon les indications utilisateur, affichée pour chaque réservation.
- Reconnaissance du succès `isCheckIn: true` avec formulaire de check-out et heure.
- Simulation hors ligne avec une réponse synthétique ; aucun envoi à Bookit, aucun changement de réservation. Le check-in réel reste effectué sur le portail officiel à l’arrivée.
- Aucun stockage du checksum de check-out, de coordonnées GPS ou de réponse HTML brute.

# 0.7.0

- Remplacement de MyUniCast par un module HTTP de connexion directe à myULiège ; suppression de la lecture des cours. Parcours vu dans Edge, adaptation à valider sur HAOS.
- Télémétrie légère : pas d'analyse HTML dans le hook HTTP, écritures groupées toutes les deux secondes et aux points critiques ; mesure des écritures précédentes.
- `scheduled_jobs` : dates et heures personnalisées, liste ordonnée de liens de places de secours, une seule transaction après disponibilité vérifiée. Le planning récurrent est conservé.
- Historique durable des réservations confirmées ou incertaines à partir des verrous existants ; affichage de la place effectivement choisie. Codes de check-in saisis manuellement et associés à la date confirmée, stockés localement, jamais exportés avec les rapports. Accès au portail officiel à l'arrivée, pas de localisation simulée ni d'essais d'autres codes.
- Notes de recherche SSO et pistes futures e-mail. Aucun changement de slug, aucun effacement des verrous ou rapports.
- 67 tests hors ligne (49 régressions + 18 nouveaux). Build HAOS et parcours réel non encore testés.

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
