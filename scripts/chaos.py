#!/usr/bin/env python3
"""Chaos de la boutique : provoque une panne, puis mesure MTTD et MTTR.

    python3 scripts/chaos.py incident               panne tirée au hasard, scénario caché
    python3 scripts/chaos.py incident --scenario S2 panne choisie (pour tester)
    python3 scripts/chaos.py incident --auto        personne ne tape « réparé » : mesure avec Sentinel
    python3 scripts/chaos.py etat                   interrupteurs de panne et alertes en cours
    python3 scripts/chaos.py annuler                remet tous les interrupteurs à zéro

Un incident enregistre 4 instants dans mesures/incidents.jsonl :
    t0  la panne touche les clients       t2  vous tapez « réparé »
    t1  la première alerte se déclenche   t3  la boutique est de nouveau saine
    MTTD = t1 - t0        MTTR = t3 - t0

« Saine » : moins de 1 % d'erreurs 5xx, 95 % des requêtes en moins de 1 s, aucun
interrupteur de panne actif, et tout cela pendant 60 s d'affilée après « réparé ».
Les instants sont ceux de l'horloge du cluster (en-tête Date de Mimir), pas du PC.
Aucune dépendance : uniquement la bibliothèque standard de Python.
"""
import argparse
import base64
import json
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
JOURNAL = RACINE / "mesures" / "incidents.jsonl"
SERVICES = {"frontend": 18101, "catalog": 18102, "orders": 18103, "payment": 18104}
PORT_MIMIR = 18080
SAIN_DUREE_S = 60
ATTENTE_CALME_S = 600

SCENARIOS = {
    "S1": {"titre": "30 % d'erreurs sur payment", "service": "payment", "pannes": {"error_rate": 0.3}},
    "S2": {"titre": "1,5 s de latence sur catalog", "service": "catalog", "pannes": {"latency_ms": 1500}},
    # Fuite lente (1 Mo/s) : OOMKilled en 3 min environ. Le « bug » revient après chaque
    # redémarrage du conteneur ; seul un nouveau pod (rollout restart, suppression) le fait disparaître.
    "S3": {"titre": "fuite mémoire sur orders", "service": "orders",
           "pannes": {"memory_leak": True, "memory_leak_mb_per_s": 1}},
    "S4": {"titre": "base de données lente pour orders", "service": "orders", "pannes": {"db_slow_ms": 800}},
    # Mauvais déploiement : une PR de configuration, en apparence anodine, fusionnée dans main
    "S5": {"titre": "mauvaise configuration déployée par GitOps (orders → payment)", "service": "orders",
           "gitops": True},
}
ZERO = {"error_rate": 0.0, "latency_ms": 0, "memory_leak": False, "db_slow_ms": 0}

S5_FICHIER = "k8s/shop/base/orders.yaml"
S5_LIGNES = ["            - name: PAYMENT_URL           # nouveau port du service de paiement\n",
             "              value: http://payment:8080\n"]

Q_ERREURS = ('(sum(rate(http_requests_total{namespace="shop", status=~"5.."}[30s])) or vector(0))'
             ' / sum(rate(http_requests_total{namespace="shop"}[30s]))')
Q_P95 = ('histogram_quantile(0.95, sum by (le) '
         '(rate(http_request_duration_seconds_bucket{namespace="shop"}[30s])))')
Q_TRAFIC = 'sum(rate(http_requests_total{namespace="shop", service="frontend"}[1m]))'


# ------------------------------------------------------------------ fonctions pures (testées)
def choisir_scenario(journal: list[dict], rng: random.Random, mode: str) -> str:
    """Au hasard parmi les scénarios les moins joués : 5 incidents couvrent les 5 scénarios."""
    joues = {s: 0 for s in SCENARIOS}
    for e in journal:
        if e.get("mode") == mode and e.get("scenario") in joues and e.get("issue") == "retabli":
            joues[e["scenario"]] += 1
    minimum = min(joues.values())
    return rng.choice(sorted(s for s, n in joues.items() if n == minimum))


