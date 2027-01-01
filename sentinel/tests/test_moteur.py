"""Le moteur en direct, sur une panne S2 simulée (latence de catalog qui se propage)."""
import io
import json
import urllib.request

from conftest import T0

from sentinel.logs import Ligne
from sentinel.moteur import Moteur, voisins
from sentinel.serveur import demarrer


class Horloge:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class FauxLoki:
    def lignes(self, requete, debut, fin):
        return [Ligne(T0 + i, "catalog", "ERROR", "Database connection pool exhausted")
                for i in range(5) if debut <= T0 + i <= fin]


class FausseKube:
    def __init__(self, echec=False):
        self.patchs, self.echec = [], echec

    def patch(self, chemin, corps):
        if self.echec:
            raise PermissionError("403 Forbidden")
        self.patchs.append(chemin)
        return {}

    def get(self, chemin):
        if "applications" in chemin:
            return {"metadata": {"name": "shop"}, "status": {"history": []}}
        return {"items": []}


def s2(t):
    return 2.3 if T0 <= t < T0 + 300 else 0.02


def lancer(cfg, fausse_mimir, duree, loki=None, kube=None, fin_panne=300):
    def panne(valeur, normale, debut=0):
        return lambda t: valeur if T0 + debut <= t < T0 + fin_panne else normale
    mimir = fausse_mimir({"latence": {"catalog": panne(2.3, 0.02), "orders": panne(4.5, 0.24, 30),
                                      "frontend": panne(2.4, 0.19)}})
    sortie, horloge = io.StringIO(), Horloge(T0 - 60)
    moteur = Moteur(cfg, mimir, loki, kube, object() if kube else None, sortie, horloge)
    while horloge.t <= T0 + duree:
        moteur.cycle()
        horloge.t += cfg.pas_s
    return moteur, [json.loads(l) for l in sortie.getvalue().splitlines()]


def test_voisins(cfg):
    assert voisins(cfg, "orders") == {"catalog", "payment", "frontend"}
    assert voisins(cfg, "payment") == {"orders"}


def test_un_seul_incident_sa_cause_puis_sa_cloture(cfg, fausse_mimir):
    moteur, lignes = lancer(cfg, fausse_mimir, 600, FauxLoki(), FausseKube())
    evenements = [l["evenement"] for l in lignes]
    assert evenements.count("incident_ouvert") == 1 and evenements.count("incident_clos") == 1
    ouvert = next(l for l in lignes if l["evenement"] == "incident_ouvert")["incident"]
    assert ouvert["cause"] == "catalog" and ouvert["action"].startswith("redémarrer catalog")
    assert set(ouvert["services"]) == {"catalog", "frontend", "orders"}
    assert any("Database connection pool exhausted" in i for i in ouvert["indices"])
    clos = next(l for l in lignes if l["evenement"] == "incident_clos")
    assert 300 <= clos["duree_s"] <= 360 and not moteur.ouverts  # durée : jusqu'à la fin des anomalies
    assert "sentinel_incidents_total 1" in moteur.metriques()


def test_l_analyse_attend_que_les_voisins_reagissent(cfg, fausse_mimir):
    _, lignes = lancer(cfg, fausse_mimir, 600)
    ouvert = next(l for l in lignes if l["evenement"] == "incident_ouvert")
    premiere_anomalie = next(l for l in lignes if l["evenement"] == "anomalie")
    assert ouvert["ts"] > premiere_anomalie["ts"]  # 45 s plus tard : orders a eu le temps d'apparaître
    assert "orders" in ouvert["incident"]["services"]


def test_sources_manquantes_sans_arret(cfg, fausse_mimir):
    class LokiEnPanne:
        def lignes(self, *a):
            raise ConnectionError("loki injoignable")
    _, lignes = lancer(cfg, fausse_mimir, 120, LokiEnPanne())
    ouvert = next(l for l in lignes if l["evenement"] == "incident_ouvert")
    assert ouvert["incident"]["cause"] == "catalog"  # l'analyse se fait quand même, avec les métriques
    assert "logs" in ouvert["sources_manquantes"][0]


def test_mimir_injoignable(cfg):
    class MimirEnPanne:
        def plage(self, *a):
            raise ConnectionError("mimir injoignable")
    sortie = io.StringIO()
    moteur = Moteur(cfg, MimirEnPanne(), sortie=sortie, horloge=Horloge(T0))
    moteur.cycle()
    assert json.loads(sortie.getvalue())["evenement"] == "erreur" and moteur.stats["erreurs"] == 1


