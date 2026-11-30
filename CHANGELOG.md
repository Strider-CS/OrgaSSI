# Changelog

Format : [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) ; versions [SemVer](https://semver.org/lang/fr/).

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
