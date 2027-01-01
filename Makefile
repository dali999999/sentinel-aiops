# =============================================================================
# Sentinel : commandes du quotidien.  Usage : make <cible>   (make help)
# Prérequis : avoir chargé l'environnement (source .env) dans le terminal.
# =============================================================================

# Les lignes de commande commencent par ">" au lieu d'une tabulation
# (évite les erreurs quand le fichier est copié-collé).
.RECIPEPREFIX = >
SHELL := /bin/bash
.DEFAULT_GOAL := help

ENV     ?= dev
TF_DIR  := infra/terraform/envs/$(ENV)
KUBECFG := $(HOME)/.kube/sentinel-$(ENV).yaml

# Détecte votre IP publique et prépare l'argument Terraform (échoue si vide)
MY_IP_VAR = ip=$$(curl -s --max-time 5 https://ifconfig.me); \
  [[ "$$ip" =~ ^[0-9]+(\.[0-9]+){3}$$ ]] || { echo "❌ IP publique non détectée"; exit 1; }; \
  echo ">> IP d'administration : $$ip"; \
  ipvar='admin_cidrs=["'"$$ip"'/32"]'

.PHONY: help check-env init plan up kubeconfig smoke down status orphans

help: ## Affiche cette aide
> @grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*## "}{printf "  \033[36m%-12s\033[0m %s\n",$$1,$$2}'

check-env:
> @for v in OVH_CLIENT_ID OVH_CLIENT_SECRET TF_VAR_service_name AWS_ACCESS_KEY_ID; do \
>   [ -n "$${!v}" ] || { echo "❌ $$v absent : lancez d'abord 'source .env'"; exit 1; }; \
> done

init: check-env
> @terraform -chdir=$(TF_DIR) init -input=false -backend-config=backend.hcl > /dev/null
> @echo "✅ Terraform initialisé ($(ENV))"

plan: init ## Affiche ce qui serait créé ou modifié
> @$(MY_IP_VAR); terraform -chdir=$(TF_DIR) plan -var="$$ipvar"

up: init ## Crée l'environnement complet (~20 min) : infrastructure, puis Argo CD qui déploie tout
> @$(MY_IP_VAR); terraform -chdir=$(TF_DIR) apply -var="$$ipvar"
> @$(MAKE) --no-print-directory kubeconfig
> @$(MAKE) --no-print-directory gitops
> @$(MAKE) --no-print-directory dns

kubeconfig: ## Écrit le kubeconfig du cluster dans ~/.kube
> @mkdir -p $(dir $(KUBECFG))
> @terraform -chdir=$(TF_DIR) output -raw kubeconfig > $(KUBECFG)
> @chmod 600 $(KUBECFG)
> @echo "✅ kubeconfig écrit. Pour l'utiliser :  export KUBECONFIG=$(KUBECFG)"

smoke: ## Vérifie le cluster : nœuds, téléchargement d'image, IP de sortie
> @export KUBECONFIG=$(KUBECFG); \
> echo "== Nœuds"; kubectl get nodes -o wide || exit 1; \
> echo "== IP de sortie vue depuis un pod"; \
> pod_ip=$$(kubectl run egress-test --rm -i --quiet --restart=Never --image=curlimages/curl -- -s --max-time 20 https://ifconfig.me); \
> gw_ip=$$(terraform -chdir=$(TF_DIR) output -raw egress_ip); \
> echo "   pod     : $$pod_ip"; echo "   gateway : $$gw_ip"; \
> [ "$$pod_ip" = "$$gw_ip" ] && echo "✅ La sortie passe par la Gateway" \
>   || { echo "❌ IP différentes"; exit 1; }

down: init ## Nettoie ce que Kubernetes a créé, détruit tout, vérifie les oublis
> @KUBECONFIG=$(KUBECFG) ./scripts/tls-backup.sh save || echo "⚠️  Certificat non sauvegardé : la prochaine session en redemandera un"
> @./scripts/pre-destroy.sh $(TF_DIR)
> @$(MY_IP_VAR); ./scripts/detruire.sh $(TF_DIR) -var="$$ipvar"
> @rm -f $(KUBECFG)
> @python3 scripts/check-orphans.py

status: init ## Liste les ressources gérées (doit être vide le soir)
> @terraform -chdir=$(TF_DIR) state list | grep . || echo "(aucune ressource)"

orphans: check-env ## Vérifie chez OVH qu'aucune ressource payante n'a été oubliée
> @python3 scripts/check-orphans.py

# --- Cluster Kubernetes local (kind) -------------------------------------------

KIND_CLUSTER := sentinel
# Version de la boutique : une seule source de vérité, le fichier apps/VERSION
SHOP_VERSION ?= $(shell cat apps/VERSION)
SHOP_IMAGES  := catalog orders payment frontend
REGISTRY     ?= ghcr.io/dali999999

.PHONY: local-up local-down images local-load local-deploy push

local-up: ## Crée le cluster kind local (gratuit, ~3-4 min)
> @if kind get clusters 2>/dev/null | grep -qx $(KIND_CLUSTER); then \
>   echo "ℹ️  Le cluster kind '$(KIND_CLUSTER)' existe déjà"; \
> else \
>   kind create cluster --config local/kind-config.yaml; \
> fi
> @kubectl config use-context kind-$(KIND_CLUSTER) >/dev/null
> @kubectl get nodes

local-down: ## Supprime le cluster kind local
> kind delete cluster --name $(KIND_CLUSTER)

images: ## Construit les images de la boutique (Docker Compose)
> SHOP_VERSION=$(SHOP_VERSION) docker compose -f apps/compose.yaml build

local-load: ## Charge les images de la boutique dans kind (PostgreSQL : téléchargé par le nœud)
> @for img in $(foreach s,$(SHOP_IMAGES),sentinel/$(s):$(SHOP_VERSION)); do \
>   echo ">> $$img"; \
>   kind load docker-image "$$img" --name $(KIND_CLUSTER) || exit 1; \
> done
> @echo "✅ Images chargées dans kind"

local-deploy: ## Déploie la boutique dans kind et attend qu'elle soit prête
> kubectl --context kind-$(KIND_CLUSTER) apply -k k8s/shop/overlays/kind
> @for r in statefulset/postgres deploy/catalog deploy/payment deploy/orders deploy/frontend; do \
>   kubectl --context kind-$(KIND_CLUSTER) -n shop rollout status $$r --timeout=300s || exit 1; \
> done
> @kubectl --context kind-$(KIND_CLUSTER) -n shop get pods

push: ## Publie les images de la boutique sur GHCR
> @for s in $(SHOP_IMAGES); do \
>   src=sentinel/$$s:$(SHOP_VERSION); dst=$(REGISTRY)/sentinel-$$s:$(SHOP_VERSION); \
>   echo ">> $$dst"; \
>   docker tag $$src $$dst || exit 1; \
>   for try in 1 2 3; do \
>     docker push --quiet $$dst && break; \
>     [ $$try -eq 3 ] && exit 1; \
>     echo "   refus passager de GHCR, nouvel essai dans 5 s ($$try/3)"; sleep 5; \
>   done; \
> done
> @echo "✅ Images publiées sur $(REGISTRY)"

# --- Boutique sur le cluster OVH ------------------------------------------------

OVH_OVERLAY := k8s/shop/overlays/ovh
SEALED      := $(OVH_OVERLAY)/shop-secrets.sealed.yaml
# Certificat PUBLIC (dans Git) et clé PRIVÉE (hors Git) de Sealed Secrets
SEAL_CERT   := k8s/sealed-secrets-cert.pem
SEAL_KEY    := $(HOME)/.config/sentinel/sealed-secrets/tls.key

.PHONY: secrets seal seal-check seal-obs seal-grafana grafana-password

secrets: ## Génère les mots de passe de la boutique (une seule fois, hors Git)
> @f=$(OVH_OVERLAY)/secrets.env; \
> if [ -f $$f ]; then echo "ℹ️  $$f existe déjà : conservé"; else \
>   umask 077; for k in POSTGRES_PASSWORD CATALOG_DB_PASSWORD ORDERS_DB_PASSWORD ADMIN_TOKEN; do \
>     echo "$$k=$$(openssl rand -hex 16)"; \
>   done > $$f; echo "✅ $$f généré (ignoré par Git)"; \
> fi

seal: secrets ## Chiffre les mots de passe pour Git (SealedSecret, lisible par le seul cluster)
> @kubectl create secret generic shop-secrets -n shop --from-env-file=$(OVH_OVERLAY)/secrets.env \
>   --dry-run=client -o yaml | kubeseal --cert $(SEAL_CERT) --format yaml > $(SEALED)
> @echo "✅ $(SEALED) écrit (chiffré : peut aller dans Git)"

seal-check: ## Vérifie, sans cluster, que la clé privée déchiffre bien le SealedSecret
> @kubeseal --recovery-unseal --recovery-private-key $(SEAL_KEY) < $(SEALED) \
>   | python3 -c "import sys,json; d=json.load(sys.stdin)['data']; print('✅ Déchiffrable. Clés :', ', '.join(sorted(d)))"

seal-obs: ## Chiffre les clés S3 de l'observabilité (sorties Terraform bootstrap) en SealedSecret
> @set -e; tmp=$$(mktemp); trap 'rm -f $$tmp' EXIT; \
> TF="terraform -chdir=infra/terraform/bootstrap output -raw"; \
> printf 'S3_ACCESS_KEY_ID=%s\nS3_SECRET_ACCESS_KEY=%s\n' "$$($$TF obs_s3_access_key_id)" "$$($$TF obs_s3_secret_access_key)" > $$tmp; \
> kubectl create secret generic obs-s3 -n observability --from-env-file=$$tmp --dry-run=client -o yaml \
>   | kubeseal --cert $(SEAL_CERT) --format yaml > k8s/observability/obs-s3.sealed.yaml; \
> echo "✅ k8s/observability/obs-s3.sealed.yaml écrit (chiffré : peut aller dans Git)"

GRAFANA_PWD := $(HOME)/.config/sentinel/grafana-admin-password

seal-grafana: ## Génère le mot de passe admin de Grafana (une seule fois, hors Git) et le chiffre
> @set -e; mkdir -p $(dir $(GRAFANA_PWD)); \
> if [ ! -f $(GRAFANA_PWD) ]; then (umask 077; openssl rand -base64 24 | tr -d '\n' > $(GRAFANA_PWD)); echo "✅ Mot de passe généré : $(GRAFANA_PWD)"; fi; \
> tmp=$$(mktemp); trap 'rm -f $$tmp' EXIT; \
> printf 'admin-user=admin\nadmin-password=%s\n' "$$(cat $(GRAFANA_PWD))" > $$tmp; \
> kubectl create secret generic grafana-admin -n observability --from-env-file=$$tmp --dry-run=client -o yaml \
>   | kubeseal --cert $(SEAL_CERT) --format yaml > k8s/observability/grafana-admin.sealed.yaml; \
> echo "✅ k8s/observability/grafana-admin.sealed.yaml écrit (chiffré : peut aller dans Git)"

GITHUB_APP_DIR := $(HOME)/.config/sentinel/github-app

seal-github-app: ## Chiffre l'identité de la GitHub App de Sentinel (app-id, private-key.pem, hors Git)
> @set -e; d=$(GITHUB_APP_DIR); \
> [ -s $$d/app-id ] && [ -s $$d/private-key.pem ] || { echo "❌ Placez app-id et private-key.pem dans $$d"; exit 1; }; \
> kubectl create secret generic sentinel-github -n sentinel --from-file=app-id=$$d/app-id \
>   --from-file=private-key.pem=$$d/private-key.pem --dry-run=client -o yaml \
>   | kubeseal --cert $(SEAL_CERT) --format yaml > sentinel/deploy/github.sealed.yaml; \
> echo "✅ sentinel/deploy/github.sealed.yaml écrit (chiffré : peut aller dans Git)"

grafana-password: ## Affiche le mot de passe admin de Grafana (utilisateur : admin)
> @cat $(GRAFANA_PWD); echo

# --- GitOps : Argo CD et Sealed Secrets -----------------------------------------

ARGOCD_VERSION := v3.6.7
# Manifeste officiel figé par l'empreinte du commit du tag (immuable) ET par son SHA-256
ARGOCD_COMMIT  := 803c55c4f03d8800ec228b9c24dd302c23df2ec1
ARGOCD_SHA256  := d66136c93d0bb5af563e5dc784dfdf1276e13a2e2dbcd559454c84ebebcfbb04
ARGOCD_URL     := https://raw.githubusercontent.com/argoproj/argo-cd/$(ARGOCD_COMMIT)/manifests/install.yaml

.PHONY: gitops argocd-ui dns

gitops: ## Injecte la clé Sealed Secrets, installe Argo CD, puis l'application racine
> @export KUBECONFIG=$(KUBECFG); set -e; \
> echo "== 0/4 Attente de l'API Kubernetes (un cluster tout neuf répond mal pendant 1 à 2 min)"; \
> ok=0; t0=$$(date +%s); \
> while [ $$ok -lt 3 ]; do \
>   if kubectl get --raw /readyz --request-timeout=10s >/dev/null 2>&1; then ok=$$((ok+1)); else ok=0; fi; \
>   [ $$(( $$(date +%s) - t0 )) -lt 300 ] || { echo "❌ API Kubernetes toujours indisponible après 5 min : relancer make gitops dns"; exit 1; }; \
>   if [ $$ok -lt 3 ]; then sleep 5; fi; \
> done; \
> echo "   API prête après $$(( $$(date +%s) - t0 )) s (3 réponses ok d'affilée)"; \
> echo "== 1/4 Clé Sealed Secrets (avant le contrôleur, qui la reprendra au démarrage)"; \
> kubectl -n kube-system create secret tls sealed-secrets-key --cert=$(SEAL_CERT) --key=$(SEAL_KEY) \
>   --dry-run=client -o yaml | kubectl apply -f - >/dev/null; \
> kubectl -n kube-system label secret sealed-secrets-key sealedsecrets.bitnami.com/sealed-secrets-key=active --overwrite >/dev/null; \
> ./scripts/tls-backup.sh restore; \
> echo "== 2/4 Argo CD $(ARGOCD_VERSION) (manifeste vérifié par SHA-256)"; \
> tmp=$$(mktemp); curl -sSfL $(ARGOCD_URL) -o $$tmp; \
> echo "$(ARGOCD_SHA256)  $$tmp" | sha256sum -c --quiet || { echo "❌ Manifeste Argo CD altéré"; rm -f $$tmp; exit 1; }; \
> kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f - >/dev/null; \
> kubectl -n argocd apply --server-side --force-conflicts -f $$tmp >/dev/null; rm -f $$tmp; \
> echo "== 3/4 Attente d'Argo CD"; \
> kubectl -n argocd rollout status deploy/argocd-repo-server --timeout=600s; \
> kubectl -n argocd rollout status deploy/argocd-server --timeout=600s; \
> kubectl -n argocd rollout status statefulset/argocd-application-controller --timeout=600s; \
> echo "== 4/4 Application racine : Argo CD déploie maintenant tout ce qui est dans gitops/apps/"; \
> kubectl apply -f gitops/root.yaml; \
> echo "✅ GitOps en place. Suivi : make argocd-ui"

argocd-ui: ## Ouvre l'interface Argo CD sur https://localhost:8443 (Ctrl+C pour fermer)
> @export KUBECONFIG=$(KUBECFG); \
> echo "Utilisateur : admin"; \
> echo "Mot de passe : $$(kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d)"; \
> echo "Adresse : https://localhost:8443  (certificat auto-signé : accepter l'avertissement)"; \
> kubectl -n argocd port-forward svc/argocd-server 8443:443

dns: ## Fait pointer <domaine>.duckdns.org vers l'IP publique du Load Balancer de Traefik
> @[ -n "$$DUCKDNS_DOMAIN" ] && [ -n "$$DUCKDNS_TOKEN" ] || { echo "❌ DUCKDNS_DOMAIN/DUCKDNS_TOKEN absents : source .env"; exit 1; }; \
> export KUBECONFIG=$(KUBECFG); \
> echo "== Attente de l'IP publique du Load Balancer (création chez OVH : 2 à 5 min)"; \
> for i in $$(seq 1 60); do \
>   ip=$$(kubectl -n traefik get svc traefik -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null); \
>   [ -n "$$ip" ] && break; sleep 10; \
> done; \
> [ -n "$$ip" ] || { echo "❌ Pas d'IP publique après 10 min"; exit 1; }; \
> r=$$(curl -sS "https://www.duckdns.org/update?domains=$$DUCKDNS_DOMAIN&token=$$DUCKDNS_TOKEN&ip=$$ip"); \
> [ "$$r" = "OK" ] || { echo "❌ DuckDNS a répondu : $$r"; exit 1; }; \
> echo "✅ $$DUCKDNS_DOMAIN.duckdns.org → $$ip"; \
> echo "   Boutique : https://shop.$$DUCKDNS_DOMAIN.duckdns.org (certificat : 1 à 3 min)"
