"""Ligne de commande de Sentinel.

    python -m sentinel rejeu      [--mimir URL]   rejoue le détecteur sur les incidents mesurés
    python -m sentinel surveiller [--mimir URL]   surveillance en direct (affiche les anomalies)

Depuis le PC, avec un port-forward vers Mimir :
    kubectl -n observability port-forward svc/mimir 8080:8080 &
    python -m sentinel rejeu --mimir http://localhost:8080/prometheus
"""
import argparse
import json
import sys
import time
from datetime import datetime

from . import config as configuration
from .detecteur import Detecteur, Donnees, recuperer_actuel, recuperer_reference
from .mimir import Mimir
from .rejeu import incidents_a_rejouer, lire_journal, rejouer_incident


def _duree(s: float | None) -> str:
    if s is None:
        return "non détecté"
    s = int(round(s))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def _heure(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%H:%M:%S")


def commande_rejeu(args, cfg) -> None:
    mimir = Mimir(args.mimir or cfg.mimir)
    journal = lire_journal(args.journal)
    incidents = incidents_a_rejouer(journal, args.mode)
    if args.scenario:
        incidents = [e for e in incidents if e["scenario"] == args.scenario]
    if not incidents:
        sys.exit(f"Aucun incident « {args.mode} » rétabli dans {args.journal}")
    print(f"{'Scénario':<9}{'MTTD alertes':<15}{'MTTD Sentinel':<15}Premier signal")
    fausses = 0
    for inc in incidents:
        r = rejouer_incident(cfg, mimir, inc, journal, args.trace)
        fausses += len(r.fausses_alarmes)
        print(f"{r.scenario:<9}{_duree(r.mttd_alertes):<15}{_duree(r.mttd_sentinel):<15}"
              f"{r.premiere.message if r.premiere else '—'}")
        for a in r.fausses_alarmes:
            print(f"{'':<9}⚠️  fausse alarme à {_heure(a.confirmee)} (avant la panne) : {a.message}")
        for a in r.incident_precedent:
            print(f"{'':<9}↩︎  {_heure(a.confirmee)}, fin de l'incident précédent : {a.message}")
        for c in r.trace:
            score = f"score {c.score:5.1f}" if c.score is not None else ""
            print(f"{'':<9}{_heure(c.t)} {'🔴' if c.anormal else '·'} {score} {c.message}")
    print(f"\nFausses alarmes dans les 10 min précédant les pannes : {fausses}")


def commande_surveiller(args, cfg) -> None:
    mimir, det = Mimir(args.mimir or cfg.mimir), Detecteur(cfg)
    print(f"👁  Surveillance de « {cfg.application} » : {len(cfg.services)} services, "
          f"{len(cfg.signaux)} signaux, une évaluation toutes les {cfg.pas_s:g} s", flush=True)
    donnees, reference_a = Donnees(), 0.0
    while True:
        t = time.time()
        try:
            if t - reference_a >= 300:  # l'habitude change lentement : relue toutes les 5 min
                donnees.reference, reference_a = recuperer_reference(cfg, mimir, t, t), t
            donnees.actuel = recuperer_actuel(cfg, mimir, t, t)
            for evenement, a in det.evaluer(donnees, t):
                print(json.dumps({"evenement": evenement, "heure": _heure(t), "signal": a.signal,
                                  "service": a.service, "message": a.message}, ensure_ascii=False), flush=True)
        except Exception as e:  # Mimir injoignable un instant : on réessaie au tour suivant
            print(json.dumps({"evenement": "erreur", "heure": _heure(t), "message": str(e)}), flush=True)
        time.sleep(max(0.0, cfg.pas_s - (time.time() - t)))


def main() -> None:
    commun = argparse.ArgumentParser(add_help=False)
    commun.add_argument("--config", default="sentinel/sentinel.yaml", help="fichier de configuration")
    commun.add_argument("--mimir", help="URL de l'API Prometheus de Mimir (remplace celle du fichier)")
    p = argparse.ArgumentParser(prog="sentinel", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sous = p.add_subparsers(dest="commande", required=True)
    r = sous.add_parser("rejeu", parents=[commun], help="rejoue le détecteur sur les incidents du journal")
    r.add_argument("--journal", default="mesures/incidents.jsonl")
    r.add_argument("--mode", default="sans-sentinel")
    r.add_argument("--scenario", help="rejouer un seul scénario (ex. S4)")
    r.add_argument("--trace", metavar="SIGNAL:SERVICE",
                   help="afficher chaque jugement d'un signal (ex. latence:orders), pour régler la sensibilité")
    r.set_defaults(fonction=commande_rejeu)
    sous.add_parser("surveiller", parents=[commun],
                    help="surveillance en direct").set_defaults(fonction=commande_surveiller)
    args = p.parse_args()
    args.fonction(args, configuration.charger(args.config))


if __name__ == "__main__":
    main()