def debut_retablissement(points: list[tuple[float, bool]], apres: float, duree: float) -> float | None:
    """Début de la première période saine d'au moins `duree` secondes, à partir de `apres`."""
    debut = None
    for t, sain in sorted(points):
        if t < apres:
            continue
        if not sain:
            debut = None
        elif debut is None:
            debut = t
        if debut is not None and t - debut >= duree:
            return debut
    return None


def retablissement_auto(points: list[tuple[float, bool]], duree: float) -> float | None:
    """Mode automatique : le retour à la normale ne compte qu'APRÈS une première mesure malade
    (juste après l'injection, les moyennes sur 30 s n'ont pas encore vu la panne)."""
    malade = next((t for t, sain_ in sorted(points) if not sain_), None)
    return None if malade is None else debut_retablissement(points, malade, duree)


def inserer_s5(texte: str) -> str:
    """Ajoute la mauvaise adresse de paiement juste après HTTP_CLIENT_TIMEOUT_S."""
    lignes = texte.splitlines(keepends=True)
    for i, ligne in enumerate(lignes):
        if "name: HTTP_CLIENT_TIMEOUT_S" in ligne and lignes[i + 1].lstrip().startswith("value:"):
            return "".join(lignes[: i + 2] + S5_LIGNES + lignes[i + 2:])
    raise ValueError(f"HTTP_CLIENT_TIMEOUT_S introuvable dans {S5_FICHIER}")


def pannes_actives(etat: dict) -> dict:
    """Les interrupteurs qui ne sont pas à zéro."""
    return {k: v for k, v in etat.items() if k in ZERO and v != ZERO[k]}


def date_iso(texte: str) -> float:
    """« 2026-12-31T10:00:00.123456789Z » -> secondes (Alertmanager écrit des nanosecondes)."""
    texte = texte.replace("Z", "+00:00")
    if "." in texte:
        avant, apres = texte.split(".", 1)
        fraction, fuseau = apres[: apres.index("+")], apres[apres.index("+"):]
        texte = f"{avant}.{fraction[:6]}{fuseau}"
    return datetime.fromisoformat(texte).timestamp()


def duree(s: float | None) -> str:
    if s is None:
        return "—"
    s = int(round(s))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


# ------------------------------------------------------------------ accès au cluster
def kubectl(*args: str) -> str:
    return subprocess.run(["kubectl", *args], check=True, capture_output=True, text=True).stdout


