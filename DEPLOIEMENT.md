# Déploiement d'OrgaSSI en production (VM Linux + Docker)

> Pour une **démo** ou un environnement non pro, inutile de suivre ce guide : une seule commande
> suffit, voir « Essayer en une commande » dans le [README](README.md). Ce guide décrit
> l'installation **pérenne et sécurisée** pour l'équipe, accessible depuis les postes par une
> vraie adresse, par exemple **https://orgassi.mon-entreprise.local**.

```
Postes de l'équipe ──https://orgassi.mon-entreprise.local──▶ VM : Caddy (HTTPS) ──▶ OrgaSSI (conteneur non-root)
                                                                ▲                         │
Local runner Sekoia (autre machine) ──HTTPS + jeton────────────┘                         ▼
        │ connexion sortante uniquement                                          /opt/orgassi/data
        ▼
Sekoia (cloud) : playbooks
```

Durée indicative : une demi-journée, hors délais des demandes à l'informatique (étape 1).

| Étape | Qui | Résultat |
|---|---|---|
| [1. Demandes à l'informatique](#1-demandes-à-linformatique) | Équipe SSI → DSI | VM, nom DNS, certificat, flux réseau |
| [2. Préparer et durcir la VM](#2-préparer-et-durcir-la-vm) | Admin de la VM | Système à jour, SSH par clé, pare-feu |
| [3. Installer Docker](#3-installer-docker) | Admin de la VM | Docker Engine + compose |
| [4. Installer OrgaSSI](#4-installer-orgassi) | Admin de la VM | Code, secrets, certificat |
| [5. Démarrer et vérifier](#5-démarrer-et-vérifier) | Admin de la VM | Outil en ligne, contrôles OK |
| [6. Comptes et premier paramétrage](#6-comptes-et-premier-paramétrage) | Équipe SSI | Comptes nominatifs, équipe, mails |
| [7. Ouvrir l'accès aux postes](#7-ouvrir-laccès-aux-postes) | Équipe SSI | Lien diffusé |
| [8. Intégration Sekoia (local runner)](#8-intégration-sekoia-local-runner) | Équipe SSI | Playbooks branchés |
| [9. Mise en conformité](#9-mise-en-conformité-checklist) | Équipe SSI / DPO | Checklist avant mise en service |
| [10. Continuité de service](#10-continuité-de-service-mode-dégradé) | Équipe SSI | Que faire si OrgaSSI ou le runner est en panne |

Ensuite : [mise à jour](#mise-à-jour), [sauvegarde et restauration](#sauvegarde-et-restauration),
[exploitation](#exploitation) et [incidents courants](#incidents-courants).

---

## 1. Demandes à l'informatique

À faire en premier, car ce sont les délais les plus longs.

1. **Une VM Linux**. Debian 12 ou Ubuntu 24.04 LTS (recommandé), ou RHEL / Rocky 9.
   - 2 vCPU, 2 Go de RAM, 20 Go de disque : l'outil est léger.
   - Réseau interne uniquement, **aucune exposition Internet**.
   - Sortie HTTPS vers Internet, directe ou par le proxy, seulement pendant l'installation et les mises à jour : images Docker (`registry-1.docker.io`, `production.cloudflare.docker.com`), paquets Python (`pypi.org`, `files.pythonhosted.org`), `github.com`, dépôts du système.
2. **Un nom DNS** : un enregistrement A `orgassi.<domaine interne>` vers l'IP de la VM. C'est l'adresse que l'équipe utilisera, pas l'IP.
3. **Un certificat TLS de la PKI d'entreprise** pour ce nom. Les postes lui font déjà confiance, donc aucun avertissement dans le navigateur. Une demande de certificat (CSR) se génère à l'[étape 4](#certificat-https).
4. **Des ouvertures de flux** vers la VM :
   - TCP 443 et 80 (80 sert seulement à rediriger vers HTTPS) depuis le réseau des postes de l'équipe, idéalement restreint à leur sous-réseau ou VLAN ;
   - TCP 443 depuis la machine du local runner Sekoia ;
   - TCP 22 depuis le réseau d'administration seulement ;
   - si l'envoi réel des mails est activé : VM → relais SMTP interne (port 25 ou 587).
5. **Un espace de sauvegarde** hors de la VM (partage, NAS, sauvegarde de VM), voir [Sauvegarde](#sauvegarde-et-restauration).
6. Si les serveurs sortent par un **proxy qui inspecte le HTTPS**, obtenir son adresse et son certificat racine (fichier `.crt` au format PEM).

## 2. Préparer et durcir la VM

Commandes pour Debian / Ubuntu. Les différences pour RHEL / Rocky / Alma sont indiquées
dans les encadrés **RHEL**.

```bash
# Système à jour, mises à jour de sécurité automatiques, synchronisation de l'heure
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y unattended-upgrades chrony curl git openssl ca-certificates gnupg
sudo dpkg-reconfigure -plow unattended-upgrades
sudo hostnamectl set-hostname orgassi
sudo timedatectl set-timezone Europe/Paris
```

**SSH** : connexion par clé uniquement, pas de root à distance. Commencez par vérifier qu'une connexion par clé fonctionne avec votre compte.

```bash
sudo tee /etc/ssh/sshd_config.d/90-durcissement.conf >/dev/null <<'EOF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
X11Forwarding no
MaxAuthTries 3
EOF
sudo systemctl reload ssh
```

> **RHEL** : `sudo dnf install -y dnf-automatic chrony curl git openssl ca-certificates gnupg2`
> puis `sudo systemctl enable --now dnf-automatic-install.timer` ; le service SSH s'appelle
> `sshd` (`sudo systemctl reload sshd`).

**Pare-feu** : remplacez `10.0.0.0/8` par le réseau d'administration, puis par celui des postes.

```bash
sudo apt install -y ufw
sudo ufw default deny incoming && sudo ufw default allow outgoing
sudo ufw allow from 10.0.0.0/8 to any port 22 proto tcp     # administration
sudo ufw allow 80/tcp && sudo ufw allow 443/tcp              # ou « from <réseau des postes> »
sudo ufw enable
```

> **RHEL** : `sudo firewall-cmd --permanent --add-service=https --add-service=http && sudo firewall-cmd --reload`.
>
> Docker publie ses ports en passant **avant** les règles `ufw`. Le filtrage par réseau
> source des ports 80 et 443 doit donc se faire sur le pare-feu réseau, géré par l'informatique,
> plutôt que sur la VM.

## 3. Installer Docker

Docker Engine depuis le dépôt officiel de Docker, pas le paquet `docker.io` de la distribution.
Sur Ubuntu, remplacez `debian` par `ubuntu` dans les deux URL.

```bash
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt update && sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
```

> **RHEL** :
> ```bash
> sudo dnf -y install dnf-plugins-core
> sudo dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
> sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
> sudo systemctl enable --now docker
> ```
> Avec SELinux en mode `enforcing` (à conserver), ajoutez `:Z` aux montages de `docker-compose.yml`
> (`./data:/data:Z`, `./Caddyfile:/etc/caddy/Caddyfile:ro,Z`, `./certs/tls:/certs:ro,Z`),
> sinon les conteneurs ne pourront pas lire leurs fichiers.

**Rotation des journaux** des conteneurs, et pas d'escalade de privilèges par défaut :

```bash
sudo tee /etc/docker/daemon.json >/dev/null <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "5" },
  "no-new-privileges": true,
  "live-restore": true
}
EOF
sudo systemctl restart docker && sudo docker run --rm hello-world
```

> **Droits** : faire partie du groupe `docker` revient à être root sur la VM. N'y ajoutez que les
> administrateurs, ou utilisez `sudo docker …`. Les commandes ci-dessous supposent que vous êtes
> dans ce groupe, sinon préfixez-les par `sudo`.

**Si la VM sort par un proxy d'entreprise** :

```bash
# 1. Proxy pour le service Docker (téléchargement des images)
sudo mkdir -p /etc/systemd/system/docker.service.d
sudo tee /etc/systemd/system/docker.service.d/proxy.conf >/dev/null <<'EOF'
[Service]
Environment="HTTP_PROXY=http://proxy.mon-entreprise.local:8080"
Environment="HTTPS_PROXY=http://proxy.mon-entreprise.local:8080"
Environment="NO_PROXY=localhost,127.0.0.1,.mon-entreprise.local"
EOF
sudo systemctl daemon-reload && sudo systemctl restart docker

# 2. Proxy pendant la construction de l'image (installation des paquets Python)
mkdir -p ~/.docker && cat > ~/.docker/config.json <<'EOF'
{ "proxies": { "default": {
    "httpProxy": "http://proxy.mon-entreprise.local:8080",
    "httpsProxy": "http://proxy.mon-entreprise.local:8080",
    "noProxy": "localhost,127.0.0.1,.mon-entreprise.local,orgassi,caddy" } } }
EOF

# 3. Proxy qui inspecte le HTTPS : faire confiance à son certificat racine
sudo cp proxy-racine.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates
sudo systemctl restart docker
```

## 4. Installer OrgaSSI

```bash
sudo mkdir -p /opt/orgassi && sudo chown "$USER": /opt/orgassi
git clone https://github.com/Strider-CS/OrgaSSI.git /opt/orgassi && cd /opt/orgassi
git checkout v1.3.0            # toujours une version taguée (voir CHANGELOG.md)
```

Si un proxy inspecte le HTTPS, copiez aussi son certificat racine dans `certs/ca/`, avant la construction de l'image :
`cp proxy-racine.crt certs/ca/`.

### Secrets et paramètres

```bash
cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"     # à coller dans ORGASSI_SECRET_KEY
nano .env
```

| Variable | Valeur |
|---|---|
| `ORGASSI_DOMAINE` | le nom DNS de l'étape 1, ex. `orgassi.mon-entreprise.local` |
| `ORGASSI_SECRET_KEY` | la valeur générée ci-dessus |
| `ORGASSI_TLS` | `/certs/orgassi.crt /certs/orgassi.key` avec le certificat d'entreprise, sinon `internal` |
| `ORGASSI_SEKOIA_TOKEN`, `ORGASSI_SEKOIA_IPS` | à l'[étape 8](#8-intégration-sekoia-local-runner) |
| `ORGASSI_SMTP_PASSWORD` | si le relais SMTP demande une authentification |
| `ORGASSI_VERSION` | la version déployée, ex. `v1.3.0` : nomme l'image, ce qui permet le retour arrière |

Dossier des données, réservé à l'utilisateur du conteneur :

```bash
mkdir -p data && sudo chown -R 10001:10001 data && sudo chmod 700 data
```

### Certificat HTTPS

**Option A — certificat de la PKI d'entreprise (recommandée).** Générez la clé et la demande sur la VM :

```bash
D=orgassi.mon-entreprise.local
openssl req -new -newkey rsa:3072 -nodes -keyout certs/tls/orgassi.key -out orgassi.csr \
  -subj "/CN=$D" -addext "subjectAltName=DNS:$D"
chmod 600 certs/tls/orgassi.key
```

1. Transmettez `orgassi.csr` à l'informatique.
2. Déposez le certificat reçu dans `certs/tls/orgassi.crt`, au format PEM. Il doit contenir le certificat du serveur **suivi des certificats intermédiaires**.
3. Rendez la clé lisible par Caddy, qui tourne en root dans son conteneur : elle reste en `600`, propriétaire root, avec `sudo chown root: certs/tls/orgassi.key`.
4. Dans `.env` : `ORGASSI_TLS=/certs/orgassi.crt /certs/orgassi.key`.

**Option B — en attendant le certificat.** Gardez `ORGASSI_TLS=internal` : Caddy génère sa propre autorité.
Les navigateurs afficheront un avertissement tant que sa racine n'est pas déployée sur les postes (GPO). Pour la récupérer :
`docker compose exec caddy cat /data/caddy/pki/authorities/local/root.crt`.
Il suffit ensuite de passer à l'option A et de lancer `docker compose up -d`.

**Racine de la PKI sur la VM.** Pour que le script de vérification, lancé sur la VM, reconnaisse
le certificat, installez la racine de l'entreprise dans le magasin du système :
`sudo cp racine-entreprise.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates`
(RHEL : `/etc/pki/ca-trust/source/anchors/` puis `sudo update-ca-trust`).

**Renouvellement.** Le certificat d'entreprise expire (souvent au bout d'un an) : notez la date
donnée par `verifier-installation.sh` dans l'agenda de l'équipe, un mois avant. Pour renouveler :
nouvelle demande avec la même commande `openssl`, dépôt du nouveau `orgassi.crt`, puis
`docker compose restart caddy`. Avec `ORGASSI_TLS=internal`, Caddy renouvelle seul.

## 5. Démarrer et vérifier

```bash
cd /opt/orgassi
docker compose up -d --build
docker compose ps                      # orgassi : « healthy » au bout de 30 s environ
./scripts/verifier-installation.sh     # sur la VM, puis depuis un poste de l'équipe
```

Le script de vérification contrôle :
- le nom DNS ;
- la redirection de HTTP vers HTTPS ;
- le certificat : reconnu, couvre bien le nom, date d'expiration ;
- les en-têtes de sécurité ;
- l'obligation d'être connecté, et l'obligation du jeton pour l'API Sekoia ;
- sur la VM, en plus : l'état du conteneur, les droits sur `.env` et `data`, la sauvegarde planifiée
  **et réussie depuis moins de 26 h**, l'espace disque, la validité de la configuration et des données
  (`python -m orgassi verifier-config`).

Corrigez chaque **ÉCHEC** avant d'ouvrir l'outil aux postes. Depuis un poste (WSL ou Git Bash) :
`bash scripts/verifier-installation.sh orgassi.mon-entreprise.local`.

Les conteneurs redémarrent seuls après un redémarrage de la VM (`restart: unless-stopped`).

## 6. Comptes et premier paramétrage

**Un compte nominatif par équipier.** Le mot de passe, 12 caractères minimum, est saisi par la personne elle-même :

```bash
docker compose exec orgassi python -m orgassi utilisateur ajouter prenom.nom
docker compose exec orgassi python -m orgassi utilisateur liste
```

Ensuite, dans l'outil :
- **👥 Équipe** : les membres, avec pour chacun son email, son nom Horoquartz s'il est différent, et son identifiant Sekoia ;
- **📥 Horoquartz** : import des absences.

Les réglages se trouvent dans `data/config.yaml`, créé au premier démarrage : règles, horaires, Horoquartz, rétention.
Après modification, contrôlez puis appliquez :

```bash
docker compose exec orgassi python -m orgassi verifier-config   # signale la ligne fautive
docker compose restart orgassi
```

**Brouillon automatique** : à partir du jeudi, s'il n'existe pas encore, OrgaSSI prépare le
planning de la semaine suivante (non envoyé), pour que Sekoia ait toujours une semaine d'avance.
Désactivable par `regles.brouillon_automatique: false`.

Pour l'**envoi réel des mails** :

```yaml
messagerie:
  mode: smtp
  expediteur: orgassi@mon-entreprise.fr
  liste_diffusion: [equipe-ssi@mon-entreprise.fr]
  smtp: {hote: relais-smtp.mon-entreprise.local, port: 25, starttls: true}
```

## 7. Ouvrir l'accès aux postes

1. Communiquez l'adresse **https://orgassi.mon-entreprise.local** à l'équipe, par exemple dans un mail ou dans un lien de l'intranet ou de Teams. Un favori peut aussi être déployé par GPO.
2. Chaque équipier se connecte avec son compte.
3. Depuis un poste, contrôlez que :
   - le cadenas du navigateur ne signale aucun avertissement ;
   - `http://…` redirige bien vers `https://…`.

Ne communiquez jamais l'adresse IP : le certificat ne la couvre pas, et elle peut changer.

## 8. Intégration Sekoia (local runner)

OrgaSSI n'est **jamais exposé à Internet**. Les playbooks Sekoia l'interrogent au travers d'un
[local runner](https://docs.sekoia.com/xdr/features/automate/playbooks-on-premises/) installé sur
une **autre machine** du réseau interne. Le runner ne fait que des connexions sortantes vers
Sekoia, et c'est lui qui appelle l'API d'OrgaSSI. OrgaSSI fournit l'information : qui est de SOC ou de BAL, et quand.
**L'attribution des alertes et les évènements Outlook sont faits par les playbooks.**

**0. Test de faisabilité, à faire en premier (une heure).** Avant d'investir dans les playbooks, vérifiez :
- que votre offre Sekoia inclut les **playbooks sur local runner** (selon l'offre souscrite : à confirmer avec votre interlocuteur Sekoia) ;
- qu'un playbook de test sur le runner peut faire une **requête HTTP** vers un serveur interne ;
- que l'action **« Edit Alert »** accepte un `assignee` : c'est l'**UUID de l'utilisateur Sekoia**,
  à reporter dans 👥 Équipe. Les **cases** n'ont pas de champ d'attribution : seules les alertes
  peuvent être attribuées automatiquement ;
- que le runner fait confiance au certificat d'OrgaSSI. Si vous lui donnez un bundle CA personnalisé
  (`CABundlePath`), il doit contenir **la racine de l'entreprise et les autorités publiques**, sinon
  le runner ne joindra plus Sekoia.

Si l'un de ces points bloque, OrgaSSI reste utile seul (planning, mails, exports) : l'intégration attendra.

1. **Jeton**, qui ne donne accès qu'à `/api/sekoia/v1/*`, en lecture seule :
   ```bash
   docker compose run --rm orgassi python -m orgassi jeton-sekoia
   ```
   Mettez-le dans `.env` (`ORGASSI_SEKOIA_TOKEN=…`) et dans les secrets du playbook ou du module.
2. **Filtrage par adresse** : dans `.env`, `ORGASSI_SEKOIA_IPS=<IP du runner>`. Le jeton seul ne
   suffit alors plus : la requête doit aussi venir du runner.
3. Appliquez avec `docker compose up -d`.
4. **Côté runner**, la machine doit :
   - résoudre le nom DNS de l'outil et joindre la VM sur le port 443 ;
   - faire confiance au certificat : c'est déjà le cas avec un certificat d'entreprise ; sinon, ajoutez la racine dans le bundle CA personnalisé du runner.

   Test depuis la machine du runner :
   ```bash
   curl -H "Authorization: Bearer <jeton>" https://orgassi.mon-entreprise.local/api/sekoia/v1/maintenant
   ```

Points d'accès (JSON, format détaillé en tête de [`orgassi/sekoia.py`](orgassi/sekoia.py)) :

| Requête | Usage type dans un playbook |
|---|---|
| `GET /api/sekoia/v1/maintenant` (option `?a=<instant ISO 8601>`) | Déclencheur « Alert created » : à qui attribuer l'alerte ? La réponse donne `en_service`, puis `soc` et `bal` avec `nom`, `email` et `sekoia_id`. Hors service, le champ `raison` vaut `hors_horaires`, `week-end`, `ferie`, `non_planifie`, `pas_de_soc` ou `soc_indisponible` (le SOC prévu est absent ou désactivé et n'a pas encore été remplacé : OrgaSSI ne désigne **jamais** une personne absente). |
| `GET /api/sekoia/v1/aujourdhui` | Récapitulatif du jour (SOC, BAL, disponibles, absents) |
| `GET /api/sekoia/v1/planning?du=AAAA-MM-JJ&au=…` (93 jours max) | Déclencheur Cron, par exemple le vendredi, pour créer les évènements Outlook : pour chaque jour, `soc`, `bal` et `creneau` (`debut` et `fin`, avec fuseau) |

Exemples de playbooks :

- **Attribution des alertes** : *Alert created* → action HTTP `GET …/maintenant`, exécutée sur le runner.
  Si `en_service` est vrai, attribuer l'alerte à `soc.sekoia_id` ; sinon, ou **si l'appel échoue**
  (branche d'erreur du playbook), appliquer la règle de repli : voir [Continuité de service](#10-continuité-de-service-mode-dégradé).
- **Calendrier** : *Cron* hebdomadaire → `GET …/planning?du=<lundi>&au=<vendredi>`. Pour chaque
  jour, créer l'évènement Outlook « SOC » ou « BAL » de `creneau.debut` à `creneau.fin`.

Renseignez l'**identifiant Sekoia** et l'**email** de chacun dans 👥 Équipe. Chaque appel du runner
est tracé dans `audit.log` (`api_sekoia`, ou `api_sekoia_refusee` pour un jeton ou une adresse refusés).

**Renouveler le jeton sans coupure** (une fois par an, ou à tout doute) :
1. dans `.env`, copiez la valeur actuelle de `ORGASSI_SEKOIA_TOKEN` dans `ORGASSI_SEKOIA_TOKEN_PRECEDENT`,
   et mettez un nouveau jeton dans `ORGASSI_SEKOIA_TOKEN` ; `docker compose up -d` : les deux sont acceptés ;
2. remplacez le jeton dans les secrets Sekoia ;
3. videz `ORGASSI_SEKOIA_TOKEN_PRECEDENT`, puis `docker compose up -d`.

## 9. Mise en conformité (checklist)

À valider avant la mise en service. Si votre organisation le prévoit, passez aussi en commission sécurité ou en homologation.

**Données personnelles (RGPD)** — à voir avec le DPO

- [ ] Traitement inscrit au **registre des traitements**.
  - Finalité : organisation des **permanences** SOC / BAL en heures ouvrées.
  - Base légale : intérêt légitime de l'employeur (organisation du service), à confirmer avec le DPO.
  - Données : nom, email, absences sans motif médical, comptes, journal d'audit.
  - Personnes concernées : l'équipe SSI.
  - Durée de conservation : `retention_mois`, 12 mois par défaut.
- [ ] Équipe informée du traitement (mention d'information, droits d'accès et de rectification).
- [ ] **Instances représentatives (CSE)** informées si votre organisation le prévoit pour un outil
  d'organisation du travail. Vocabulaire : il s'agit de **permanences** sur le temps de travail
  (plage 7 h – 19 h), pas d'**astreintes** au sens du Code du travail, qui ouvrent droit à compensation.
  Si la plage dépasse les horaires de chacun, faites valider l'organisation par les RH.
- [ ] Aucun motif médical saisi. L'outil remplace les motifs sensibles par « Indisponible ».
- [ ] Purge automatique active : elle est quotidienne, et un bilan est écrit dans `audit.log`.

**Accès**

- [ ] Uniquement des comptes nominatifs, aucun compte partagé. Le compte `admin` de démonstration n'est pas utilisé.
- [ ] Revue des comptes à chaque arrivée ou départ : `utilisateur supprimer`. Revue complète chaque semestre.
- [ ] Accès à la VM par clé SSH, limité aux administrateurs. Groupe `docker` restreint.
- [ ] Jeton Sekoia conservé uniquement dans `.env` et dans les secrets Sekoia, filtré par adresse.

**Exposition et chiffrement**

- [ ] Aucune exposition Internet. 80 et 443 ouverts seulement aux réseaux des postes et du runner.
- [ ] Certificat de la PKI d'entreprise, et sa date d'expiration suivie.
- [ ] `./scripts/verifier-installation.sh` sans échec.

**Exploitation**

- [ ] Sauvegarde quotidienne chiffrée hors de la VM, et **restauration testée** au moins une fois.
- [ ] Supervision de `https://<domaine>/health`.
- [ ] Mises à jour de sécurité automatiques de la VM. Mises à jour d'OrgaSSI suivies (versions taguées, Dependabot).
- [ ] Journaux disponibles :
  - application : `docker compose logs` ;
  - audit : `data/donnees/audit.log`, qui trace qui a fait quoi et quand ;
  - accès HTTP : journaux de Caddy.
- [ ] Référent technique et suppléant désignés. Ce guide est conservé avec la documentation d'exploitation.
- [ ] La **restauration a été testée** (`scripts/tester-restauration.sh`) et la clé privée GPG est conservée
  par deux personnes, hors de la VM.

**Organisation** — à décider avant la mise en service

- [ ] Couverture **hors heures ouvrées** (nuits, week-ends, fériés) : qui reçoit les alertes ? OrgaSSI
  ne planifie que les jours ouvrés ; les playbooks doivent appliquer une règle explicite.
- [ ] **SOC de secours** : qui prend le relais si le SOC du jour est absent et que personne n'a encore
  utilisé « ⚡ Indispo soudaine » ?
- [ ] **Pilote** de 2 à 4 semaines en parallèle de l'organisation actuelle, puis bilan dans 💡 Idées.

## 10. Continuité de service (mode dégradé)

OrgaSSI n'est pas critique pour la détection : une panne ne doit jamais laisser une alerte sans
propriétaire. Principes à mettre en place :

| Situation | Effet | Réponse prévue |
|---|---|---|
| OrgaSSI arrêté ou injoignable depuis le runner | `…/maintenant` échoue | Branche d'erreur du playbook : attribuer à un **attributaire par défaut** (le responsable SOC, ou un groupe), et notifier l'équipe |
| Réponse `en_service: false` | Hors heures, férié, pas de planning, SOC indisponible | Même règle de repli ; pour `soc_indisponible`, prévenir l'équipe pour qu'elle utilise « ⚡ Indispo soudaine » |
| Panne longue (VM perdue) | Plus de planning consultable | **Le dernier mail envoyé à l'équipe fait foi** ; restauration depuis la sauvegarde sur une nouvelle VM |
| Runner en panne | Plus d'attribution automatique | Attribution manuelle par le SOC du jour (consulter OrgaSSI ou le dernier mail) |

Garde-fous recommandés :
- un playbook **Cron** toutes les heures qui recherche les alertes **non attribuées** depuis plus de 30 min et prévient l'équipe ;
- la supervision de `https://<domaine>/health` **depuis la machine du runner** (pas seulement depuis la VM) ;
- objectifs : reprise en moins d'une demi-journée (**RTO**), perte de données d'au plus 24 h (**RPO**, sauvegarde quotidienne).

## Mise à jour

Une fois par mois au moins (correctifs de sécurité de l'image de base et de Caddy), et à chaque nouvelle version :

```bash
cd /opt/orgassi
./scripts/sauvegarde.sh /opt/orgassi /mnt/sauvegardes/orgassi   # sauvegarde avant intervention
git fetch --tags && git checkout vX.Y.Z      # lire le CHANGELOG avant
sed -i 's/^ORGASSI_VERSION=.*/ORGASSI_VERSION=vX.Y.Z/' .env
docker compose pull caddy                    # dernière image Caddy
docker compose build --pull                  # reconstruit OrgaSSI sur une image de base à jour
docker compose up -d
./scripts/verifier-installation.sh
```

Retour arrière : remettez l'ancienne valeur de `ORGASSI_VERSION` dans `.env` et `git checkout` de
l'ancienne version, puis `docker compose up -d` : l'image précédente est réutilisée sans reconstruction.
Les données restent compatibles, sauf mention contraire dans le CHANGELOG.

## Sauvegarde et restauration

**Contenu** : `data/` (équipe, absences, plannings, comptes, audit, réglages), `.env` (secrets) et
`certs/tls/` (certificat et clé). Le code se récupère sur GitHub.

**Chiffrement obligatoire** : l'archive est chiffrée **à la volée** pour une clé publique GPG ;
aucune copie en clair n'est écrite. Générez la paire de clés **hors de la VM**, gardez la clé privée
en deux exemplaires (coffre de mots de passe de l'équipe, et support hors ligne), et importez
seulement la clé publique pour root sur la VM : `sudo gpg --import cle-publique.asc`.

**Destination** : un partage monté (NAS, partage réseau) **hors de la VM** ; le script refuse un
simple dossier local, qui disparaîtrait avec la VM.

```bash
sudo tee /etc/cron.d/orgassi-sauvegarde >/dev/null <<'EOF'
MAILTO=root
0 2 * * * root ORGASSI_GPG_DESTINATAIRE=securite@mon-entreprise.fr /opt/orgassi/scripts/sauvegarde.sh /opt/orgassi /mnt/sauvegardes/orgassi
EOF
```

Les sauvegardes sont conservées 30 jours (`ORGASSI_GARDER_JOURS`). Chaque réussite est datée dans
`data/.derniere_sauvegarde`, que `verifier-installation.sh` contrôle (échec au-delà de 26 h).

**Tester la restauration** une fois à la mise en service, puis chaque trimestre, depuis un poste
qui détient la clé privée (rien n'est modifié sur le serveur) :

```bash
./scripts/tester-restauration.sh /mnt/sauvegardes/orgassi/orgassi_AAAAMMJJ_HHMMSS.tar.gz.gpg
```

**Restaurer** :

```bash
cd /opt/orgassi
docker compose down
sudo mv data data.ancien
gpg -d orgassi_AAAAMMJJ_HHMMSS.tar.gz.gpg | sudo tar -xz     # recrée data/ (et .env, certs/tls si besoin)
sudo chown -R 10001:10001 data && sudo chmod 700 data
docker compose up -d && ./scripts/verifier-installation.sh
```

## Exploitation

| Besoin | Commande |
|---|---|
| État des conteneurs | `docker compose ps` |
| Journaux applicatifs | `docker compose logs -f orgassi` |
| Journaux d'accès HTTPS | `docker compose logs -f caddy` |
| Journal d'audit | `sudo cat data/donnees/audit.log` (une ligne JSON par action ; `data/` n'est lisible qu'en root) |
| Santé (supervision) | `GET https://<domaine>/health` → `{"statut": "ok", "version": …}` ; en cas de problème, code 503 et `detail` |
| Contrôler config et données | `docker compose exec orgassi python -m orgassi verifier-config` |
| Gérer les comptes | `docker compose exec orgassi python -m orgassi utilisateur ...` |
| Purge RGPD manuelle | `docker compose exec orgassi python -m orgassi purger` (automatique chaque jour) |
| Contrôle complet | `./scripts/verifier-installation.sh` |
| Déconnecter toutes les sessions d'un compte | changer son mot de passe : `docker compose exec orgassi python -m orgassi utilisateur mdp <login>` |

### Incidents courants

| Symptôme | Cause probable | Action |
|---|---|---|
| `/health` en 503, `detail` cite un fichier | fichier YAML modifié à la main et invalide | `verifier-config` donne la ligne ; corriger ou restaurer le fichier depuis la sauvegarde |
| « Une autre modification est en cours » | une opération longue (envoi de mail, import) | réessayer quelques secondes plus tard |
| Le runner reçoit 401 | jeton changé d'un seul côté | voir « Renouveler le jeton » (étape 8) |
| Le runner reçoit 403 | adresse du runner hors de `ORGASSI_SEKOIA_IPS` | corriger `.env`, `docker compose up -d` |
| `raison: soc_indisponible` | absence importée après le planning | dans l'outil : « Compléter », ou « ⚡ Indispo soudaine » |
| Mauvaise manipulation dans la grille | — | bouton **Annuler** du message de confirmation |

Contacts (à compléter) : référent technique, suppléant, administrateur de la VM, interlocuteur Sekoia.

## Mesures de sécurité en place

- **Conteneur** : utilisateur non-root (uid 10001), système de fichiers en lecture seule hors `/data`,
  aucune capacité Linux, `no-new-privileges`, aucun port exposé en dehors du reverse proxy.
- **HTTPS** : HSTS, redirection depuis HTTP. Cookie de session `Secure`, `HttpOnly`, `SameSite=Strict`, d'une durée de 12 h.
- **Sessions révocables** : la déconnexion, le changement de mot de passe ou la suppression d'un compte
  invalident immédiatement toutes ses sessions, y compris un cookie copié.
- **Mots de passe** : hachés (scrypt), 12 caractères minimum, blocage de 15 min après 5 échecs.
- **Navigateur** : anti-CSRF (en-tête dédié + contrôle de l'origine), CSP stricte, `X-Frame-Options: DENY`, `nosniff`.
- **API Sekoia** : lecture seule, protégée par jeton et filtrable par adresse.
- **Données** : journal d'audit (y compris les appels du runner et le détail des changements d'équipe),
  purge automatique au-delà de la durée de rétention, aucun motif médical stocké, aucun motif d'absence
  transmis à Sekoia. Écritures atomiques et verrouillées : un arrêt brutal ne laisse pas de fichier à moitié écrit.
- **Exports** : les cellules commençant par `=`, `+`, `-` ou `@` sont neutralisées (pas d'injection de formule dans Excel).
- **Sauvegardes** : chiffrées à la volée, hors de la VM, restauration testable sans toucher au serveur.
- **Dépendances** : versions figées, mises à jour proposées par Dependabot (Python, image de base,
  Caddy, actions), CI à chaque modification (tests, `pip-audit`, construction et démarrage de l'image,
  validation du docker-compose et du reverse proxy). Ressources du conteneur limitées (mémoire, processus, CPU).

## Évolutions prévues

- **SSO d'entreprise** : placer un proxy d'authentification (ex. oauth2-proxy) devant OrgaSSI dans
  `docker-compose.yml`, et faire lire à OrgaSSI l'identité transmise par ce proxy à la place des comptes locaux.
- **Base SQLite avec identifiants stables** pour les personnes (au lieu du nom), avec une version du
  format de données et des migrations. Le stockage est isolé dans `config.py` et `stockage.py`.
- **Catalogue de créneaux** (SOC, BAL, puis éventuellement astreinte de nuit / week-end) au lieu de
  deux rôles fixes, si l'organisation l'exige.
- **Rôles** (lecture seule / planificateur / administrateur) et description OpenAPI de l'API Sekoia.
- **Import Horoquartz par API ou export CSV** plutôt que par PDF, à demander aux RH.
- **Publication de l'image** dans un registre (GitHub Container Registry) depuis la CI, pour ne plus
  construire l'image sur le serveur.
