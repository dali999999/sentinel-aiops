#!/usr/bin/env bash
# Sauvegarde et restauration des certificats HTTPS entre deux sessions.
# Let's Encrypt limite à 5 certificats par semaine pour un même nom : comme le cluster
# est recréé à chaque session, sans cette sauvegarde chaque `make up` en redemanderait.
#   save    : appelé par `make down`, avant la destruction
#   restore : appelé par `make gitops`, AVANT qu'Argo CD ne crée les applications
set -euo pipefail

ACTION=${1:?usage : tls-backup.sh save|restore}
# Certificats concernés : « namespace/secret »
CERTS=${TLS_CERTS:-"shop/shop-tls observability/grafana-tls"}
DIR=${TLS_BACKUP_DIR:-$HOME/.config/sentinel/tls}
KUBECTL=(kubectl --request-timeout=15s)

save_one() { # $1 = namespace, $2 = secret
  local ns=$1 name=$2 file="$DIR/$1-$2.json" issuer
  if ! "${KUBECTL[@]}" -n "$ns" get secret "$name" >/dev/null 2>&1; then
    echo "ℹ️  $ns/$name : pas de certificat à sauvegarder"; return 0
  fi
  issuer=$("${KUBECTL[@]}" -n "$ns" get secret "$name" -o jsonpath='{.metadata.annotations.cert-manager\.io/issuer-name}')
  if [ "$issuer" != "letsencrypt-prod" ]; then
    echo "ℹ️  $ns/$name : émis par « $issuer », pas de sauvegarde (seule la production a un quota serré)"; return 0
  fi
  mkdir -p "$DIR" && chmod 700 "$DIR"
  # On retire ce qui est propre à ce cluster-ci (identifiants, versions...)
  ( umask 077
    "${KUBECTL[@]}" -n "$ns" get secret "$name" -o json | python3 -c '
import json, sys
s = json.load(sys.stdin)
for k in ("resourceVersion", "uid", "creationTimestamp", "managedFields", "ownerReferences", "selfLink"):
    s["metadata"].pop(k, None)
json.dump(s, sys.stdout)' > "$file.tmp" && mv "$file.tmp" "$file" )
  echo "✅ $ns/$name : sauvegardé (hors Git) dans $file"
}

restore_one() { # $1 = namespace, $2 = secret
  local ns=$1 name=$2 file="$DIR/$1-$2.json"
  if [ ! -f "$file" ]; then
    echo "ℹ️  $ns/$name : aucune sauvegarde, cert-manager en demandera un"; return 0
  fi
  # Un certificat qui expire dans moins de 10 jours n'est pas restauré : cert-manager en redemandera un
  if ! python3 -c 'import json, base64, sys; sys.stdout.write(base64.b64decode(json.load(open(sys.argv[1]))["data"]["tls.crt"]).decode())' "$file" \
       | openssl x509 -noout -checkend 864000 >/dev/null; then
    echo "ℹ️  $ns/$name : sauvegarde trop proche de son expiration, non restaurée"; return 0
  fi
  "${KUBECTL[@]}" create namespace "$ns" --dry-run=client -o yaml | "${KUBECTL[@]}" apply -f - >/dev/null
  "${KUBECTL[@]}" apply -f "$file" >/dev/null
  echo "✅ $ns/$name : restauré, cert-manager le réutilisera"
}

case "$ACTION" in
  save | restore)
    for c in $CERTS; do
      "${ACTION}_one" "${c%%/*}" "${c#*/}"
    done
    ;;
  *)
    echo "usage : tls-backup.sh save|restore" >&2; exit 2
    ;;
esac
