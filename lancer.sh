#!/usr/bin/env bash
# Lancement LOCAL (développement / test) : http://localhost:8501
# En production, utiliser Docker (voir DEPLOIEMENT.md).
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  uv venv .venv -q
  uv pip install -q --system-certs --python .venv/bin/python -r requirements-dev.txt
fi
if ! .venv/bin/python -m orgassi utilisateur liste | grep -q " actif "; then
  if [ -t 0 ]; then
    echo "Aucun compte : création du premier compte."
    read -rp "Identifiant : " IDENT
    .venv/bin/python -m orgassi utilisateur ajouter "$IDENT"
  else
    echo "ATTENTION : aucun compte. Créez-en un : .venv/bin/python -m orgassi utilisateur ajouter <identifiant>"
  fi
fi
exec .venv/bin/python -m orgassi.web "$@"
