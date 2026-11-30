#!/usr/bin/env bash
# OrgaSSI — récupérer et lancer l'outil en une commande (démo / environnement non pro).
# Sans Docker ni droits administrateur ; prérequis : python3 (≥ 3.10), curl, tar.
#
#   curl -fsSL https://raw.githubusercontent.com/Strider-CS/OrgaSSI/main/demo.sh | bash
#
# Derrière un proxy d'entreprise qui inspecte le HTTPS, ajouter -k à curl pour CETTE commande
# seulement : le script détecte ensuite le proxy, vous montre son certificat et vous demande
# confirmation avant de lui faire confiance (pour cette installation uniquement).
#
# Options (après « bash -s -- ») :  --reseau   rendre l'outil accessible depuis les autres postes
# Variables : ORGASSI_DEMO_DIR (défaut ~/orgassi-demo), ORGASSI_REF (défaut main), ORGASSI_PORT (8501)
set -euo pipefail

DEPOT="Strider-CS/OrgaSSI"
REF="${ORGASSI_REF:-main}"
DIR="${ORGASSI_DEMO_DIR:-$HOME/orgassi-demo}"

info()   { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
erreur() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

# --- Prérequis ---------------------------------------------------------------
for outil in python3 curl tar; do
  command -v "$outil" >/dev/null 2>&1 || erreur "$outil est requis (ex. sudo apt install $outil)."
done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
  || erreur "Python 3.10 ou plus récent est requis (version actuelle : $(python3 -V 2>&1))."
mkdir -p "$DIR"

# --- Proxy d'entreprise : HTTPS intercepté ? ------------------------------------
CURL_CA=()
if ! curl -fsS -o /dev/null --max-time 20 https://github.com 2>/dev/null; then
  command -v openssl >/dev/null 2>&1 || erreur "Connexion HTTPS impossible et openssl absent pour diagnostiquer."
  info "Le certificat HTTPS présenté n'est pas reconnu : proxy d'entreprise probable."
  TMP=$(mktemp -d)
  openssl s_client -showcerts -servername github.com -connect github.com:443 </dev/null 2>/dev/null \
    | awk -v d="$TMP" '/BEGIN CERTIFICATE/{n++} n{print > (d "/c" n ".pem")}'
  NB=$(ls "$TMP"/c*.pem 2>/dev/null | wc -l)
  [ "$NB" -ge 2 ] || erreur "Impossible de récupérer la chaîne du proxy. Demandez son certificat racine à l'informatique."
  echo
  echo "  Certificat(s) de l'autorité qui signe le trafic HTTPS sur ce réseau :"
  for i in $(seq 2 "$NB"); do
    echo "   • $(openssl x509 -in "$TMP/c$i.pem" -noout -subject | sed 's/^subject=//')"
    echo "     SHA-256 : $(openssl x509 -in "$TMP/c$i.pem" -noout -fingerprint -sha256 | cut -d= -f2)"
  done
  echo
  echo "  Ne confirmez que s'il s'agit bien du proxy de votre entreprise (au besoin, comparez"
  echo "  l'empreinte avec celle fournie par l'informatique)."
  REPONSE=""
  if [ -r /dev/tty ]; then read -rp "  Faire confiance à ce certificat pour cette installation ? [o/N] " REPONSE </dev/tty; fi
  [[ "$REPONSE" =~ ^[oOyY]$ ]] || erreur "Installation annulée."
  { [ -f /etc/ssl/certs/ca-certificates.crt ] && cat /etc/ssl/certs/ca-certificates.crt
    for i in $(seq 2 "$NB"); do cat "$TMP/c$i.pem"; done; } > "$DIR/ca-bundle.pem"
  rm -rf "$TMP"
  CURL_CA=(--cacert "$DIR/ca-bundle.pem")
  curl -fsS -o /dev/null --max-time 20 ${CURL_CA[@]+"${CURL_CA[@]}"} https://github.com \
    || erreur "Toujours impossible de joindre GitHub avec ce certificat."
  info "Certificat du proxy enregistré dans $DIR/ca-bundle.pem (utilisé par OrgaSSI uniquement)."
fi

# --- Téléchargement (les données existantes ne sont jamais écrasées) -------------
info "Téléchargement d'OrgaSSI ($REF) dans $DIR…"
curl -fsSL --max-time 120 ${CURL_CA[@]+"${CURL_CA[@]}"} "https://codeload.github.com/$DEPOT/tar.gz/$REF" \
  | tar -xz --strip-components=1 -C "$DIR"

# --- Installation et lancement ---------------------------------------------------
cd "$DIR"
info "Installation et démarrage…"
exec ./lancer.sh "$@"
