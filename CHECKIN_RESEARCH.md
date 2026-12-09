# Check-in : observations du 9 décembre 2026

La capture V2 complète contient trois requêtes : consultation de la page officielle (200), check-in (200), check-out (200). Aucun cookie de session n'est observé. La réponse de check-in comporte `isCheckIn: true`, un champ `html` contenant notamment `form#s-lc-checkout-form`, et `time`. Le statut 200 seul ne confirme pas une opération. Le check-out renvoie un objet avec HTML et heure ; le statut 200 ne suffit pas pour en déduire une confirmation.

La fenêtre de −10 à +30 minutes autour du début est indiquée par l'utilisateur. L'automatisation réelle nécessite de conserver la vérification de présence. Le test local de la 0.7.1 ne contacte pas le serveur, ne simule pas de géolocalisation sur Bookit et ne modifie aucun statut réel. La réponse synthétique ne contient aucune donnée personnelle, aucun code ni checksum. Les codes restent associés à leur réservation, sans essais croisés.

À terme : détection de présence réelle par Home Assistant, sélection de la réservation confirmée correspondante, contrôle temporel, vérification de la réponse, et arrêt après une confirmation ou un résultat incertain. L'intégration e-mail et le check-out ne font pas partie de cette version.

## 0.7.2

La V2 confirme un POST formulaire `application/x-www-form-urlencoded` à `/r/checkin`, réponse JSON avec booléen explicite, HTML et heure. Le test HTTP loopback reprend les quatre champs avec des valeurs fictives, sans réservation réelle. Le mode de production lit exclusivement le tracker GPS configuré et conserve la fenêtre de présence et la confirmation unique ; pas de coordonnées fixes envoyées à Bookit.