def test_serveur_metrics_et_sante(cfg, fausse_mimir):
    moteur, _ = lancer(cfg, fausse_mimir, 30)
    horloge = Horloge(moteur.stats["dernier_cycle"] + 10)
    serveur = demarrer(moteur, 0, horloge)
    url = f"http://127.0.0.1:{serveur.server_port}"
    try:
        metriques = urllib.request.urlopen(f"{url}/metrics").read().decode()
        assert 'sentinel_anomalie_active{signal="latence",cible="catalog"} 1' in metriques
        assert urllib.request.urlopen(f"{url}/health").status == 200
        horloge.t += 600  # plus aucun cycle depuis 10 min
        try:
            urllib.request.urlopen(f"{url}/health")
            raise AssertionError("aurait dû répondre 503")
        except urllib.error.HTTPError as e:
            assert e.code == 503
    finally:
        serveur.shutdown()


def test_une_anomalie_de_30_s_n_est_pas_un_incident(cfg, fausse_mimir):
    """Constaté le 01/01 : 30 s d'erreurs pendant le déploiement de v1.0.5 -> « annuler v1.0.5 » !"""
    mimir = fausse_mimir({"erreurs": {"orders": lambda t: 0.04 if T0 <= t < T0 + 20 else 0.0}})
    sortie, horloge = io.StringIO(), Horloge(T0 - 60)
    moteur = Moteur(cfg, mimir, sortie=sortie, horloge=horloge)
    while horloge.t <= T0 + 300:
        moteur.cycle()
        horloge.t += cfg.pas_s
    evenements = [json.loads(l)["evenement"] for l in sortie.getvalue().splitlines()]
    assert "anomalie_passagere" in evenements
    assert "incident_ouvert" not in evenements and "incident_clos" not in evenements
    assert "sentinel_incidents_total 0" in moteur.metriques()


def test_une_rechute_pendant_la_reparation_reste_le_meme_incident(cfg, fausse_mimir):
    """Constaté le 01/01 : pendant le redémarrage de payment, l'erreur est revenue 30 s -> 2e incident."""
    def erreurs(t):
        return 0.15 if T0 <= t < T0 + 120 or T0 + 165 <= t < T0 + 200 else 0.0
    mimir = fausse_mimir({"erreurs": {"payment": erreurs}})
    sortie, horloge = io.StringIO(), Horloge(T0 - 60)
    moteur = Moteur(cfg, mimir, sortie=sortie, horloge=horloge)
    while horloge.t <= T0 + 600:
        moteur.cycle()
        horloge.t += cfg.pas_s
    evenements = [json.loads(l)["evenement"] for l in sortie.getvalue().splitlines()]
    assert evenements.count("incident_ouvert") == 1 and evenements.count("incident_clos") == 1


def agir(cfg):
    import dataclasses
    return dataclasses.replace(cfg, remediation_mode="agir")


def test_sentinel_repare_puis_verifie(cfg, fausse_mimir):
    kube = FausseKube()
    moteur, lignes = lancer(agir(cfg), fausse_mimir, 600, FauxLoki(), kube)
    assert kube.patchs == ["/apis/apps/v1/namespaces/shop/deployments/catalog"]  # une seule action
    executee = next(l for l in lignes if l["evenement"] == "action_executee")
    assert executee["cible"] == "catalog"
    clos = next(l for l in lignes if l["evenement"] == "incident_clos")
    assert clos["repare_par_sentinel"] is True
    assert clos["incident"]["remediation"]["resultat"] == "réussie"
    assert 'sentinel_actions_total{type="redemarrer",resultat="reussie"} 1' in moteur.metriques()


def test_reparation_inefficace_un_humain_prend_la_main(cfg, fausse_mimir):
    kube = FausseKube()
    _, lignes = lancer(agir(cfg), fausse_mimir, 1100, FauxLoki(), kube, fin_panne=800)
    evenements = [l["evenement"] for l in lignes]
    assert "action_inefficace" in evenements and len(kube.patchs) == 1  # pas d'acharnement
    clos = next(l for l in lignes if l["evenement"] == "incident_clos")
    assert clos["repare_par_sentinel"] is False


def test_action_refusee_par_kubernetes(cfg, fausse_mimir):
    _, lignes = lancer(agir(cfg), fausse_mimir, 400, FauxLoki(), FausseKube(echec=True))
    echouee = next(l for l in lignes if l["evenement"] == "action_echouee")
    assert "403" in echouee["message"]


def test_mode_proposer_aucune_action(cfg, fausse_mimir):
    import dataclasses
    kube = FausseKube()
    _, lignes = lancer(dataclasses.replace(cfg, remediation_mode="proposer"), fausse_mimir, 400, FauxLoki(), kube)
    assert kube.patchs == []
    proposee = next(l for l in lignes if l["evenement"] == "action_proposee")
    assert proposee["cible"] == "catalog" and "proposer" in proposee["raison"]


