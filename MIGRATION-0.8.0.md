# Migration 0.7.5 → 0.8.0

## Avant toute mise à jour

1. Dans l’application actuelle, passer en `idle`, désactiver son démarrage automatique temporairement et redémarrer. Attendre la fin des opérations en cours (ne pas interrompre une confirmation). Si une tentative était incertaine, vérifier le compte Bookit, sans relancer.
2. Sauvegarder l’application et ses données avec le mécanisme de sauvegarde HAOS ; conserver la sauvegarde hors du dépôt Git. Les sauvegardes peuvent contenir identifiants, cookies et codes en clair.
3. Vérifier la CI sur la branche publiée et le build de l’image, puis installer d’abord en `idle`. Ne pas déployer cette candidate si les versions cibles ne peuvent être résolues ou si un contrôle échoue.

## Mise à jour

Publier la branche dans le même dépôt que l’installation existante. Dans le magasin HAOS, vérifier les mises à jour et installer 0.8.0 sans désinstaller. Les champs `username`, `password`, `mode`, `seat_url`, les profils, les jobs, IMAP et la localisation restent inchangés. Le slug `bookit_auto`, le port Ingress 8099 et les chemins `/data/bookit` sont identiques. Aucun convertisseur de fichiers nécessaire. Un essai local séparé utilise une autre identité d’application et d’autres données : éviter absolument deux planificateurs pour un compte.

Les fichiers `.lock`, `bookings/YYYY-MM-DD.json`, `checkin_results/YYYY-MM-DD.json`, `checkin_codes/YYYY-MM-DD.txt`, le cache et les rapports sont relus tels quels. L’import en attente n’est pas conservé au redémarrage ; les codes déjà enregistrés le sont. Les verrous illisibles sont désormais signalés ; ils ne sont pas supprimés. Les permissions anciennes ne sont pas migrées récursivement : contrôler les sauvegardes et accès au volume.

Vérifier la conservation de l’historique et des options, l’ouverture Ingress, la simulation check-in et le test HTTP local. Consulter [VALIDATION.md](VALIDATION.md) avant de remettre `schedule` ou `auto_checkin` en service. Ne pas saisir `RESERVER` ou `CHECKIN` dans un test hors ligne.

## Retour arrière

Arrêter la nouvelle application. Conserver une copie récente des données après la mise à jour, en particulier tous les verrous et résultats de tentatives. Remettre le code 0.7.5 depuis le commit `2136aabb0ef0684666c84e1aa0b8d753792e67c1` ou une sauvegarde HAOS adaptée. Les formats restent compatibles. Garder les verrous les plus récents et vérifier manuellement les opérations Bookit avant réactivation. **Restaurer aveuglément une sauvegarde antérieure à une soumission peut faire disparaître son verrou et provoquer une nouvelle soumission.** Si une restauration complète est nécessaire, rester en `idle` et réconcilier d’abord les réservations/check-in réels et les fichiers de garde ; ne pas écraser les données récentes automatiquement.

Aucune procédure automatique de libération des verrous n’est fournie. En cas de compte changé, annulation ou résultat incertain, il faut vérifier le compte réel et décider manuellement de la stratégie de reprise. Le projet ne synchronise pas les annulations externes.
