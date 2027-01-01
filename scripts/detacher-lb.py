#!/usr/bin/env python3
"""Détache de force les rattachements d'un Load Balancer DÉJÀ SUPPRIMÉ qui bloquent un sous-réseau.

Constaté deux soirs de suite : OVH supprime le Load Balancer, mais ses « members »
restent accrochés au sous-réseau pendant des heures, et Terraform ne peut pas le
détruire (409 ResourceInUse, « Retry with force=true to detach them »).

Garde-fous : on ne fait rien si
  - le sous-réseau n'appartient pas à NOTRE projet OVH ;
  - un Load Balancer existe encore dans la région : ses rattachements sont peut-être
    légitimes, et les détacher casserait un service en marche.

Usage : scripts/detacher-lb.py <fichier contenant l'erreur Terraform>
"""
import os
import re
import sys

REGION = os.environ.get("SENTINEL_REGION", "GRA11")
_CHEMIN = re.compile(r"/v2/publicCloud/project/([0-9a-f]+)/network/([0-9a-f-]+)/subnet/([0-9a-f-]+)")


def extraire_chemin(erreur: str, projet: str) -> str | None:
    """Le chemin API du sous-réseau bloqué, s'il appartient bien à notre projet."""
    m = _CHEMIN.search(erreur)
    if not m or m.group(1) != projet or "ResourceInUse" not in erreur:
        return None
    return m.group(0)


def main() -> int:
    import ovh  # importé ici : les tests de extraire_chemin n'en ont pas besoin

    projet = os.environ["OVH_CLOUD_PROJECT_SERVICE"]
    chemin = extraire_chemin(open(sys.argv[1]).read(), projet)
    if not chemin:
        print("ℹ️  Pas de sous-réseau de ce projet bloqué par un Load Balancer : rien à détacher.")
        return 1
    c = ovh.Client(endpoint=os.environ["OVH_ENDPOINT"], client_id=os.environ["OVH_CLIENT_ID"],
                   client_secret=os.environ["OVH_CLIENT_SECRET"])
    restants = c.get(f"/cloud/project/{projet}/region/{REGION}/loadbalancing/loadbalancer")
    if restants:
        print(f"❌ {len(restants)} Load Balancer(s) existe(nt) encore : on ne détache rien.")
        return 1
    print("🔧 Aucun Load Balancer n'existe plus : détachement forcé de ses rattachements orphelins")
    c.delete(chemin, force=True)  # supprime le sous-réseau en détachant les « members » orphelins
    print("✅ Sous-réseau supprimé")
    return 0


if __name__ == "__main__":
    sys.exit(main())
