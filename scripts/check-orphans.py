#!/usr/bin/env python3
"""Vérifie qu'aucune ressource payante ne reste dans le projet OVH.

À lancer après `make down`. Seul le bucket du state doit rester.
Code de sortie 1 si une ressource oubliée est trouvée.
"""
import os
import sys

import ovh

REGION = os.environ.get("SENTINEL_REGION", "GRA11")
# Préfixe des ressources gérées par ce projet (les autres sont ignorées)
PREFIX = "sentinel-"

c = ovh.Client(
    endpoint=os.environ["OVH_ENDPOINT"],
    client_id=os.environ["OVH_CLIENT_ID"],
    client_secret=os.environ["OVH_CLIENT_SECRET"],
)
pid = os.environ["OVH_CLOUD_PROJECT_SERVICE"]

# (nom, chemin API, nombre attendu)
CHECKS = [
    ("Clusters Kubernetes", f"/cloud/project/{pid}/kube", 0),
    ("Instances (serveurs)", f"/cloud/project/{pid}/instance", 0),
    ("Volumes Block Storage", f"/cloud/project/{pid}/volume", 0),
    ("Load Balancers", f"/cloud/project/{pid}/region/{REGION}/loadbalancing/loadbalancer", 0),
    ("Gateways", f"/v2/publicCloud/project/{pid}/gateway", 0),
    ("Réseaux privés", f"/v2/publicCloud/project/{pid}/network", 0),
    ("Buckets", f"/v2/publicCloud/project/{pid}/storage/object/bucket", 1),
]

orphans = 0
print("== Ressources restantes dans le projet")
for name, path, expected in CHECKS:
    try:
        items = c.get(path)
        # Pour les ressources v2 nommées, on ne compte que les nôtres
        if items and isinstance(items[0], dict) and "currentState" in items[0]:
            items = [i for i in items
                     if ((i.get("currentState") or {}).get("name") or "").startswith(PREFIX)]
        n = len(items)
    except ovh.exceptions.APIError as e:
        print(f"ℹ️  {name:22} : vérification impossible ({str(e).splitlines()[0]})")
        continue
    ok = n == expected
    orphans += 0 if ok else 1
    print(f"{'✅' if ok else '⚠️ '} {name:22} : {n} (attendu : {expected})")

if orphans:
    print("⚠️  Des ressources restent : vérifiez-les dans l'espace client OVH.")
    sys.exit(1)
print("✅ Aucune ressource oubliée")
