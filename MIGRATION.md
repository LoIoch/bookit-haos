# Migration 0.8.0 → 1.0.0-beta.1 (expérimentale)

1. Exporter une sauvegarde complète et chiffrée de l'application HAOS, arrêter l'ancienne instance. Noter les opérations incertaines et les réservations actuelles.
2. Installer la bêta avec le même slug. Ne pas lancer deux instances sur le même compte ou sur le même volume.
3. Au premier lancement, `/data/bookit/accounts.sqlite3` et `accounts.key` sont créés. Le compte principal réutilise le même dossier historique. Les réglages de Supervisor sont importés une seule fois ; les modifications ultérieures dans les options HAOS ne modifient pas la configuration graphique.
4. Le planning importé est **en pause**. Vérifier les horaires, consentements, places et identifiants avant activation. Si le mode `fixed` était utilisé, son automatisation de check-in est désactivée : fournir une source de présence réelle ou utiliser le portail officiel à l'arrivée. Aucun faux check-in n'est généré.
5. Vérifier l'import IMAP : l'ancienne entrée est reprise si elle était configurée explicitement. L'ancien format n'est accepté que pour un seul compte et une entrée historiquement dédiée, avec expéditeur officiel. En multi-compte, configurer les alias et le nouveau template. Après modification de l'entrée IMAP, redémarrer. Les notifications ne sont pas activées ; MQTT est opt-in.
6. Activer progressivement les comptes après tests, éviter les horaires de réservation déjà proches.

## Retour arrière

Arrêter la bêta, sauvegarder son volume complet et son journal, vérifier les opérations incertaines. La 0.8.0 ignore la base SQLite et les dossiers des amis. Le compte principal conserve les anciennes gardes, codes et historiques. **Ne pas remplacer les dossiers historiques par une ancienne sauvegarde** sans réconciliation des nouvelles opérations. Les nouvelles annulations signalées dans `cancellations/` ne sont pas interprétées par la 0.8.0, et les paramètres YAML anciens peuvent réactiver le mode historique ; remettre la 0.8.0 en pause avant le redémarrage. Vérifier manuellement l'état sur Bookit et les e-mails avant d'autoriser une nouvelle soumission. Conserver `accounts.key` avec sa base si la bêta doit être reprise. Désactiver les comptes amis dans la bêta avant le retour, puis vérifier leurs réservations séparément. Les entités MQTT retenues peuvent nécessiter une suppression manuelle.
