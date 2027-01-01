"""Ligne de commande de Sentinel.

    python -m sentinel rejeu      [--mimir URL]   rejoue le détecteur sur les incidents mesurés
    python -m sentinel surveiller [--mimir URL]   surveillance en direct : incidents, cause, action

Depuis le PC, avec un port-forward vers Mimir :
    kubectl -n observability port-forward svc/mimir 8080:8080 &
    python -m sentinel rejeu --mimir http://localhost:8080/prometheus
"""
import argparse
import sys
from datetime import datetime

from . import config as configuration
from .changements import avant, collecter
from .correlateur import correler
from .github import GitHub
from .kube import Kube
from .logs import Loki, hors_periodes, indices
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
    if args.incident:
        args.logs = args.changements = True
    loki = Loki(args.loki or cfg.loki) if args.logs else None
    changements = (collecter(cfg, Kube.depuis(args.kube or cfg.kubernetes), GitHub(cfg.depot))
                   if args.changements else [])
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
        if args.incident:
            afficher_incident(cfg, r, indices_de_l_incident(cfg, loki, inc, journal), changements)
            continue
        for c in avant(changements, inc["t0"], cfg.changements_fenetre_s, apres_s=60):
            print(f"{'':<9}🔧 {_heure(c.t)} ({_duree(inc['t0'] - c.t)} avant) {c.resume}"
                  f" → concerne : {', '.join(c.services)}")
        if args.logs:
            for i in indices_de_l_incident(cfg, loki, inc, journal)[:3]:
                print(f"{'':<9}📄 {_heure(i.premier)} {i.resume}")
        for c in r.trace:
            score = f"score {c.score:5.1f}" if c.score is not None else ""
            print(f"{'':<9}{_heure(c.t)} {'🔴' if c.anormal else '·'} {score} {c.message}")
    print(f"\nFausses alarmes dans les 10 min précédant les pannes : {fausses}")


def afficher_incident(cfg, r, indices, changements) -> None:
    """Le rapport du corrélateur : les anomalies des 5 premières minutes, les logs, les changements."""
    if not r.premiere:
        print(f"{'':<9}(aucune anomalie : pas d'incident)")
        return
    fenetre = r.premiere.confirmee + 300
    anomalies = [a for a in r.anomalies if r.premiere.confirmee <= a.confirmee <= fenetre]
    inc = correler(cfg, anomalies, indices, changements)
    marge = " " * 9
    print(f"{marge}🧭 Cause la plus probable : {inc.cause.service} (confiance {inc.confiance})"
          + (f"  [contexte : {inc.contexte}]" if inc.contexte else ""))
    for raison in inc.cause.raisons:
        print(f"{marge}     {raison}")
    for autre in inc.autres[:2]:
        print(f"{marge}   ensuite : {autre.service} ({autre.score:+g})")
    print(f"{marge}🛠  Action suggérée : {inc.action}")


def indices_de_l_incident(cfg, loki, incident, journal=()):
    """Les messages d'erreur nouveaux ou en hausse dans les premières minutes de l'incident."""
    t0 = incident["t0"]
    fin_ref = t0 - cfg.exclusion_s
    autres = [(e["t0"], e.get("t3") or e["t0"] + 1800) for e in journal if e is not incident]
    reference = hors_periodes(loki.lignes(cfg.logs_requete, fin_ref - cfg.reference_s, fin_ref), autres)
    recentes = loki.lignes(cfg.logs_requete, t0, t0 + cfg.logs_fenetre_s)
    return indices(reference, recentes, cfg.reference_s, cfg.logs_fenetre_s, cfg.logs_ignorer,
                   cfg.logs_min_occurrences, cfg.logs_facteur)


def commande_surveiller(args, cfg) -> None:
    """Sentinel en direct : détection, incidents, corrélation ; /metrics et /health sur --port."""
    from .moteur import Moteur
    from .serveur import demarrer
    from .githubapp import GitHubApp
    app = GitHubApp.depuis_dossier(cfg.depot, cfg.remediation_github_app) if cfg.remediation_github_app else None
    moteur = Moteur(cfg, Mimir(args.mimir or cfg.mimir), Loki(args.loki or cfg.loki),
                    Kube.depuis(args.kube or cfg.kubernetes), GitHub(cfg.depot), github_app=app)
    demarrer(moteur, args.port)
    moteur.boucle()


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
    r.add_argument("--logs", action="store_true", help="afficher aussi les messages d'erreur nouveaux (Loki)")
    r.add_argument("--loki", help="URL de Loki (remplace celle du fichier)")
    r.add_argument("--changements", action="store_true",
                   help="afficher aussi les déploiements et redémarrages précédant la panne")
    r.add_argument("--kube", help="URL de l'API Kubernetes (ex. http://localhost:8001 avec kubectl proxy)")
    r.add_argument("--incident", action="store_true",
                   help="corréler anomalies, logs et changements en un incident, avec sa cause (implique --logs --changements)")
    r.add_argument("--trace", metavar="SIGNAL:SERVICE",
                   help="afficher chaque jugement d'un signal (ex. latence:orders), pour régler la sensibilité")
    r.set_defaults(fonction=commande_rejeu)
    v = sous.add_parser("surveiller", parents=[commun], help="surveillance en direct (le mode du pod)")
    v.add_argument("--loki", help="URL de Loki (remplace celle du fichier)")
    v.add_argument("--kube", help="URL de l'API Kubernetes (ex. http://localhost:8001 avec kubectl proxy)")
    v.add_argument("--port", type=int, default=8000, help="port de /metrics et /health")
    v.set_defaults(fonction=commande_surveiller)
    args = p.parse_args()
    args.fonction(args, configuration.charger(args.config))


if __name__ == "__main__":
    main()
