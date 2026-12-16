# Bookit Auto — suite du projet

Le moteur doit effectuer des réservations réellement souhaitées, avec l'accord du titulaire. Aucune confirmation incertaine ne doit être rejouée tant que son état n'est pas réconcilié avec Bookit. Le service reste seul décisionnaire pour les limites, créneaux, délais et confirmations.

## Étape 1 — fiabilité (beta.10, implémentée ; validation sur HAOS à effectuer)

- Reprises de préparation rapides, puis reprises complètes persistantes à 30 et 60 secondes, fenêtre totale de 5 minutes. État de récupération conservé sous les verrous de planification existants.
- Résultat explicite par place : occupée (chevauchement marqué par la grille), en attente, non vérifiée, exception technique. Aucun résultat « pris par quelqu'un d'autre » inféré d'une grille vide.
- Ordre des favoris, nouvelles vérifications et protection d'une seule soumission réelle par compte/date. Pas de relance contre un refus explicite, une limite, un Retry-After ou une identité incohérente. Pas de rejeu d'une ancienne tentative.
- Codes en haut de l'accueil, diagnostics IMAP hors accueil ; erreurs visibles y compris après réussite.
- Vérification réelle à l'ouverture, chronométrage et analyse des rapports de plusieurs comptes. Aucun test hors ligne ne peut garantir disponibilité, fonctionnement serveur ou réseau réel. Un processus totalement bloqué ne fait pas l'objet d'un arrêt arbitraire pendant une soumission.

## Étape 2 — UX centrée sur le calendrier et réservation immédiate (beta.11, implémentée ; validation sur HAOS à effectuer)

- Le calendrier doit être le point d'entrée unique pour voir et modifier les intentions par date, supprimer une intention et voir l'état réel connu, la place, les horaires, le code et l'état de check-in. Préremplissage hebdomadaire sous une action compacte, plutôt qu'un second planning redondant.
- Le bouton « Réserver maintenant » doit demander uniquement la date du créneau, l'heure de début/fin et les places souhaitées. Vérifier la fenêtre réellement ouverte (J+4 à partir de 21 h), consentement et état des gardes. Appliquer le même moteur de reprises, sans occuper un travailleur pendant le délai ; sauvegarder l'intention explicite pour récupération bornée. Éviter la programmation d'une heure de lancement pour de nouvelles réservations ponctuelles ; conserver les anciennes tâches déjà saisies jusqu'à exécution ou retrait.
- Calendrier : différencier annulation d'une intention locale et annulation réelle sur Bookit, afficher explicitement les opérations en cours/échouées. Comptes et préférences distincts, horaire global dans Réglages.
- Limiter les redondances, garder l'accueil centré sur les codes et prochaines réservations ; détails techniques et IMAP dans Diagnostics, avec lien direct puis export tous comptes. Les tests fonctionnels HTML et métier hors ligne sont faits ; vérifier le rendu bureau/mobile sur HAOS, pas uniquement HTML généré.

## Étape 3 — gestion d'une réservation existante

- Étudier les captures authentiques des parcours de check-out de présence et d'annulation, distincts du POST de confirmation de réservation nommé `checkout`. Vérifier les méthodes, le contrôle d'identité/réservation, les réponses positives, les conséquences (une annulation peut libérer immédiatement la place), la politique du service, l'état après erreur et les possibilités d'une modification officielle.
- Développer une lecture fiable des réservations réelles sous authentification si le parcours officiel le permet. Réconcilier une confirmation incertaine à partir de preuves (confirmation Bookit ou mail exact), jamais en supposant qu'une absence de réponse signifie un refus.
- Ne pas annuler ou faire le check-out d'une réservation valide avant de savoir ce que le flux officiel permet ; proposer une modification directe si disponible. Si seule annulation + nouvelle réservation est possible, expliquer le risque réel de perte et demander une confirmation explicite, vérifier la réponse, protéger chaque opération avec son propre journal durable. Ne pas faire de « réservation » temporaire anonyme pour empêcher d'autres usagers de réserver pendant un remplacement.
- Adapter la gestion historique/code IMAP aux versions d'une réservation. Ne pas effacer l'ancien verrou ou code pour permettre une nouvelle soumission sans preuve de l'annulation effective et de la politique de réservation du service.

## Étape 4 — optimisation mesurée et surveillance de disponibilité (surveillance initiale beta.12, créneau en cours beta.13 et séries persistantes beta.14 implémentés ; validation HAOS à effectuer)

- Analyser les traces réelles des échanges avant et après ouverture. Le test réussi beta.7 du 15 décembre comporte 18 réponses HTTP : deux de préparation avant ouverture, quatre appels publics (grille, ajout, mise à jour, temps/redirection), onze échanges du parcours Bookit/SSO et une confirmation. Les appels publics de grille/panier ne transmettent pas les cookies du compte Bookit. Le titulaire confirme que la page officielle indique un blocage temporaire avant connexion. La durée et l’identité du détenteur ne sont pas prouvées par nos traces. Depuis beta.11, une occupation constatée après une tentative panier peut donc être notre propre blocage ; elle n’est plus classée comme occupation concurrente certaine. Aucun ancien panier n’est restauré. Ne pas supposer que tous les jetons peuvent être anticipés/cachés.
- Vérifier les requêtes strictement nécessaires et mesurer les gains réels ; le moteur saute déjà la mise à jour du panier si la durée obtenue est exactement celle demandée. Optimiser uniquement les étapes vérifiées, sans court-circuit de l'authentification ou de limites.
- Depuis beta.14 : demande visible et modifiable, ouverture de bibliothèque saisie explicitement (08:00 prérempli), aucun scan avant le jour choisi, séries à ouverture + 30 min puis toutes les 30 min, au plus cinq passages séquentiels espacés de cinq secondes après chaque passage dans une fenêtre bornée ; jusqu’à 100 préférences. Journaux de cycle de vie et des passages. Les heures de libération des absents sont une hypothèse fournie par le titulaire ; validation réelle HAOS à effectuer.


## Étape 5 — banc de diagnostic HAOS ↔ GitHub (idée à étudier)

- GitHub pourrait servir de file d'attente et de retour de résultats : demandes structurées avec type de test autorisé, identifiant unique, expiration, version et paramètres bornés. HAOS récupère les demandes explicitement approuvées, exécute uniquement des tests prédéfinis et publie le résultat expurgé.
- Commencer par les tests unitaires hors ligne, vérifications de version et de connectivité, mesures d’étapes non mutantes et rapports de diagnostic déjà générés. Les tests de parcours avec réservation, annulation ou checkout nécessitent une approbation explicite du titulaire pour chaque opération réelle. Pas de code arbitraire, shell distant, URL arbitraire, proxy de requêtes ni contournement des règles du service. Pas de test réseau pendant la réservation critique.
- Dépôt privé séparé ou canal équivalent, jeton spécifique de moindre privilège conservé uniquement sur HAOS, aucun identifiant, cookie, secret, code de réservation, capture HAR brute, e-mail ou historique nominatif publié. Redaction et contrôle strict des fichiers, durée de conservation limitée, journal local et interrupteur désactivé par défaut.
- Étudier une solution de CI locale isolée si nécessaire, sans exécuter automatiquement du code modifié dans le module de production. Aucune intégration GitHub distante activée dans cette bêta.

- Beta.13 : le titulaire confirme que la demi-heure en cours peut être réservée tant qu’elle n’est pas terminée. Application de cette borne à la surveillance et au moteur immédiat, sous réserve de la grille réelle. Le check-in reste soumis au code, à la présence effective et aux réglages.
