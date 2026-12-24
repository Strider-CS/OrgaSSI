# Changelog

Format : [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) ; versions [SemVer](https://semver.org/lang/fr/).

## [1.3.0] — 2026-12-24

Version issue d'une revue en six volets (ergonomie, architecture, contradicteur, sécurité,
qualité des tests, exploitation).

### Sécurité et fiabilité
- **API Sekoia** : une personne absente ou désactivée n'est plus jamais désignée comme SOC.
  Nouveau champ `a_repourvoir` par jour et `raison: soc_indisponible` dans `/maintenant`. Les motifs
  d'absence ne sont plus transmis ; seuls les membres actifs figurent dans `equipe`. Appels audités.
- **Écritures atomiques** (fichier temporaire + renommage) et **verrou inter-processus** partagé par
  l'interface, la tâche quotidienne et la CLI : plus de fichier tronqué ni de modification perdue.
- **Sessions révocables** : la déconnexion, le changement de mot de passe et la suppression d'un compte
  invalident toutes les sessions existantes.
- Le verrou n'est plus tenu pendant l'envoi SMTP ni l'analyse du PDF : un serveur de mail lent ne bloque plus l'outil.
- « Compléter » ne perd plus le suivi de diffusion (le mail suivant reste un « [Mise à jour] »).
- « ⚡ Indispo soudaine » transactionnelle : rien n'est enregistré si le remplacement est invalide,
  pas d'absence en double, mail envoyé après l'enregistrement (avec avertissement en cas d'échec).
- Noms validés partout (grille, indisponibilité, équipe) ; période limitée à 93 jours.
- Validation de `config.yaml` et des fichiers de données : message clair avec la ligne fautive,
  `/health` en 503 avec `detail`, erreurs JSON sur l'API. Heure `7:00` sans guillemets acceptée.
- Équipe : emails et UUID Sekoia validés, noms sans caractère de contrôle ni début de formule ;
  **renommage** sans perte d'historique ; audit détaillé des changements (email, UUID, actif).
- Exports Excel / CSV protégés contre l'injection de formules.
- PDF Horoquartz limité (10 Mo, 20 pages).
- **Rotation du jeton Sekoia sans coupure** (`ORGASSI_SEKOIA_TOKEN_PRECEDENT`).
- Limitation des tentatives par adresse **et** par compte.

### Ajouté
- **Annuler** la dernière modification (case, proposition, import) depuis le message de confirmation.
- **Brouillon automatique** de la semaine suivante à partir du jeudi (`regles.brouillon_automatique`).
- Après un import Horoquartz ou une modification d'équipe, les créneaux des personnes devenues
  indisponibles sont libérés, avec proposition de compléter.
- `python -m orgassi verifier-config` ; `generer` complète par défaut (`--tout` pour tout reproposer,
  refusé sur une semaine déjà envoyée).
- `scripts/tester-restauration.sh` : déchiffre une sauvegarde dans un dossier temporaire et la valide.
- Agents de revue Claude Code dans `.claude/agents/`.

### Modifié
- **Sauvegarde** (`scripts/sauvegarde.sh <installation> <destination>`) : chiffrement GPG obligatoire
  et à la volée (plus de copie en clair, plus d'échec sur une clé non certifiée), inclut `.env` et le
  certificat, refuse une destination non montée, date la dernière réussite.
- `verifier-installation.sh` : fraîcheur de la sauvegarde (< 26 h), espace disque, `verifier-config`.
- Interface : grille utilisable au clavier (`Tab`, flèches, `Entrée`), modales et messages accessibles
  (ARIA), contrastes renforcés, libellés visibles dans 👥 Équipe, confirmation avant de perdre des
  modifications d'équipe, alertes de cases vides regroupées, avertissement avant un mail incomplet,
  « Indispo soudaine » sans personne présélectionnée, liste de motifs unique, bandeau « aujourd'hui »
  toujours renseigné. Raccourcis `Retour arrière` et `L` supprimés (suppressions accidentelles).
- Docker : image nommée par version (`ORGASSI_VERSION`) pour le retour arrière ; limites mémoire,
  processus et CPU ; Caddy ne reçoit plus que les variables utiles (plus les secrets d'OrgaSSI).
- CI : `pip-audit`, validation du docker-compose, démarrage de l'image ; Dependabot pour Caddy.
- DEPLOIEMENT.md : test de faisabilité Sekoia, continuité de service (mode dégradé, RTO/RPO),
  RHEL (dépôt Docker, SELinux), renouvellement du certificat, mise à jour mensuelle, rotation du
  jeton, incidents courants, checklist (base légale, CSE, « permanences », nuits et week-ends, pilote).

## [1.2.0] — 2026-12-08

### Ajouté
- Intégration Sekoia par **local runner** : OrgaSSI reste sur le réseau interne, les playbooks
  l'interrogent via le runner (autre machine) puis attribuent les alertes et créent les évènements Outlook.
  - `GET /api/sekoia/v1/maintenant` : qui est de SOC / BAL à cet instant, ou pourquoi personne
    (hors horaires, week-end, férié, non planifié).
  - Horaires de chaque créneau (`creneau.debut` / `creneau.fin`, avec fuseau) dans l'export et l'API planning.
  - `ORGASSI_SEKOIA_IPS` : API Sekoia limitée à l'adresse du runner, en plus du jeton.
- **💡 Idées** : boîte à idées de l'équipe (propositions, votes, statut, réponse).
- `scripts/verifier-installation.sh` : contrôle d'une installation (DNS, redirection HTTPS,
  certificat, en-têtes de sécurité, accès protégés, droits des fichiers, sauvegarde).

### Modifié
- DEPLOIEMENT.md réécrit pas à pas : demandes à l'informatique (VM, nom DNS, certificat, flux),
  durcissement de la VM, installation de Docker (proxy compris), certificat de la PKI d'entreprise,
  ouverture aux postes, checklist de conformité (RGPD, accès, exploitation).
- Certificat HTTPS choisi dans `.env` (`ORGASSI_TLS`) : plus besoin de modifier le `Caddyfile`.
  Journaux d'accès HTTPS activés. La CI valide la configuration du reverse proxy.

 — 2026-11-30

### Ajouté
- `demo.sh` : récupérer et lancer l'outil en une commande, sans Docker ni droits administrateur ;
  détection d'un proxy qui intercepte le HTTPS, avec confirmation avant d'utiliser son certificat.
- `python -m orgassi demo` : équipe d'exemple et compte `admin` (mot de passe aléatoire) sur une installation vide.
- `lancer.sh --reseau` : démo accessible depuis les autres postes.

### Modifié
- `lancer.sh` fonctionne sans `uv` (installation par `pip`).
- Image Docker : control socket de gunicorn désactivé (inutile, et en échec sur un système de fichiers en lecture seule).

## [1.0.0] — 2026-11-30

Première version déployable.

### Planification
- Génération équitable du planning SOC / BAL (max 2 créneaux / semaine, équité sur 12 semaines,
  préférences, jours non travaillés, jours fériés français).
- Grille équipe × jours éditable (clic ou clavier), « Compléter les cases vides », alertes de couverture.
- Indisponibilité soudaine : remplacement ciblé des créneaux, mail de changement à l'équipe.

### Absences
- Import du PDF « Planning d'équipe » eTemptation (Horoquartz), avec aperçu des changements ;
  CONSIGNE = télétravail, absences annulées ignorées.

### Diffusion et exports
- Mail d'organisation (semaine ou mois) avec aperçu, suivi « modifié depuis le dernier mail »,
  mail de mise à jour ; invitations Outlook optionnelles (désactivées par défaut).
- Export Excel / CSV ; export JSON / CSV pour Sekoia ; API Sekoia en lecture seule par jeton.

### Sécurité / exploitation
- Comptes locaux (scrypt), limitation des tentatives, anti-CSRF, CSP, journal d'audit.
- Minimisation RGPD (pas de motif médical) et purge automatique (12 mois).
- Image Docker non-root, docker compose avec reverse proxy HTTPS (Caddy), script de sauvegarde,
  CI GitHub Actions, Dependabot.
