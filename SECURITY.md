# Politique de sécurité

## Signaler une vulnérabilité

Merci de **ne pas ouvrir d'issue publique** pour une faille de sécurité.
Utilisez le signalement privé de GitHub : onglet **Security → Report a vulnerability** de ce dépôt.

Indiquez si possible la version concernée, les étapes de reproduction et l'impact estimé.
Un premier retour est fait sous 7 jours ; le correctif est publié dans une nouvelle version
taguée, mentionnée dans le CHANGELOG.

## Versions supportées

Seule la dernière version publiée reçoit des correctifs de sécurité.

## Bonnes pratiques de déploiement

Voir [DEPLOIEMENT.md](DEPLOIEMENT.md) : HTTPS obligatoire, secrets uniquement dans `.env`,
données hors du dépôt, sauvegardes chiffrées. Ne publiez jamais de données réelles (planning,
absences, exports Horoquartz) dans une issue ou une pull request.
