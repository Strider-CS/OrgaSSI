#!/usr/bin/env bash
# Contrôle d'une installation OrgaSSI (à lancer sur le serveur, ou depuis un poste pour la partie réseau).
#   ./scripts/verifier-installation.sh orgassi.mon-entreprise.local
# Affiche OK / ATTENTION / ÉCHEC pour chaque point ; code de retour 1 s'il y a au moins un échec.
set -uo pipefail

DOMAINE="${1:-}"
if [ -z "$DOMAINE" ] && [ -f .env ]; then
  DOMAINE=$(grep -E '^ORGASSI_DOMAINE=' .env | cut -d= -f2-)
fi
[ -n "$DOMAINE" ] || { echo "Usage : $0 <nom DNS de l'outil>"; exit 2; }

ECHECS=0
ok()   { printf '  \033[32mOK\033[0m        %s\n' "$*"; }
warn() { printf '  \033[33mATTENTION\033[0m %s\n' "$*"; }
ko()   { printf '  \033[31mÉCHEC\033[0m     %s\n' "$*"; ECHECS=$((ECHECS + 1)); }

echo "Vérification de https://$DOMAINE"
echo
echo "Réseau et nom"
IP=$(getent hosts "$DOMAINE" | awk '{print $1; exit}')
if [ -n "$IP" ]; then ok "le nom $DOMAINE résout vers $IP"; else ko "le nom $DOMAINE ne résout pas (enregistrement DNS à créer)"; fi

CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://$DOMAINE/" 2>/dev/null || true)
case "$CODE" in
  301|302|307|308) ok "http:// redirige vers https:// ($CODE)" ;;
  000) warn "port 80 injoignable (la redirection vers HTTPS ne fonctionnera pas)" ;;
  *) ko "http:// répond $CODE au lieu de rediriger" ;;
esac

echo
echo "Certificat HTTPS"
if curl -s -o /dev/null --max-time 10 "https://$DOMAINE/health"; then
  ok "certificat reconnu par ce poste (aucun avertissement navigateur attendu)"
else
  ko "certificat non reconnu par ce poste (voir « Certificat HTTPS » dans DEPLOIEMENT.md)"
fi
CERT=$(echo | openssl s_client -servername "$DOMAINE" -connect "$DOMAINE:443" 2>/dev/null | openssl x509 -noout -subject -issuer -enddate -ext subjectAltName 2>/dev/null)
if [ -n "$CERT" ]; then
  EMETTEUR=$(echo "$CERT" | sed -n 's/^issuer=//p')
  FIN=$(echo "$CERT" | sed -n 's/^notAfter=//p')
  echo "$CERT" | grep -q "DNS:$DOMAINE" && ok "le certificat couvre $DOMAINE" || ko "le certificat ne mentionne pas $DOMAINE (SAN)"
  printf '  %-9s %s\n' "" "émis par : $EMETTEUR"
  RESTE=$(( ($(date -d "$FIN" +%s) - $(date +%s)) / 86400 ))
  if [ "$RESTE" -lt 0 ]; then ko "certificat expiré ($FIN)"
  elif [ "$RESTE" -lt 30 ]; then warn "certificat expire dans $RESTE jours ($FIN)"
  else ok "certificat valide encore $RESTE jours"; fi
  echo "$EMETTEUR" | grep -qi "caddy" && warn "certificat de l'autorité interne de Caddy : préférer un certificat d'entreprise"
else
  ko "impossible de lire le certificat sur $DOMAINE:443"
fi

echo
echo "Application"
SANTE=$(curl -sk --max-time 10 "https://$DOMAINE/health" || true)
echo "$SANTE" | grep -q '"statut":"ok"'  && ok "/health répond ok" || ko "/health ne répond pas ok ($(echo "$SANTE" | tr -s '\n ' ' ' | cut -c1-60))"
EN_TETES=$(curl -sk -D - -o /dev/null --max-time 10 "https://$DOMAINE/login" || true)
for h in Strict-Transport-Security Content-Security-Policy X-Frame-Options X-Content-Type-Options; do
  echo "$EN_TETES" | grep -qi "^$h:" && ok "en-tête $h présent" || ko "en-tête $h absent"
