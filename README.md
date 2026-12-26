# Sentinel — plateforme AIOps pour Kubernetes sur OVHcloud

Sentinel détecte, explique et corrige les incidents d'applications Kubernetes :
détection d'anomalies, corrélation des alertes, diagnostic par LLM et
remédiation automatique avec garde-fous. Elle est générique et démontrée sur
une boutique en microservices, conçue pour tomber en panne à la demande.

> 🚧 Projet en cours de construction (portfolio d'ingénieur Cloud / CloudOps).

## Avancement

| Étape | Contenu | État |
|---|---|---|
| 1 | Poste de travail, accès OVH (compte de service + IAM) | ✅ |
| 2 | Infrastructure OVH en Terraform : réseau privé, Gateway, MKS, state distant | ✅ |
| 3 | Application de référence : 4 microservices instrumentés, Kubernetes | 🟡 |
| 4 | CI/CD et GitOps : GitHub Actions, GHCR, Argo CD | ⏳ |
| 5 | Observabilité : Prometheus, Loki, Tempo, Grafana | ⏳ |
| 6 | Chaos engineering et mesures de référence (MTTD, MTTR) | ⏳ |
| 7 | Sentinel : détection, corrélation, diagnostic LLM, remédiation | ⏳ |
| 8 | Infrastructure avancée : cluster k3s, reprise après sinistre | ⏳ |

## Architecture (socle actuel)

~~~
 OVHcloud (GRA11)                                    Object Storage (state Terraform)
 ┌──────────────────────────────────────────────┐
 │ Réseau privé vRack 10.10.0.0/24               │
 │   Cluster MKS (plan Free) : 2 nœuds b3-8      │
 │   └─ namespace shop : frontend, catalog,      │
 │      orders, payment, PostgreSQL              │
 │   Gateway ──► Internet (IP de sortie unique)  │
 └──────────────────────────────────────────────┘
 Environnement éphémère : créé (make up) et détruit (make down) à chaque session.
~~~

## Points techniques

- **Infrastructure as Code** : Terraform modulaire, state chiffré et versionné dans Object Storage.
- **FinOps** : environnement éphémère, nettoyage avant destruction, détection des ressources oubliées.
- **Sécurité** : compte de service à privilèges minimaux, API Kubernetes filtrée par IP,
  conteneurs non-root, profil Pod Security `restricted`.
- **Observabilité native** : logs JSON corrélés aux traces (`trace_id`), métriques RED,
  traces OpenTelemetry.
- **Pannes reproductibles** : erreurs, latence, fuite mémoire, base lente, activables à chaud.

## Démarrage rapide (local, gratuit)

~~~bash
# Boutique avec Docker Compose -> http://localhost:8080
docker compose -f apps/compose.yaml up -d --build

# Ou sur un cluster Kubernetes local (kind)
make local-up && make images && make local-load && make local-deploy
~~~

## Structure

~~~
apps/            microservices + bibliothèque commune (Python, FastAPI)
k8s/shop/        manifests Kubernetes (Kustomize : base + overlays)
infra/terraform/ infrastructure OVH (bootstrap, modules, environnements)
scripts/         nettoyage avant destruction, détection des ressources oubliées
docs/adr/        décisions d'architecture
~~~

## Décisions d'architecture

- [ADR-0001 — Registre d'images : GHCR](docs/adr/0001-registre-images-ghcr.md)
