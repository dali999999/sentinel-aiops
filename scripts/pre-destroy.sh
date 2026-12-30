#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Nettoyage AVANT `terraform destroy`.
#
# Kubernetes crée lui-même des ressources OVH que Terraform ne connaît pas :
#   - un Load Balancer pour chaque Service de type LoadBalancer ;
#   - un volume Block Storage pour chaque PersistentVolumeClaim.
# Si on les laisse, elles bloquent la destruction du réseau ou restent
# orphelines... et facturées. Ce script les supprime proprement d'abord.
#
# Il arrête aussi l'observabilité DANS LE BON ORDRE, pour que les dernières
# données de la session atteignent les buckets avant la destruction :
#   1. plus de collecte (Alloy) ;
#   2. Tempo a ~30 s pour écrire ses traces récentes dans son bucket ;
#   3. Mimir et Loki vident leur mémoire dans leurs buckets en s'arrêtant.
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

OBS_NS=observability
OBS_FLUSH_WAIT=${OBS_FLUSH_WAIT:-90} # secondes laissées à Tempo (mesuré : ~30 s par bloc)
alloy_stopped_at=""
if kubectl get namespace "$OBS_NS" >/dev/null 2>&1; then
  echo "== Observabilité 1/3 : arrêt de la collecte (Alloy)"
  kubectl -n "$OBS_NS" delete daemonset alloy --ignore-not-found --wait=true --timeout=120s || true
  alloy_stopped_at=$(date +%s)
fi

# Pendant que Tempo termine ses blocs, on supprime déjà les Load Balancers (1 à 2 min chez OVH)
echo "== Suppression des Services de type LoadBalancer"
kubectl get svc -A -o jsonpath='{range .items[?(@.spec.type=="LoadBalancer")]}{.metadata.namespace}{" "}{.metadata.name}{"\n"}{end}' |
  while read -r ns name; do
    [ -n "$ns" ] && kubectl delete svc -n "$ns" "$name" --wait=true --timeout=300s
  done

if [ -n "$alloy_stopped_at" ]; then
  restant=$(( OBS_FLUSH_WAIT - ($(date +%s) - alloy_stopped_at) ))
  if [ "$restant" -gt 0 ]; then
    echo "== Observabilité 2/3 : Tempo écrit ses dernières traces dans son bucket (${restant} s)"
    sleep "$restant"
  fi
  echo "== Observabilité 3/3 : arrêt propre de Mimir, Loki et Tempo (vidage de la mémoire dans les buckets)"
  kubectl -n "$OBS_NS" scale statefulset mimir loki tempo --replicas=0 || true
  # Leur délai de grâce est de 180 s : on attend un peu plus, puis on continue quoi qu'il arrive
  kubectl -n "$OBS_NS" wait --for=delete pod -l app.kubernetes.io/part-of=sentinel-observability --timeout=240s ||
    echo "⚠️  Arrêt de l'observabilité incomplet : les toutes dernières données peuvent manquer."
fi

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
