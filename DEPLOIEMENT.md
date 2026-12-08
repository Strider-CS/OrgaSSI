# Déploiement d'OrgaSSI sur un serveur Linux (Docker)

> Pour une **démo** ou un environnement non pro, inutile de suivre ce guide : une seule commande
> suffit, voir « Essayer en une commande » dans le [README](README.md). Ce guide décrit
> l'installation **pérenne et sécurisée** pour l'équipe.

```
Postes de l'équipe ──HTTPS──▶ Caddy (reverse proxy, TLS) ──réseau Docker interne──▶ OrgaSSI (gunicorn, non-root)
                                ▲                                                    │
Local runner Sekoia ──HTTPS + jeton lecture seule (/api/sekoia/v1/...)              ▼
(autre machine, réseau interne)                                               ./data (volume)
        │ connexion sortante uniquement
        ▼
Sekoia (cloud) : playbooks
```

## Prérequis

- Linux avec Docker Engine et le plugin `docker compose`.
- Un nom DNS interne pointant vers le serveur (ex. `orgassi.mon-entreprise.local`).
- Idéalement un certificat TLS d'entreprise pour ce nom (sinon Caddy génère le sien).
- Flux ouverts : 443 (et 80 pour la redirection) depuis les postes de l'équipe ; sortie vers le
  relais SMTP si l'envoi réel de mails est activé.

## Installation

```bash
sudo mkdir -p /opt/orgassi && sudo chown "$USER" /opt/orgassi
git clone <url-du-depot> /opt/orgassi && cd /opt/orgassi
git checkout v1.2.0                       # toujours déployer une version taguée

# Proxy d'entreprise avec inspection TLS : déposer le certificat racine (.crt) dans certs/ca/
# avant le build, sinon l'installation des dépendances échoue.

cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"    # → ORGASSI_SECRET_KEY dans .env
# éditer .env : ORGASSI_DOMAINE, ORGASSI_SECRET_KEY

mkdir -p data && sudo chown -R 10001:10001 data && sudo chmod 700 data   # utilisateur du conteneur

docker compose up -d --build
docker compose ps                         # orgassi doit être « healthy »
```

Premier compte (un par équipier) :

```bash
docker compose exec orgassi python -m orgassi utilisateur ajouter prenom.nom
docker compose exec orgassi python -m orgassi utilisateur liste
```

Puis ouvrir `https://<ORGASSI_DOMAINE>`.

### Certificat TLS

- **Certificat d'entreprise (recommandé)** : copier `orgassi.crt` et `orgassi.key` dans `certs/tls/`,
  et dans le `Caddyfile` remplacer `tls internal` par `tls /certs/orgassi.crt /certs/orgassi.key`.
- **Sans certificat** : `tls internal` (par défaut) — les navigateurs avertissent tant que la racine
  de Caddy (`docker compose exec caddy cat /data/caddy/pki/authorities/local/root.crt`) n'est pas
  déployée sur les postes.

## Configuration

- `data/config.yaml` (créé au premier démarrage depuis `config.example.yaml`) : règles, horaires,
  messagerie (`mode: smtp`, relais…), Horoquartz, rétention RGPD. Redémarrer après modification :
  `docker compose restart orgassi`.
- `.env` : secrets (clé de session, jeton Sekoia, mot de passe SMTP). Jamais dans Git.

### Intégration Sekoia (local runner)