class PortForward:
    """kubectl port-forward relancé automatiquement : il meurt quand le pod visé redémarre."""

    def __init__(self, namespace: str, service: str, local: int, distant: int):
        self.args = ["kubectl", "-n", namespace, "port-forward", f"svc/{service}", f"{local}:{distant}"]
        self.local, self.proc = local, None

    def ouvrir(self) -> None:
        if self.proc and self.proc.poll() is None and self._ouvert():
            return
        self.fermer()
        self.proc = subprocess.Popen(self.args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            if self._ouvert():
                return
            time.sleep(0.5)
        raise RuntimeError(f"port-forward impossible : {' '.join(self.args[1:])}")

    def _ouvert(self) -> bool:
        with socket.socket() as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", self.local)) == 0

    def fermer(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        self.proc = None


class Cluster:
    def __init__(self):
        self.verrou = threading.Lock()
        self.pf = {s: PortForward("shop", s, p, 8000) for s, p in SERVICES.items()}
        self.pf["mimir"] = PortForward("observability", "mimir", PORT_MIMIR, 8080)
        self.decalage = 0.0  # horloge du cluster - horloge du PC
        self._jeton = None

    def fermer(self) -> None:
        for pf in self.pf.values():
            pf.fermer()

    def maintenant(self) -> float:
        return time.time() + self.decalage

    def http(self, cible: str, methode: str, chemin: str, corps=None, entetes=None):
        """Requête vers un service ou Mimir ; relance le port-forward en cas d'échec."""
        for essai in (1, 2):
            with self.verrou:
                self.pf[cible].ouvrir()
            port = self.pf[cible].local
            data = json.dumps(corps).encode() if corps is not None else None
            req = urllib.request.Request(f"http://127.0.0.1:{port}{chemin}", data=data, method=methode,
                                         headers={"Content-Type": "application/json", **(entetes or {})})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    brut = r.read()
                    try:
                        donnees = json.loads(brut or b"null")
                    except ValueError:  # réponse en texte simple (ex. /ready de Mimir : « ready »)
                        donnees = brut.decode(errors="replace")
                    return donnees, r.headers.get("Date")
            except urllib.error.HTTPError:
                raise  # le service a répondu (401, 422, 503…) : relancer le port-forward n'y changerait rien
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                if essai == 2:
                    raise
                with self.verrou:
                    self.pf[cible].fermer()
        return None, None

    def synchroniser_horloge(self) -> None:
        _, date = self.http("mimir", "GET", "/prometheus/api/v1/status/buildinfo")
        if date:
            self.decalage = parsedate_to_datetime(date).timestamp() - time.time()
        if abs(self.decalage) > 5:
            print(f"⚠️  L'horloge du PC est décalée de {self.decalage:+.0f} s : on utilise celle du cluster.")

    def jeton(self) -> str:
        if not self._jeton:
            b64 = kubectl("-n", "shop", "get", "secret", "shop-secrets", "-o", "jsonpath={.data.ADMIN_TOKEN}")
            self._jeton = base64.b64decode(b64).decode()
        return self._jeton

    def pannes(self, service: str) -> dict:
        return self.http(service, "GET", "/admin/faults", entetes={"X-Admin-Token": self.jeton()})[0]

    def regler(self, service: str, changements: dict) -> dict:
        return self.http(service, "PUT", "/admin/faults", changements, {"X-Admin-Token": self.jeton()})[0]

    def requete(self, promql: str) -> float | None:
        chemin = "/prometheus/api/v1/query?" + urllib.parse.urlencode({"query": promql})
        r = self.http("mimir", "GET", chemin)[0]["data"]["result"]
        return float(r[0]["value"][1]) if r else None

    def alertes(self) -> list[dict]:
        chemin = "/alertmanager/api/v2/alerts?active=true&silenced=false&inhibited=false"
        return self.http("mimir", "GET", chemin)[0] or []

    def pods(self, service: str) -> dict[str, int]:
        """Nom de chaque pod du service -> nombre de redémarrages de son conteneur."""
        d = json.loads(kubectl("-n", "shop", "get", "pods", "-l", f"app.kubernetes.io/name={service}",
                               "-o", "json"))
        return {p["metadata"]["name"]: sum(c.get("restartCount", 0)
                                           for c in p.get("status", {}).get("containerStatuses", []))
                for p in d["items"] if not p["metadata"].get("deletionTimestamp")}

    def s5_en_place(self) -> bool | None:
        """True : la mauvaise config tourne seule ; False : absente partout ; None : en transition."""
        d = json.loads(kubectl("-n", "shop", "get", "deployment", "orders", "-o", "json"))
        env = d["spec"]["template"]["spec"]["containers"][0].get("env", [])
        mauvaise = any(e.get("name") == "PAYMENT_URL" and ":8080" in e.get("value", "") for e in env)
        st, voulu = d.get("status", {}), d["spec"].get("replicas", 1)
        stable = (st.get("observedGeneration", 0) >= d["metadata"]["generation"]
                  and st.get("updatedReplicas", 0) == voulu == st.get("availableReplicas", 0)
                  and st.get("replicas", 0) == voulu)
        return mauvaise if stable else None


# ------------------------------------------------------------------ le scénario S5 (GitOps)
def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], cwd=RACINE, check=True, capture_output=True, text=True).stdout


