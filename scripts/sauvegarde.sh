#!/usr/bin/env bash
# Sauvegarde chiffrée d'une installation OrgaSSI (à planifier chaque nuit, voir DEPLOIEMENT.md) :
#   ORGASSI_GPG_DESTINATAIRE=securite@exemple.fr scripts/sauvegarde.sh /opt/orgassi /mnt/sauvegardes/orgassi
#
# Contenu : data/ (équipe, absences, plannings, comptes, audit), .env (secrets) et certs/tls/
# (certificat et clé) : de quoi reconstruire la VM sans attendre un nouveau certificat.
# - Chiffrement GPG obligatoire, en flux : aucun fichier en clair n'est jamais écrit.
#   (Pour un test sans chiffrement : ORGASSI_SANS_CHIFFREMENT=1, déconseillé.)
# - La destination doit être un point de montage (partage, NAS), sauf ORGASSI_DEST_LOCALE=1 :
#   évite de « sauvegarder » sur le disque de la VM quand le partage n'est pas monté.
# - En cas de succès, la date est écrite dans data/.derniere_sauvegarde (contrôlée par
#   verifier-installation.sh). En cas d'échec : message sur la sortie d'erreur et code ≠ 0.
set -euo pipefail
umask 077

USAGE="usage : sauvegarde.sh <dossier_installation> <destination>"
INSTALL="${1:?$USAGE}"
DEST="${2:?$USAGE}"
GARDER_JOURS="${ORGASSI_GARDER_JOURS:-30}"

echec() { echo "SAUVEGARDE ORGASSI EN ÉCHEC : $*" >&2; exit 1; }

[ -d "$INSTALL/data" ] || echec "$INSTALL/data introuvable (dossier d'installation attendu, ex. /opt/orgassi)."
if [ "${ORGASSI_DEST_LOCALE:-0}" != "1" ]; then
  RACINE="$DEST"
  while [ ! -d "$RACINE" ] && [ "$RACINE" != "/" ]; do RACINE=$(dirname "$RACINE"); done
  until mountpoint -q "$RACINE" || [ "$RACINE" = "/" ]; do RACINE=$(dirname "$RACINE"); done
  [ "$RACINE" != "/" ] || echec "$DEST n'est pas sur un partage monté (ORGASSI_DEST_LOCALE=1 pour forcer)."
fi
mkdir -p "$DEST"

ELEMENTS=(data)
[ -f "$INSTALL/.env" ] && ELEMENTS+=(.env)
[ -d "$INSTALL/certs/tls" ] && ELEMENTS+=(certs/tls)
NOM="orgassi_$(date +%Y%m%d_%H%M%S).tar.gz"

if [ "${ORGASSI_SANS_CHIFFREMENT:-0}" = "1" ]; then
  FICHIER="$DEST/$NOM"
  echo "ATTENTION : sauvegarde NON chiffrée (données personnelles et secrets en clair)." >&2
  tar -czf "$FICHIER.partiel" -C "$INSTALL" "${ELEMENTS[@]}"
else
  [ -n "${ORGASSI_GPG_DESTINATAIRE:-}" ] || echec "ORGASSI_GPG_DESTINATAIRE non défini (clé publique de chiffrement)."
  FICHIER="$DEST/$NOM.gpg"
  # trust-model always : la clé a été importée volontairement par l'administrateur ; sans cela,
  # gpg en mode batch refuse une clé non certifiée et la sauvegarde échoue chaque nuit.
  tar -czf - -C "$INSTALL" "${ELEMENTS[@]}" \
    | gpg --batch --yes --trust-model always --encrypt --recipient "$ORGASSI_GPG_DESTINATAIRE" \
          --output "$FICHIER.partiel"
fi
trap 'rm -f "$FICHIER.partiel"' EXIT
[ -s "$FICHIER.partiel" ] || echec "archive vide."
mv "$FICHIER.partiel" "$FICHIER"
trap - EXIT

find "$DEST" -maxdepth 1 -name 'orgassi_*' -type f -mtime "+$GARDER_JOURS" -delete
date -Iseconds > "$INSTALL/data/.derniere_sauvegarde" 2>/dev/null \
  || echo "(date de dernière sauvegarde non écrite dans data/)" >&2
echo "Sauvegarde : $FICHIER ($(du -h "$FICHIER" | cut -f1), contenu : ${ELEMENTS[*]})"