OrgaSSI n'est **jamais exposé à Internet** : les playbooks Sekoia l'interrogent au travers d'un
[local runner](https://docs.sekoia.com/xdr/features/automate/playbooks-on-premises/) installé sur
une **autre machine** du réseau interne. Le runner ne fait que des connexions sortantes vers
Sekoia ; c'est lui qui appelle l'API d'OrgaSSI. OrgaSSI fournit l'information (qui est de SOC / BAL,
quand) ; **l'attribution des alertes et les évènements Outlook sont faits par les playbooks**.

1. **Jeton** (accès en lecture seule à `/api/sekoia/v1/*` uniquement) :
   ```bash
   docker compose run --rm orgassi python -m orgassi jeton-sekoia
   ```
   Le mettre dans `.env` (`ORGASSI_SEKOIA_TOKEN=…`) et dans les secrets du playbook / module.
2. **Filtrage par adresse** : dans `.env`, `ORGASSI_SEKOIA_IPS=<IP du runner>` (le jeton seul ne
   suffit alors plus : il faut aussi venir du runner).
3. `docker compose up -d` pour appliquer.
4. **Côté runner** : il doit résoudre `ORGASSI_DOMAINE`, joindre le serveur en 443, et faire
   confiance à son certificat (certificat d'entreprise, ou racine de Caddy dans le bundle CA
   personnalisé du runner). Test depuis la machine du runner :
   ```bash
   curl -H "Authorization: Bearer <jeton>" https://<ORGASSI_DOMAINE>/api/sekoia/v1/maintenant
   ```

Points d'accès (JSON, format détaillé en tête de [`orgassi/sekoia.py`](orgassi/sekoia.py)) :

| Requête | Usage type dans un playbook |
|---|---|
| `GET /api/sekoia/v1/maintenant` (option `?a=<instant ISO 8601>`) | Déclencheur « Alert created » → à qui attribuer ? `en_service`, `soc`, `bal` (`nom`, `email`, `sekoia_id`) ; hors service : `raison` = `hors_horaires`, `week-end`, `ferie`, `non_planifie` ou `pas_de_soc` |
| `GET /api/sekoia/v1/aujourdhui` | Récapitulatif du jour (SOC, BAL, disponibles, absents) |
| `GET /api/sekoia/v1/planning?du=AAAA-MM-JJ&au=…` (93 jours max) | Déclencheur Cron (ex. vendredi) → évènements Outlook : pour chaque jour, `soc` / `bal` et `creneau` (`debut`, `fin` avec fuseau) |

Exemples de playbooks :

- **Attribution des alertes** : *Alert created* → action HTTP `GET …/maintenant` (sur le runner)
  → si `en_service`, attribuer l'alerte à `soc.sekoia_id` ; sinon, règle de repli (nuit, week-end…).
- **Calendrier** : *Cron* hebdomadaire → `GET …/planning?du=<lundi>&au=<vendredi>` → pour chaque
  jour, créer l'évènement Outlook « SOC » / « BAL » de `creneau.debut` à `creneau.fin`.

Renseigner l'**identifiant Sekoia** et l'**email** de chacun dans 👥 Équipe. Renouveler le jeton en
cas de doute (nouveau jeton dans `.env` et dans Sekoia, puis `docker compose up -d`).

## Mise à jour

```bash
cd /opt/orgassi
git fetch --tags && git checkout vX.Y.Z
docker compose up -d --build
```

Lire le CHANGELOG avant ; retour arrière = `git checkout <version précédente>` + même commande
(les données sont compatibles, sinon le CHANGELOG le précise).

## Sauvegarde et restauration

Tout l'état est dans `data/`. Sauvegarde quotidienne chiffrée (cron root) :

```bash
0 2 * * * ORGASSI_GPG_DESTINATAIRE=securite@mon-entreprise.fr /opt/orgassi/scripts/sauvegarde.sh /opt/orgassi/data /srv/sauvegardes/orgassi
```

Restauration : `docker compose down`, remplacer `data/` par le contenu de l'archive
(`gpg -d … | tar -xz`), `sudo chown -R 10001:10001 data`, `docker compose up -d`.

## Exploitation

| Besoin | Commande |
|---|---|
| Journaux applicatifs | `docker compose logs -f orgassi` |
| Journal d'audit | `data/donnees/audit.log` (une ligne JSON par action) |
| Santé (supervision) | `GET https://<domaine>/health` → `{"statut": "ok"}` |
| Gérer les comptes | `docker compose exec orgassi python -m orgassi utilisateur ...` |
| Purge RGPD manuelle | `docker compose exec orgassi python -m orgassi purger` (automatique chaque jour) |

## Mesures de sécurité en place

- Conteneur : utilisateur non-root (uid 10001), système de fichiers en lecture seule hors `/data`,
  aucune capacité Linux, `no-new-privileges`, aucun port exposé hors du reverse proxy.
- HTTPS + HSTS ; cookie de session `Secure`, `HttpOnly`, `SameSite=Strict`, durée 12 h.
- Mots de passe hachés (scrypt), 12 caractères minimum, blocage 15 min après 5 échecs.
- Anti-CSRF (en-tête dédié + contrôle d'origine), CSP stricte, `X-Frame-Options: DENY`, `nosniff`.
- Journal d'audit ; purge automatique au-delà de la durée de rétention ; aucun motif médical stocké.
- Dépendances figées, mises à jour proposées par Dependabot, CI à chaque modification.

## Évolutions prévues

- **SSO d'entreprise** : placer un proxy d'authentification (ex. oauth2-proxy) devant OrgaSSI dans
  `docker-compose.yml` et faire lire l'identité transmise par le proxy à la place des comptes locaux.
- **Base SQLite** si l'usage simultané augmente (le stockage est isolé dans `config.py` / `stockage.py`).
- **Publication de l'image** dans un registre (GitHub Container Registry) depuis la CI, pour ne plus
  construire sur le serveur.
