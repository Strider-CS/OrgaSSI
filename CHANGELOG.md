# Changelog

Format : [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) ; versions [SemVer](https://semver.org/lang/fr/).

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
