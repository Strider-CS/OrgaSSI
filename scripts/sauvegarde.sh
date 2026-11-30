#!/usr/bin/env bash
# Sauvegarde du dossier de données OrgaSSI (à planifier en cron, ex. tous les jours à 2h) :
#   0 2 * * * /opt/orgassi/scripts/sauvegarde.sh /opt/orgassi/data /srv/sauvegardes/orgassi
# Chiffrement GPG si ORGASSI_GPG_DESTINATAIRE est défini (recommandé : données personnelles).
set -euo pipefail
SOURCE="${1:?dossier de données}"
DEST="${2:?dossier de destination}"
GARDER_JOURS="${ORGASSI_GARDER_JOURS:-30}"

mkdir -p "$DEST"
umask 077
FICHIER="$DEST/orgassi_$(date +%Y%m%d_%H%M%S).tar.gz"
tar -czf "$FICHIER" -C "$(dirname "$SOURCE")" "$(basename "$SOURCE")"
if [ -n "${ORGASSI_GPG_DESTINATAIRE:-}" ]; then
  gpg --batch --yes --encrypt --recipient "$ORGASSI_GPG_DESTINATAIRE" --output "$FICHIER.gpg" "$FICHIER"
  rm -f "$FICHIER"
  FICHIER="$FICHIER.gpg"
fi
find "$DEST" -name 'orgassi_*' -type f -mtime "+$GARDER_JOURS" -delete
echo "Sauvegarde : $FICHIER"
