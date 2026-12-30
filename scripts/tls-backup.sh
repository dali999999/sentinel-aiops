#!/usr/bin/env bash
# Sauvegarde et restauration du certificat HTTPS de la boutique entre deux sessions.
# Let's Encrypt limite à 5 certificats par semaine pour un même nom : comme le cluster
# est recréé à chaque session, sans cette sauvegarde chaque `make up` en redemanderait un.
#   save    : appelé par `make down`, avant la destruction
#   restore : appelé par `make gitops`, AVANT qu'Argo CD ne crée la boutique
set -euo pipefail

ACTION=${1:?usage : tls-backup.sh save|restore}
NS=shop
NAME=shop-tls
FILE=${TLS_BACKUP_FILE:-$HOME/.config/sentinel/tls/$NAME.json}
KUBECTL=(kubectl --request-timeout=15s)

case "$ACTION" in
  save)
    if ! "${KUBECTL[@]}" -n "$NS" get secret "$NAME" >/dev/null 2>&1; then
      echo "ℹ️  Pas de certificat $NAME à sauvegarder"; exit 0
    fi
    issuer=$("${KUBECTL[@]}" -n "$NS" get secret "$NAME" -o jsonpath='{.metadata.annotations.cert-manager\.io/issuer-name}')
    if [ "$issuer" != "letsencrypt-prod" ]; then
      echo "ℹ️  Certificat émis par « $issuer » : pas de sauvegarde (seule la production a un quota serré)"; exit 0
    fi
    mkdir -p "$(dirname "$FILE")" && chmod 700 "$(dirname "$FILE")"
    umask 077
    # On retire ce qui est propre à ce cluster-ci (identifiants, versions...)
    "${KUBECTL[@]}" -n "$NS" get secret "$NAME" -o json | python3 -c '
import json, sys
s = json.load(sys.stdin)
for k in ("resourceVersion", "uid", "creationTimestamp", "managedFields", "ownerReferences", "selfLink"):
    s["metadata"].pop(k, None)
json.dump(s, sys.stdout)' > "$FILE.tmp" && mv "$FILE.tmp" "$FILE"
    echo "✅ Certificat sauvegardé (hors Git) : $FILE"
    ;;

  restore)
    if [ ! -f "$FILE" ]; then
      echo "ℹ️  Aucune sauvegarde : cert-manager demandera un nouveau certificat"; exit 0
    fi
    # Un certificat qui expire dans moins de 10 jours n'est pas restauré : cert-manager en redemandera un
    if ! python3 -c 'import json, base64, sys; sys.stdout.write(base64.b64decode(json.load(open(sys.argv[1]))["data"]["tls.crt"]).decode())' "$FILE" \
         | openssl x509 -noout -checkend 864000 >/dev/null; then
      echo "ℹ️  Certificat sauvegardé trop proche de son expiration : non restauré"; exit 0
    fi
    "${KUBECTL[@]}" create namespace "$NS" --dry-run=client -o yaml | "${KUBECTL[@]}" apply -f - >/dev/null
    "${KUBECTL[@]}" apply -f "$FILE" >/dev/null
    echo "✅ Certificat restauré : cert-manager le réutilisera au lieu d'en redemander un"
    ;;

  *)
    echo "usage : tls-backup.sh save|restore" >&2; exit 2
    ;;
esac
