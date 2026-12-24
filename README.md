# OrgaSSI — Planning SOC / BAL

Outil interne de l'équipe sécurité : génère chaque semaine le planning des rôles **SOC**
(alertes et cases) et **BAL** (boîte aux lettres de l'équipe), de façon équitable, en tenant compte
des congés (import Horoquartz), des jours fériés et des préférences ; diffuse l'organisation par
mail et l'exporte pour Sekoia.

- **Utilisation** : ce fichier.
- **Installation en production** (VM Linux + Docker, adresse `https://orgassi.<domaine>`, checklist
  de conformité) : [DEPLOIEMENT.md](DEPLOIEMENT.md).
- **Historique des versions** : [CHANGELOG.md](CHANGELOG.md).
- **Signaler une faille** : [SECURITY.md](SECURITY.md). Licence : [MIT](LICENSE).

## Essayer en une commande (démo, environnement non pro)

Prérequis : Linux / WSL / macOS avec `python3` (≥ 3.10), `curl`, `tar`. Ni Docker, ni droits administrateur.

```bash
curl -fsSL https://raw.githubusercontent.com/Strider-CS/OrgaSSI/main/demo.sh | bash
```

- Installe dans `~/orgassi-demo`, crée une **équipe d'exemple** et un compte `admin` dont le mot de
  passe s'affiche une fois, puis ouvre l'outil sur **http://localhost:8501**.
- Pour une démo depuis d'autres postes : `… | bash -s -- --reseau` (HTTP non chiffré : réseau de confiance uniquement).
- **Proxy d'entreprise qui inspecte le HTTPS** (erreur de certificat) : ajoutez `-k` à `curl` pour
  cette commande ; le script détecte le proxy, affiche son certificat et demande confirmation avant
  de l'utiliser — pour cette installation seulement, sans modifier le système.
- Relancer plus tard : `~/orgassi-demo/lancer.sh`. Le relancer `demo.sh` met le code à jour sans toucher aux données.

Pour la **production** (VM, nom DNS et certificat d'entreprise, comptes, sauvegardes, conformité) :
suivre [DEPLOIEMENT.md](DEPLOIEMENT.md) étape par étape.

## Développement local

```bash
./lancer.sh     # environnement Python + compte admin si besoin → http://localhost:8501
```

Comptes et tâches en ligne de commande :

```bash
.venv/bin/python -m orgassi utilisateur ajouter|mdp|supprimer|liste [identifiant]
.venv/bin/python -m orgassi generer  [--semaine 2026-W49] [--tout] # complète la semaine (défaut : la prochaine) ; --tout repropose
.venv/bin/python -m orgassi verifier-config                        # contrôle config.yaml et les données (ligne fautive)
.venv/bin/python -m orgassi verifier | exporter
.venv/bin/python -m orgassi envoyer  [--mois] [--simulation]       # mail d'organisation
.venv/bin/python -m orgassi sekoia   [--mois]                      # export JSON pour Sekoia
.venv/bin/python -m orgassi purger                                 # purge RGPD manuelle
```

## L'interface

Un seul écran : la **grille équipe × jours** de la semaine.

- **Clic sur une case** → SOC / BAL / Libre, ou « Absent(e) » avec motif et date de fin.
- **Clavier** : survoler une case (ou l'atteindre avec `Tab` puis les flèches) et taper `S` (SOC),
  `B` (BAL), `Suppr` (libérer), `A` (absence) ; `Entrée` ouvre le menu de la case ;
  `←` / `→` hors de la grille pour changer de semaine, `Échap` pour fermer.
- **Annuler** : chaque modification (case, proposition, import) peut être annulée depuis le message de confirmation.
- Attribuer quelqu'un sur un créneau déjà pris **remplace** l'ancien titulaire.
- **⚙ Proposer** : « Compléter les cases vides » (garde vos choix) ou « Tout reproposer ».
- En-tête de colonne : couverture du jour ; colonnes de droite : charge de la semaine et cumul
  SOC · BAL sur la fenêtre d'équité.
- **✉ Mail à l'équipe** : organisation de la **semaine** ou du **mois**, avec aperçu avant envoi ;
  l'envoi est refusé sans planning et signale les cases vides.
  Après envoi, toute modification est signalée et le mail suivant est un « [Mise à jour] » qui met
  en évidence les changements. (Invitations Outlook par créneau : `messagerie.invitations: true`.)
- **⚡ Indispo soudaine** (ou depuis une case SOC/BAL) : marque la personne absente, propose un
  remplaçant pour chacun de ses créneaux (modifiable), sans toucher au reste ; option pour prévenir
  l'équipe. L'équité se rattrape d'elle-même les semaines suivantes.
- **📥 Horoquartz** : import des absences depuis le PDF eTemptation (voir plus bas).
- **👥 Équipe** : membres, emails, nom Horoquartz, identifiant Sekoia, jours non travaillés, préférences.
- **⬇ Exporter** : Excel, CSV, et **Pour Sekoia…** (JSON / CSV).
- **Brouillon automatique** : à partir du jeudi, la semaine suivante est préparée (non envoyée)
  si personne ne l'a fait, pour que Sekoia ait toujours une semaine d'avance.
- **💡 Idées** : boîte à idées de l'équipe sur l'outil (amélioration, bug, nouvelle fonctionnalité) ;
  chacun vote 👍, suit le statut (nouveau → à l'étude → prévu → fait / refusé) et peut répondre.

## Règles de planification

- Chaque jour ouvré non férié : 1 SOC + 1 BAL, deux personnes différentes.
- Personnes absentes ou en jour non travaillé jamais attribuées.
- Équité : au plus `max_creneaux_semaine` (2) créneaux par personne et par semaine, sauf si les
  absences l'imposent ; sur `semaines_historique` semaines, ceux qui ont fait le moins de SOC
  (resp. BAL) passent en priorité.
- Préférences (« préfère » / « évite », sur un rôle et/ou un jour) : prises en compte si possible.
- Moins de 2 personnes disponibles un jour → le SOC est couvert en priorité et une alerte est levée.
- Résultat reproductible (même entrée → même planning).

## Absences depuis Horoquartz

1. Dans eTemptation : **Planning d'équipe** → mois voulu → **Imprimer** (PDF).
2. Dans OrgaSSI : **📥 Horoquartz**, ou glisser le PDF n'importe où sur la page.
3. Relire l'aperçu (absences ajoutées / retirées, conflits), puis **Appliquer**.

- Les absences importées sont marquées **HQ**. Un nouvel import remplace les absences HQ de la
  période (un congé annulé dans Horoquartz disparaît) ; les absences saisies à la main ne sont pas
  touchées. Les absences annulées (icône ✕ dans le PDF) sont ignorées.
- Tout libellé compte comme absence (ABSENCE, CONGÉ PAYÉ, JFO, RTT…) sauf ceux de
  `horoquartz.libelles_disponibles` (télétravail, consigne = télétravail des collègues…).
- Le PDF n'est jamais conservé sur le serveur (lu en mémoire).

## Export pour Sekoia

Fichier `orgassi_planning_<semaine|mois>.json` : pour chaque jour ouvré, la personne **SOC**
(destinataire des alertes), la BAL, les disponibles et les absents (sans motif), avec email et
identifiant Sekoia. Si la personne prévue est absente ou désactivée, elle n'est **jamais** désignée :
le jour est signalé `a_repourvoir`. Format décrit en tête de [`orgassi/sekoia.py`](orgassi/sekoia.py).

Une **API en lecture seule** est aussi disponible pour les **playbooks Sekoia**, appelée par le
**local runner** depuis le réseau interne (jeton dédié et filtrage par adresse, voir
[DEPLOIEMENT.md](DEPLOIEMENT.md#intégration-sekoia-local-runner)). OrgaSSI dit *qui* et *quand* ;
les playbooks attribuent les alertes et créent les évènements Outlook.

```
GET /api/sekoia/v1/maintenant                      Authorization: Bearer <jeton>   (qui est de service ?)
GET /api/sekoia/v1/aujourdhui
GET /api/sekoia/v1/planning?du=AAAA-MM-JJ&au=…     (93 jours max, avec horaires de chaque créneau)
```

## Sécurité et données personnelles

- Accès par compte nominatif (mot de passe ≥ 12 caractères, haché scrypt), session de 12 h
  révocable (déconnexion, changement de mot de passe, suppression), blocage après 5 échecs ;
  prévu pour être remplacé par le SSO de l'entreprise.
- Protection CSRF, en-têtes de sécurité stricts (CSP sans ressource externe), HTTPS via le reverse proxy.
- **Journal d'audit** (`audit.log`) : connexions, modifications, envois, imports, appels de l'API Sekoia — qui, quoi, quand.
- Écritures atomiques et verrouillées (plusieurs utilisateurs, tâche planifiée et CLI en même temps) ;
  fichiers modifiés à la main contrôlés avec un message clair (`verifier-config`, `/health`).
- Exports Excel / CSV protégés contre l'injection de formules.
- **RGPD** : aucun motif médical stocké (« Maladie » → « Indisponible »), purge automatique des
  absences, plannings, exports et journaux au-delà de `donnees.retention_mois` (12 mois).
- Les données (`donnees/`, `data/`, `config.yaml`, `.env`, PDF) ne sont **jamais versionnées**.

## Structure du code

| Module | Rôle |
|---|---|
| `orgassi/planificateur.py` | Moteur de planification (coût + recherche locale) et vérifications |
| `orgassi/service.py`, `rattrapage.py` | Actions métier (cases, génération, indisponibilité soudaine) |
| `orgassi/horoquartz.py`, `import_absences.py` | Lecture du PDF eTemptation et import des absences |
| `orgassi/diffusion.py`, `notification.py` | Mail d'organisation, suivi de diffusion, transports (dossier / SMTP) |
| `orgassi/sekoia.py` | Export JSON / CSV et API pour Sekoia (local runner) |
| `orgassi/idees.py` | Boîte à idées de l'équipe |
| `orgassi/securite.py` | Comptes, limitation des tentatives, jeton Sekoia, audit, purge RGPD |
| `orgassi/web.py`, `orgassi/static/` | Serveur web (API JSON) et interface |
| `orgassi/config.py`, `stockage.py`, `verrou.py` | Configuration, stockage fichiers (écriture atomique), verrou inter-processus |

Données d'une installation (dossier `ORGASSI_DIR`) : `config.yaml`, `donnees/` (équipe, absences,
plannings, comptes, idées, audit), `sortie/` (exports, mails en mode test).

## Contribuer

1. Branche à partir de `main`, puis pull request ; la CI lance les tests et `pip-audit`, construit et démarre l'image.
   Des agents de revue Claude Code sont fournis dans `.claude/agents/` (ergonomie, architecture,
   contradicteur, sécurité, qualité des tests, exploitation), avec un format de rapport commun.
2. Tests : `.venv/bin/python -m pytest -q`.
3. Mettre à jour [CHANGELOG.md](CHANGELOG.md) ; une version = un tag `vX.Y.Z`.
