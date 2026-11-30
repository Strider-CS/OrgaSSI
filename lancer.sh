#!/usr/bin/env bash
# OrgaSSI — lancement simple (démo, poste local, environnement non pro).
#   ./lancer.sh            → http://localhost:8501 (accessible depuis cette machine uniquement)
#   ./lancer.sh --reseau   → accessible depuis les autres postes (HTTP non chiffré : démo seulement)
# Pour la production, utiliser Docker : voir DEPLOIEMENT.md.
set -euo pipefail
cd "$(dirname "$0")"

HOTE=127.0.0.1
if [ "${1:-}" = "--reseau" ]; then
  HOTE=0.0.0.0
  echo "ATTENTION : accès réseau en HTTP non chiffré — à réserver à une démo sur un réseau de confiance."
fi
PORT="${ORGASSI_PORT:-8501}"

# Certificats : bundle créé par demo.sh (proxy d'entreprise) sinon magasin du système
CA="${ORGASSI_CA_BUNDLE:-}"
[ -z "$CA" ] && [ -f ca-bundle.pem ] && CA="$PWD/ca-bundle.pem"
[ -z "$CA" ] && [ -f /etc/ssl/certs/ca-certificates.crt ] && CA=/etc/ssl/certs/ca-certificates.crt

if [ ! -x .venv/bin/python ]; then
  echo "Installation de l'environnement Python (première fois uniquement)…"
  if command -v uv >/dev/null 2>&1; then
    uv venv -q .venv
    SSL_CERT_FILE="${CA:-}" uv pip install -q --python .venv/bin/python -r requirements.txt
  else
    python3 -m venv .venv || {
      echo "Le module venv de Python est absent. Installez-le : sudo apt install python3-venv"
      rm -rf .venv; exit 1; }
    if [ -n "$CA" ]; then export PIP_CERT="$CA"; fi
    .venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
  fi
fi

.venv/bin/python -m orgassi demo
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo "OrgaSSI : http://localhost:$PORT$( [ "$HOTE" = 0.0.0.0 ] && [ -n "$IP" ] && echo "  (réseau : http://$IP:$PORT)")"
echo "Arrêt : Ctrl+C"
exec .venv/bin/python -m orgassi.web --hote "$HOTE" --port "$PORT"
