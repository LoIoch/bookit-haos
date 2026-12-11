# Feuille de route — après la candidate 0.8.0

Ce document liste des propositions **non implémentées** (sauf contrôles déjà ajoutés explicitement dans le changelog). Priorité P0 = préalable au déploiement ; P1 = fiabilité ; P2 = confort. Coût relatif : faible, moyen, élevé.

| Priorité | Évolution | Bénéfice | Coût / risque / condition |
|---|---|---|---|
| P0 | Exécuter CI, audit des dépendances et build HAOS sur les architectures supportées | Confirmer les nouveaux pins, permissions, démarrage et intégration Supervisor | Moyen ; environnement HAOS requis, aucun vrai checkout |
| P0 | Vérifier les règles de Bookit et la fiabilité du GPS ; évaluer le mode fixe | Éviter de confondre une configuration avec une preuve de présence | Faible à moyen ; choix de l’utilisateur, ne jamais contourner une restriction de présence |
| P0 | Tester restauration et arrêt/redémarrage avec données fictives | Vérifier conservation des gardes et absence de rejeu | Moyen ; snapshots isolés, pas de réactivation automatique |
| P1 | Réconciliation en lecture seule des confirmations et annulations, si API autorisée | Résoudre un état incertain sans double action | Élevé ; ne pas scraper davantage sans nécessité ni autorisation ; aucune libération de garde automatique sans preuve |
| P1 | Import IMAP durable, déduplication et reprise après déconnexion | Moins de codes perdus lorsque HA est arrêté | Moyen ; confidentialité, politique de rétention, source authentifiée et sémantique du rapprochement à valider |
| P1 | Délais globaux, arrêt propre et priorités à échéance | Prévenir la famine du check-in par un job lent | Moyen à élevé ; ne jamais annuler puis rejouer un POST incertain |
| P1 | Détection robuste de la fraîcheur réelle du fix GPS | Réduire les décisions sur un état ancien | Moyen ; dépend du traceur, des attributs disponibles et de la politique Bookit |
| P1 | Identité du compte dans les métadonnées locales et procédure de changement | Éviter mélange d’historique ou état de garde incohérent | Moyen à élevé ; migration explicite, conservation des gardes, aucune double soumission |
| P2 | Entités HA en lecture seule, événement/notification sur état incertain | Automatisations natives et visibilité sur dashboard HA | Moyen ; définir API stable et ne pas exposer codes ni identifiants |
| P2 | Configuration assistée des profils/jobs dans l’UI | Diminuer erreurs YAML | Moyen ; Supervisor reste source de vérité, ne pas introduire deux configurations concurrentes |
| P2 | Rétention configurable et diagnostics expurgés | Réduction du stockage et de l’exposition des données | Moyen ; ne jamais purger les preuves nécessaires aux gardes actives |
| P2 | Tests de bout en bout avec serveur Bookit simulé et fixture HTML anonymisée | Détecter dérives du protocole et de l’interface | Moyen ; maintenance des fixtures, aucun secret réel |
| P2 | Revoir une migration vers SQLite seulement si nécessaire | Transactions et reprise de file durable | Élevé ; coût et risque actuellement disproportionnés |

## Séquence proposée

1. Valider la candidate en `idle`, sans opérations réelles ; traiter toute défaillance de CI/build en premier.
2. Après validation locale, décider des évolutions métier qui requièrent un choix : politique de présence, réconciliation des annulations, changement de compte et rétention. Conserver les protections tant que la décision n’est pas établie.
3. Ajouter uniquement les fonctionnalités HA natives apportant une valeur mesurable, sans réécrire le moteur pour le principe.
