#!/usr/bin/env bash
# Test de restauration « à blanc » : déchiffre une sauvegarde dans un dossier temporaire et vérifie
# que les données sont lisibles par OrgaSSI, sans toucher à l'installation en service.
#   scripts/tester-restauration.sh /mnt/sauvegardes/orgassi/orgassi_AAAAMMJJ_HHMMSS.tar.gz.gpg
# À faire chaque trimestre, sur une machine qui détient la clé privée GPG ; consigner le résultat.
set -euo pipefail
ARCHIVE="${1:?usage : tester-restauration.sh ARCHIVE.tar.gz.gpg}"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

case "$ARCHIVE" in
  *.gpg) gpg --batch --decrypt "$ARCHIVE" | tar -xz -C "$TMP" ;;
  *)     tar -xzf "$ARCHIVE" -C "$TMP" ;;
esac
echo "Contenu : $(cd "$TMP" && ls -A | tr '\n' ' ')"
[ -d "$TMP/data/donnees" ] || { echo "ÉCHEC : data/donnees absent de l'archive"; exit 1; }

if command -v docker >/dev/null 2>&1 && docker image inspect "orgassi:${ORGASSI_VERSION:-local}" >/dev/null 2>&1; then
  docker run --rm --network none -v "$TMP/data:/data:ro" -e ORGASSI_DIR=/data \
    "orgassi:${ORGASSI_VERSION:-local}" python -m orgassi verifier-config
elif [ -x "$(dirname "$0")/../.venv/bin/python" ]; then
  ORGASSI_DIR="$TMP/data" "$(dirname "$0")/../.venv/bin/python" -m orgassi verifier-config
else
  echo "Archive déchiffrée et extraite ; installez Docker ou le venv pour vérifier son contenu."
fi
echo "Test de restauration réussi : $(date -Iseconds)"
