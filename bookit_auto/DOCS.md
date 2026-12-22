# Configuration

Les options HAOS historiques ont été retirées. Migrer une version 0.x via beta.1–beta.3 avant d’installer beta.4. Utiliser ensuite l’interface Ingress pour tous les réglages métier. Vérifier la configuration et activer explicitement le planning après migration. Les autres comptes sont ajoutés en pause. Les données restent dans `/data/bookit` ; protéger ce volume et les sauvegardes. Le check-in automatique propose le GPS récent ou les coordonnées de la bibliothèque réservée, configurées une fois par lid en mode explicite. Une position fixe ne prouve pas la présence effective. Check-out individuel et annulation future disponibles dans les conditions décrites au README ; remplacement de réservation à venir. Voir le README et MIGRATION du dépôt.

### Moteur asynchrone (beta.25)

Le parcours de réservation utilise HTTPX sur une boucle asyncio, sans processus par compte. Dans Réglages, choisir une limite globale de 1 à 12 opérations simultanées (4 par défaut). Les fichiers, codes, profils, identifiants et réglages existants sont conservés. Augmenter progressivement après validation réelle. Les tâches hors réservation gardent leur fonctionnement isolé.

### Import IMAP direct (beta.24)

Dans Réglages, activer le client Gmail direct, configurer la boîte et le dossier dédié, puis vérifier la dernière lecture dans Diagnostics. Les installations qui utilisaient déjà le client direct conservent leurs réglages. L'intégration IMAP Home Assistant, son template et son identifiant ne sont plus utilisés par Bookit Auto. Les codes, références et messages déjà importés sont conservés. Une fois la lecture directe validée, supprimer l'intégration HA uniquement si aucun autre usage n'en dépend.

### Alertes et historique

L'accueil et Diagnostics montrent les incidents non effacés des sept derniers jours,
tous comptes confondus. Effacer une alerte (ou toutes les alertes) mémorise cet
acquittement sur le volume persistant : les nouveaux incidents restent signalés.
Les rapports JSON originaux restent consultables et exportables suivant la rétention
habituelle, ainsi que les réservations, codes et protections anti-double soumission.
Un créneau incompatible lors d'une demande manuelle sans incident technique ne
déclenche pas d'alerte rouge. Les reprises en cours restent visibles jusqu'à leur
résultat ; le calendrier conserve le dernier résultat du jour.

### Horaires réels de réservation

Pour les réservations automatiques et immédiates, si l'intervalle exact n'est
pas disponible, les bornes peuvent être limitées au premier et dernier
créneau proposés par la grille Bookit. Exemple : 08:00–22:00 devient
08:30–22:00 si la grille cohérente ne commence qu'à 08:30. Toutes les lignes
de la grille, y compris réservées ou en attente, définissent ces bornes.
Une grille vide, trouée, ambiguë ou contradictoire ne permet pas cet ajustement.
Le programme n'écourte jamais une demande pour contourner une ligne occupée,
et ne réserve pas d'heures supplémentaires. Le créneau exact de surveillance
reste inchangé. Le planning d'origine reste enregistré ; les heures effectives
sont enregistrées dans la réservation et détaillées dans les diagnostics.