def git(*args: str, cwd: Path = RACINE) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def s5_fusionner_mauvaise_config() -> str:
    """PR qui modifie l'adresse du paiement, fusionnée dans main : Argo CD la déploiera."""
    branche = f"chaos/s5-{int(time.time())}"
    git("fetch", "-q", "origin", "main")
    with tempfile.TemporaryDirectory() as tmp:
        copie = Path(tmp) / "copie"
        git("worktree", "add", "-q", "-b", branche, str(copie), "origin/main")
        try:
            f = copie / S5_FICHIER
            f.write_text(inserer_s5(f.read_text()))
            git("commit", "-qam", "config(orders): nouvelle adresse du service de paiement", cwd=copie)
            git("push", "-q", "-u", "origin", branche, cwd=copie)
        finally:
            git("worktree", "remove", "--force", str(copie))
    try:
        gh("pr", "create", "--base", "main", "--head", branche,
           "--title", "config(orders): nouvelle adresse du service de paiement",
           "--body", "Exercice de chaos (scénario S5, scripts/chaos.py) : mauvaise configuration volontaire.")
        # GitHub met quelques secondes à enregistrer les vérifications. Tant qu'il n'y en a
        # aucune, « gh pr checks » répond par une erreur (« no checks reported ») : on patiente.
        for _ in range(36):
            r = subprocess.run(["gh", "pr", "checks", branche, "--json", "name"], cwd=RACINE,
                               capture_output=True, text=True)
            if r.returncode == 0 and json.loads(r.stdout or "[]"):
                break
            time.sleep(5)
        subprocess.run(["gh", "pr", "checks", branche, "--watch"], cwd=RACINE, check=True,
                       capture_output=True, text=True)
        gh("pr", "merge", branche, "--squash", "--delete-branch")
    except subprocess.CalledProcessError as e:
        # Rien n'a été fusionné : on ne laisse ni PR ouverte ni branche derrière soi
        subprocess.run(["gh", "pr", "close", branche, "--delete-branch"], cwd=RACINE, capture_output=True)
        subprocess.run(["git", "branch", "-D", branche], cwd=RACINE, capture_output=True)
        detail = (e.stderr or e.stdout or "").strip().splitlines()[-3:]
        sys.exit(f"❌ Scénario S5 impossible : « {' '.join(e.cmd[:3])} » a échoué. PR fermée, main intact.\n   "
                 + "\n   ".join(detail))
    return branche


# ------------------------------------------------------------------ incident
def lire_journal() -> list[dict]:
    if not JOURNAL.exists():
        return []
    return [json.loads(l) for l in JOURNAL.read_text().splitlines() if l.strip()]


def ecrire_journal(entree: dict) -> None:
    JOURNAL.parent.mkdir(exist_ok=True)
    with JOURNAL.open("a") as f:
        f.write(json.dumps(entree, ensure_ascii=False) + "\n")


