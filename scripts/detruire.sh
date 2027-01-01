#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# terraform destroy, avec de nouveaux essais si OVH n'a pas fini son nettoyage.
#
# Chez OVH, la suppression d'un Load Balancer est asynchrone : il disparaît
# d'abord, ses rattachements aux nœuds (« load balancer members ») ensuite.
# Tant qu'ils existent, le sous-réseau refuse d'être supprimé (409 ResourceInUse).
# Constaté le 31/12/2026 : quelques minutes de décalage.
#
# On ne réessaie QUE sur cette erreur précise : un « no » à la question de
# Terraform ou toute autre erreur arrête tout, sans nouvel essai automatique.
# Les nouveaux essais sont sans question (-auto-approve) : la destruction a déjà
# été acceptée, et il ne reste qu'une partie du même plan.
#
# Si OVH n'a toujours pas fini après tous les essais, et qu'AUCUN Load Balancer
# n'existe plus, ses rattachements orphelins sont détachés de force
# (scripts/detacher-lb.py), puis on réessaie une dernière fois.
#
# Usage : scripts/detruire.sh <dossier terraform> [options de terraform destroy…]
# -----------------------------------------------------------------------------
set -euo pipefail

TF_DIR="${1:?usage: detruire.sh <dossier terraform> [options…]}"
shift
ESSAIS=${DETRUIRE_ESSAIS:-5}
PAUSE=${DETRUIRE_PAUSE:-60}

erreurs="$(mktemp)"
trap 'rm -f "$erreurs"' EXIT

# Seules les erreurs (stderr) sont copiées dans un fichier : la sortie normale
# reste un vrai terminal, pour que Terraform puisse poser sa question.
detruire() { terraform -chdir="$TF_DIR" destroy "$@" 2> >(tee "$erreurs" >&2); }

if detruire "$@"; then exit 0; fi

options=("$@")
[[ " $* " == *" -auto-approve "* ]] || options+=(-auto-approve)
for i in $(seq 1 "$ESSAIS"); do
  grep -q "ResourceInUse" "$erreurs" || exit 1
  echo "⏳ OVH termine de détacher un Load Balancer : nouvel essai dans ${PAUSE} s (${i}/${ESSAIS})"
  sleep "$PAUSE"
  if detruire "${options[@]}"; then exit 0; fi
done
grep -q "ResourceInUse" "$erreurs" || exit 1
echo "⏳ Toujours bloqué après ${ESSAIS} essais : détachement forcé des rattachements orphelins"
if ${DETACHER:-python3 "$(dirname "$0")/detacher-lb.py"} "$erreurs" && detruire "${options[@]}"; then exit 0; fi
echo "❌ Le réseau est toujours utilisé : vérifier avec 'make orphans'."
exit 1
