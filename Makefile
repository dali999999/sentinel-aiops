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

up: init ## Crée l'environnement complet (~15 min), puis écrit le kubeconfig
> @$(MY_IP_VAR); terraform -chdir=$(TF_DIR) apply -var="$$ipvar"
> @$(MAKE) --no-print-directory kubeconfig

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
> @./scripts/pre-destroy.sh $(TF_DIR)
> @$(MY_IP_VAR); terraform -chdir=$(TF_DIR) destroy -var="$$ipvar"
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

.PHONY: secrets seal seal-check deploy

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

deploy: ## Déploie la boutique sur OVH (nécessite le contrôleur Sealed Secrets, installé à la 4d)
> kubectl --kubeconfig $(KUBECFG) apply -k $(OVH_OVERLAY)
> @for r in statefulset/postgres deploy/catalog deploy/payment deploy/orders deploy/frontend; do \
>   kubectl --kubeconfig $(KUBECFG) -n shop rollout status $$r --timeout=600s || exit 1; \
> done
> @kubectl --kubeconfig $(KUBECFG) -n shop get pods -o wide
