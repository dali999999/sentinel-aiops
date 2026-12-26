# ADR-0001 — Registre d'images : GHCR plutôt que le Managed Private Registry OVH

- **Statut :** accepté
- **Date :** 2026-12-26

## Contexte

Les nœuds du cluster MKS doivent télécharger les images de la boutique
(4 images d'environ 65 Mo par version) depuis un registre. Budget du projet :
environ 149 € de crédits OVH pour 3 à 4 mois. Le dépôt sera public (portfolio).

## Options étudiées

| Option | Coût | Analyse de vulnérabilités | Intégration CI |
|---|---|---|---|
| Managed Private Registry OVH, plan S | ≈ 0,027 $/h, ≈ 19,7 $/mois | Non (plans M et L uniquement) | Identifiants à créer et stocker |
| Managed Private Registry OVH, plan M | ≈ 0,061 $/h, ≈ 44,7 $/mois | Oui (Trivy) | Identifiants à créer et stocker |
| **GitHub Container Registry (GHCR)** | **Gratuit pour des images publiques** | Trivy dans la CI | Native (jeton GitHub Actions) |

Un registre stocke les images : contrairement au cluster, il ne peut pas être
détruit chaque soir sans perdre son contenu. Il faudrait donc le payer en continu.

## Décision

Utiliser **GHCR** pour toutes les images du projet. L'analyse de vulnérabilités
est faite par **Trivy dans la CI**, avant publication.

## Conséquences

- Aucun coût de registre : les crédits OVH restent pour le cluster et la Gateway.
- Les images sont publiques, visibles à côté du code.
- Les nœuds téléchargent les images depuis Internet, via la Gateway.
- Option pour la démonstration finale : créer un registre OVH pour une journée
  avec Terraform, y copier les images, montrer Harbor, puis le détruire.
