#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Nettoyage AVANT `terraform destroy`.
#
# Kubernetes crée lui-même des ressources OVH que Terraform ne connaît pas :
#   - un Load Balancer pour chaque Service de type LoadBalancer ;
#   - un volume Block Storage pour chaque PersistentVolumeClaim.
# Si on les laisse, elles bloquent la destruction du réseau ou restent
# orphelines... et facturées. Ce script les supprime proprement d'abord.
# -----------------------------------------------------------------------------
set -euo pipefail

TF_DIR="${1:?usage: pre-destroy.sh <dossier terraform>}"
KCFG="$(mktemp)"
trap 'rm -f "$KCFG"' EXIT

if ! terraform -chdir="$TF_DIR" output -raw kubeconfig >"$KCFG" 2>/dev/null || [ ! -s "$KCFG" ]; then
  echo "ℹ️  Aucun cluster dans le state : rien à nettoyer."
  exit 0
fi
export KUBECONFIG="$KCFG"

if ! kubectl version --request-timeout=10s >/dev/null 2>&1; then
  echo "⚠️  API Kubernetes injoignable : nettoyage impossible."
  echo "    Vérifiez ensuite le résultat de 'make orphans'."
  exit 0
fi

echo "== Pause d'Argo CD (sinon il recrée ce qu'on supprime)"
if kubectl get namespace argocd >/dev/null 2>&1; then
  kubectl -n argocd scale statefulset argocd-application-controller --replicas=0 || true
  kubectl -n argocd rollout status statefulset argocd-application-controller --timeout=120s || true
fi

echo "== Suppression des Services de type LoadBalancer"
kubectl get svc -A -o jsonpath='{range .items[?(@.spec.type=="LoadBalancer")]}{.metadata.namespace}{" "}{.metadata.name}{"\n"}{end}' |
  while read -r ns name; do
    [ -n "$ns" ] && kubectl delete svc -n "$ns" "$name" --wait=true --timeout=300s
  done

echo "== Arrêt des StatefulSets (sinon leurs disques restent protégés)"
kubectl delete statefulset -A --all --wait=true --timeout=300s || true

echo "== Suppression des PersistentVolumeClaims"
kubectl delete pvc -A --all --wait=true --timeout=300s || true

echo "== Attente de la libération des volumes"
for _ in $(seq 1 30); do
  [ "$(kubectl get pv --no-headers 2>/dev/null | wc -l)" -eq 0 ] && break
  sleep 10
done

left=$(kubectl get pv --no-headers 2>/dev/null | wc -l)
if [ "$left" -gt 0 ]; then
  echo "⚠️  $left volume(s) encore présent(s) : vérifiez avec 'make orphans' après la destruction."
fi
echo "✅ Nettoyage terminé"