def test_une_autre_panne_pendant_le_calme_est_un_nouvel_incident(cfg, fausse_mimir):
    """Constaté le 01/01 : S2 (catalog) arrivée 2 min après la fin de S1 (payment) avait été
    fusionnée avec S1 ; l'action « une par incident » étant déjà prise, catalog n'a jamais été réparé."""
    mimir = fausse_mimir({
        "erreurs": {"payment": lambda t: 0.15 if T0 <= t < T0 + 200 else 0.0},
        "latence": {"catalog": lambda t: 2.0 if T0 + 260 <= t < T0 + 600 else 0.02},
    })
    kube = FausseKube()
    sortie, horloge = io.StringIO(), Horloge(T0 - 60)
    moteur = Moteur(agir(cfg), mimir, None, kube, object(), sortie, horloge)
    while horloge.t <= T0 + 1000:
        moteur.cycle()
        horloge.t += cfg.pas_s
    lignes = [json.loads(l) for l in sortie.getvalue().splitlines()]
    ouverts = [l["incident"]["cause"] for l in lignes if l["evenement"] == "incident_ouvert"]
    assert ouverts == ["payment", "catalog"]
    assert kube.patchs == ["/apis/apps/v1/namespaces/shop/deployments/payment",
                           "/apis/apps/v1/namespaces/shop/deployments/catalog"]
    assert "action_inefficace" not in [l["evenement"] for l in lignes]


def test_apres_un_redemarrage_sentinel_se_souvient_des_pannes_passees(cfg, fausse_mimir):
    """Constaté le 01/01 : Sentinel redémarré après 35 min de S2 non réparé ; la latence de 2 s
    était devenue « l'habitude » de catalog, et le S2 suivant est passé inaperçu."""
    def latence(t):
        if T0 - 3000 <= t < T0 - 900:  # panne passée, jamais réparée (35 min)
            return 2.3
        return 2.3 if t >= T0 else 0.02

    def memoire(t):  # ce que Sentinel avait publié dans Mimir à l'époque : sa métrique d'anomalie
        return 1.0 if T0 - 2940 <= t < T0 - 900 else None

    def scenario(avec_memoire):
        fonctions = {"latence": {"catalog": latence}}
        if avec_memoire:
            fonctions["sentinel"] = {"latence:catalog": memoire}
        sortie, horloge = io.StringIO(), Horloge(T0 - 60)
        moteur = Moteur(cfg, fausse_mimir(fonctions), sortie=sortie, horloge=horloge)  # tout neuf
        while horloge.t <= T0 + 120:
            moteur.cycle()
            horloge.t += cfg.pas_s
        return [json.loads(l) for l in sortie.getvalue().splitlines()]

    sans = scenario(avec_memoire=False)
    assert not any(l["evenement"] == "anomalie" for l in sans)  # le défaut d'origine, reproduit
    avec = scenario(avec_memoire=True)
    assert next(l for l in avec if l["evenement"] == "memoire_relue")["periodes"] == 1
    assert any(l["evenement"] == "anomalie" and l["cible"] == "catalog" for l in avec)


def test_un_revert_attend_l_humain_sans_etre_juge_inefficace(cfg, fausse_mimir, monkeypatch):
    """S5 : Sentinel ouvre la PR de revert ; tant qu'un humain ne l'a pas fusionnée, la panne
    continue. Ce n'est pas un échec de Sentinel : l'incident reste « PR ouverte »."""
    from sentinel.remediateur import Decision, Remediateur

    class FausseApp:
        prs = []

        def ouvrir_pr_de_revert(self, sha, explication):
            self.prs.append(sha)
            return "https://github.com/x/y/pull/9"

    app = FausseApp()
    monkeypatch.setattr(Remediateur, "decider",
                        lambda self, inc, t: Decision("revert", "c2", True, "déploiement fautif"))
    original = Moteur.__init__

    def avec_app(self, *a, **k):
        original(self, *a, **k, github_app=app)
    monkeypatch.setattr(Moteur, "__init__", avec_app)
    kube = FausseKube()
    _, lignes = lancer(agir(cfg), fausse_mimir, 1100, FauxLoki(), kube, fin_panne=800)
    evenements = [l["evenement"] for l in lignes]
    assert app.prs == ["c2"] and kube.patchs == []  # une seule PR, aucun redémarrage
    assert "action_inefficace" not in evenements
    executee = next(l for l in lignes if l["evenement"] == "action_executee")
    assert executee["detail"] == "https://github.com/x/y/pull/9"
    clos = next(l for l in lignes if l["evenement"] == "incident_clos")
    assert clos["incident"]["remediation"]["resultat"] == "réussie (PR fusionnée par un humain)"
    assert clos["repare_par_sentinel"] is True