def heure(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%H:%M:%S")


def sain(c: Cluster, scenario: str) -> bool:
    erreurs, p95 = c.requete(Q_ERREURS), c.requete(Q_P95)
    if erreurs is None or erreurs >= 0.01 or (p95 is not None and p95 >= 1.0):
        return False
    if any(pannes_actives(c.pannes(s)) for s in SERVICES):
        return False
    return not (SCENARIOS[scenario].get("gitops") and c.s5_en_place() is not False)


def attendre_calme(c: Cluster) -> None:
    trafic = c.requete(Q_TRAFIC) or 0
    if trafic < 1:
        sys.exit(f"❌ Trop peu de trafic ({trafic:.1f} requête/s) : le générateur k6 tourne-t-il ?")
    fin = time.time() + ATTENTE_CALME_S
    while alertes := c.alertes():
        if time.time() > fin:
            sys.exit("❌ Des alertes sont toujours actives après 10 min : la boutique n'est pas au calme.")
        noms = ", ".join(sorted({a["labels"]["alertname"] for a in alertes}))
        print(f"⏳ Attente du calme (alertes encore actives : {noms})…", flush=True)
        time.sleep(30)


def incident(args) -> None:
    journal = lire_journal()
    scenario = args.scenario or choisir_scenario(journal, random.Random(), args.mode)
    sc, cache = SCENARIOS[scenario], not args.scenario and not args.revele
    c = Cluster()
    etat = {"t1": None, "vues": set(), "alertes": [], "fini": threading.Event()}
    try:
        c.synchroniser_horloge()
        attendre_calme(c)
        print("🎲 Panne tirée au hasard, scénario caché. Vous êtes d'astreinte." if cache
              else f"🎯 Scénario {scenario} : {sc['titre']}")

        if sc.get("gitops"):
            print("⏳ Préparation de la panne (3 à 6 min)…" if cache
                  else "⏳ PR, CI, fusion, puis déploiement par Argo CD (3 à 6 min)…", flush=True)
            s5_fusionner_mauvaise_config()
            while c.s5_en_place() is not True:
                time.sleep(5)
        else:
            c.regler(sc["service"], sc["pannes"])
        t0 = c.maintenant()
        print(f"⏱  t0 = {heure(t0)} : la panne touche les clients. Surveillez vos alertes…\n", flush=True)

        def surveiller_alertes():
            while not etat["fini"].wait(5):
                try:
                    for a in c.alertes():
                        if a["fingerprint"] in etat["vues"]:
                            continue
                        etat["vues"].add(a["fingerprint"])
                        debut = date_iso(a["startsAt"])
                        etat["t1"] = debut if etat["t1"] is None else min(etat["t1"], debut)
                        nom = a["labels"]["alertname"]
                        etat["alertes"].append({"alerte": nom, "debut": debut})
                        print(f"\n🔔 {heure(debut)} {nom} : {a['annotations'].get('summary', '')}\n> ",
                              end="", flush=True)
                except Exception:  # un port-forward qui redémarre : on réessaie au tour suivant
                    pass

        def reinjecter_fuite():
            """S3 : le bug revient après chaque crash du conteneur, pas dans un nouveau pod."""
            pods = c.pods(sc["service"])
            while not etat["fini"].wait(5):
                try:
                    maintenant = c.pods(sc["service"])
                    if not set(pods) & set(maintenant):
                        return  # pod remplacé : la fuite ne revient plus
                    pods = {n: pods[n] for n in set(pods) & set(maintenant)}
                    for nom in pods:
                        if maintenant[nom] > pods[nom]:
                            time.sleep(10)  # le temps que le conteneur redémarre
                            c.regler(sc["service"], sc["pannes"])
                            pods[nom] = maintenant[nom]  # seulement si la réinjection a réussi
                except Exception:
                    pass

        threading.Thread(target=surveiller_alertes, daemon=True).start()
        if scenario == "S3":
            threading.Thread(target=reinjecter_fuite, daemon=True).start()

        t2 = t3 = None
        if args.auto:
            print(f"🤖 Mode automatique : personne ne répare à la main (limite : {args.limite} min).", flush=True)
            points, limite = [], time.time() + args.limite * 60
            while t3 is None and time.time() < limite:
                try:
                    points.append((c.maintenant(), sain(c, scenario)))
                except Exception:
                    points.append((c.maintenant(), False))
                t3 = retablissement_auto(points, SAIN_DUREE_S)
                time.sleep(10)
        else:
            print("Enquêtez dans Grafana, réparez, puis tapez « réparé » (ou « abandon »).")
        while t3 is None and not args.auto:
            reponse = input("> ").strip().lower()
            if reponse == "abandon":
                break
            if reponse not in ("réparé", "repare", "reparé", "réparer"):
                continue
            t2, points = c.maintenant(), []
            print("⏳ Vérification du retour à la normale (60 s saines d'affilée)…", flush=True)
            limite = time.time() + 300
            while time.time() < limite and t3 is None:
                try:
                    points.append((c.maintenant(), sain(c, scenario)))
                except Exception:
                    points.append((c.maintenant(), False))
                t3 = debut_retablissement(points, t2, SAIN_DUREE_S)
                time.sleep(10)
            if t3 is None:
                print("❌ Toujours pas rétabli après 5 min. Continuez l'enquête, puis retapez « réparé ».")

        etat["fini"].set()
        t1 = max(etat["t1"], t0) if etat["t1"] else None
        entree = {"mode": args.mode, "scenario": scenario, "titre": sc["titre"],
                  "issue": "retabli" if t3 else "abandonne",
                  "t0": t0, "t1": t1, "t2": t2, "t3": t3,
                  "mttd_s": round(t1 - t0) if t1 else None, "mttr_s": round(t3 - t0) if t3 else None,
                  "alertes": etat["alertes"],
                  "date": datetime.fromtimestamp(t0, timezone.utc).isoformat(timespec="seconds")}
        ecrire_journal(entree)
        print(f"\n{'✅ Incident clos' if t3 else '⚠️  Incident abandonné'}. C'était {scenario} : {sc['titre']}.")
        print(f"   MTTD {duree(entree['mttd_s'])}   MTTR {duree(entree['mttr_s'])}"
              f"   → {JOURNAL.relative_to(RACINE)}")
        if not t3 and not sc.get("gitops"):
            print("   Pour tout remettre à zéro : python3 scripts/chaos.py annuler")
    finally:
        etat["fini"].set()
        c.fermer()


def afficher_etat(_args) -> None:
    c = Cluster()
    try:
        for s in SERVICES:
            actives = pannes_actives(c.pannes(s))
            print(f"{s:9} {actives or 'aucune panne'}")
        print("S5 (mauvaise config) :", {True: "EN PLACE", False: "absente", None: "en transition"}[c.s5_en_place()])
        alertes = c.alertes()
        print(f"Alertes actives : {len(alertes)}")
        for a in alertes:
            print(f"  🔔 {a['labels']['alertname']} : {a['annotations'].get('summary', '')}")
    finally:
        c.fermer()


def annuler(_args) -> None:
    c = Cluster()
    try:
        for s in SERVICES:
            c.regler(s, ZERO)
            print(f"✅ {s} : interrupteurs à zéro")
        if c.s5_en_place():
            print("⚠️  La mauvaise configuration S5 est en place : elle s'annule par un git revert.")
    finally:
        c.fermer()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sous = p.add_subparsers(dest="commande", required=True)
    i = sous.add_parser("incident", help="provoque une panne et mesure MTTD / MTTR")
    i.add_argument("--scenario", choices=sorted(SCENARIOS), help="choisir la panne (sinon : au hasard, cachée)")
    i.add_argument("--revele", action="store_true", help="annoncer la panne tirée au hasard")
    i.add_argument("--mode", help="étiquette de la mesure (défaut : sans-sentinel, ou avec-sentinel si --auto)")
    i.add_argument("--auto", action="store_true",
                   help="mesure sans intervention humaine : Sentinel doit réparer seul")
    i.add_argument("--limite", type=int, default=30, help="minutes avant d'abandonner, en mode --auto")
    i.set_defaults(fonction=incident)
    sous.add_parser("etat", help="pannes et alertes en cours").set_defaults(fonction=afficher_etat)
    sous.add_parser("annuler", help="remet tous les interrupteurs à zéro").set_defaults(fonction=annuler)
    args = p.parse_args()
    if args.commande == "incident" and not args.mode:
        args.mode = "avec-sentinel" if args.auto else "sans-sentinel"
    args.fonction(args)


if __name__ == "__main__":
    main()