done
CODE=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 10 "https://$DOMAINE/api/semaine/courante")
[ "$CODE" = "401" ] && ok "l'API exige une connexion (401 sans session)" || ko "l'API répond $CODE sans session"
CODE=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 10 "https://$DOMAINE/api/sekoia/v1/maintenant")
case "$CODE" in
  401|403) ok "l'API Sekoia exige le jeton ($CODE sans jeton)" ;;
  *) ko "l'API Sekoia répond $CODE sans jeton" ;;
esac

# Contrôles locaux, seulement sur le serveur (dossier d'installation courant)
if [ -f docker-compose.yml ] && command -v docker >/dev/null 2>&1; then
  echo
  echo "Serveur"
  if docker compose ps --format '{{.Service}} {{.Status}}' 2>/dev/null | grep -q "^orgassi .*healthy"; then
    ok "conteneur orgassi en bonne santé"
  else
    ko "conteneur orgassi absent ou non « healthy » (docker compose ps)"
  fi
  if [ -f .env ]; then
    [ "$(stat -c %a .env)" = "600" ] && ok ".env protégé (600)" || ko ".env lisible par d'autres (chmod 600 .env)"
    grep -qE '^ORGASSI_SECRET_KEY=.{32,}' .env && ok "clé de session définie" || ko "ORGASSI_SECRET_KEY vide ou trop courte"
    if grep -qE '^ORGASSI_SEKOIA_TOKEN=.+' .env && ! grep -qE '^ORGASSI_SEKOIA_IPS=.+' .env; then
      warn "API Sekoia activée sans filtrage par adresse (ORGASSI_SEKOIA_IPS)"
    fi
  else
    ko "fichier .env absent"
  fi
  if [ -d data ]; then
    [ "$(stat -c %a data)" = "700" ] && ok "dossier data protégé (700)" || warn "dossier data : droits $(stat -c %a data), 700 recommandé"
  fi
  if [ -f /etc/cron.d/orgassi-sauvegarde ]; then ok "sauvegarde planifiée (/etc/cron.d/orgassi-sauvegarde)"
  else warn "aucune sauvegarde planifiée dans /etc/cron.d/orgassi-sauvegarde (voir « Sauvegarde »)"; fi
  DERNIERE=$(cat data/.derniere_sauvegarde 2>/dev/null || sudo -n cat data/.derniere_sauvegarde 2>/dev/null || true)
  if [ -n "$DERNIERE" ]; then
    AGE=$(( ($(date +%s) - $(date -d "$DERNIERE" +%s)) / 3600 ))
    if [ "$AGE" -le 26 ]; then ok "dernière sauvegarde réussie il y a ${AGE} h"
    else ko "dernière sauvegarde réussie il y a ${AGE} h (plus de 26 h : voir le courrier de root / le cron)"; fi
  else
    warn "aucune sauvegarde réussie enregistrée (data/.derniere_sauvegarde)"
  fi
  LIBRE=$(df -P data 2>/dev/null | awk 'NR==2 {print $5}' | tr -d %)
  if [ -n "$LIBRE" ]; then
    [ "$LIBRE" -lt 85 ] && ok "disque des données occupé à ${LIBRE} %" || ko "disque des données occupé à ${LIBRE} %"
  fi
  if docker compose exec -T orgassi python -m orgassi verifier-config >/dev/null 2>&1; then
    ok "configuration et données valides (verifier-config)"
  else
    ko "configuration ou données invalides : docker compose exec orgassi python -m orgassi verifier-config"
  fi
fi

echo
if [ "$ECHECS" -eq 0 ]; then echo "Aucun échec."; else echo "$ECHECS échec(s) à corriger."; exit 1; fi
