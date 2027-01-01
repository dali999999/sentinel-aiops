"""Les garde-fous du remédiateur, un par un."""
import dataclasses

import pytest

from sentinel.correlateur import Candidat, Incident
from sentinel.remediateur import Remediateur

T = 1_000_000.0


class FausseKube:
    def __init__(self, echec=False):
        self.patchs, self.echec = [], echec

    def patch(self, chemin, corps):
        if self.echec:
            raise PermissionError("403 Forbidden")
        self.patchs.append((chemin, corps))
        return {}


def incident(plan=("redemarrer", "payment"), confiance="élevée", contexte=""):
    return Incident(T, ["payment"], Candidat("payment", 6), confiance, [], None, "redémarrer payment",
                    [], [], contexte, plan)


@pytest.fixture
def agir(cfg):
    return dataclasses.replace(cfg, remediation_mode="agir")


def test_la_configuration_de_la_boutique(cfg):
    assert cfg.remediation_mode == "agir" and cfg.remediation_confiance == "élevée"
    assert set(cfg.remediation_redemarrer) == {"frontend", "orders", "catalog", "payment"}
    assert cfg.remediation_revert is True and cfg.remediation_github_app == "/var/run/secrets/sentinel-github"
    assert (cfg.remediation_delai_service_s, cfg.remediation_max_par_heure) == (900, 3)


def test_redemarrage_autorise_et_execute(agir):
    kube = FausseKube()
    r = Remediateur(agir, kube)
    d = r.decider(incident(), T)
    assert d.executer and d.type == "redemarrer" and d.cible == "payment"
    r.executer(d, 7, T)
    chemin, corps = kube.patchs[0]
    assert chemin == "/apis/apps/v1/namespaces/shop/deployments/payment"
    annotations = corps["spec"]["template"]["metadata"]["annotations"]
    assert annotations["sentinel-aiops/incident"] == "7" and "kubectl.kubernetes.io/restartedAt" in annotations


@pytest.mark.parametrize("mode, attendu", [("observer", "observer"), ("proposer", "proposer")])
def test_les_modes_qui_n_agissent_pas(cfg, mode, attendu):
    d = Remediateur(dataclasses.replace(cfg, remediation_mode=mode), FausseKube()).decider(incident(), T)
    assert not d.executer and attendu in d.raison


def test_confiance_insuffisante(agir):
    d = Remediateur(agir, FausseKube()).decider(incident(confiance="moyenne"), T)
    assert not d.executer and "un humain décide" in d.raison


def test_jamais_au_demarrage_du_cluster(agir):
    d = Remediateur(agir, FausseKube()).decider(incident(contexte="démarrage du cluster"), T)
    assert not d.executer and "démarrage" in d.raison


def test_liste_blanche(agir):
    r = Remediateur(agir, FausseKube())
    assert not r.decider(incident(plan=("redemarrer", "postgres")), T).executer
    d = r.decider(incident(plan=("revert", "f2705ca00")), T)
    assert not d.executer and "GitHub App absente" in d.raison  # revert permis, mais pas d'identité GitHub
    sans = Remediateur(dataclasses.replace(agir, remediation_revert=False), FausseKube(), github=object())
    assert "liste blanche" in sans.decider(incident(plan=("revert", "f2705ca00")), T).raison


class FausseApp:
    def __init__(self):
        self.prs = []

    def ouvrir_pr_de_revert(self, sha, explication):
        self.prs.append((sha, explication))
        return "https://github.com/x/y/pull/99"


def test_revert_par_pr_sans_jamais_fusionner(agir):
    app, kube = FausseApp(), FausseKube()
    r = Remediateur(agir, kube, github=app)
    d = r.decider(incident(plan=("revert", "f2705ca00")), T)
    assert d.executer
    assert r.executer(d, 7, T, "cause payment") == "https://github.com/x/y/pull/99"
    assert app.prs == [("f2705ca00", "incident n°7 : cause payment")] and kube.patchs == []


def test_pas_deux_fois_le_meme_service_en_15_min(agir):
    r = Remediateur(agir, FausseKube())
    r.executer(r.decider(incident(), T), 1, T)
    assert "moins de 15 min" in r.decider(incident(), T + 600).raison
    assert r.decider(incident(), T + 901).executer


def test_au_plus_3_actions_par_heure(agir):
    r = Remediateur(agir, FausseKube())
    for i, service in enumerate(["frontend", "orders", "catalog"]):
        r.executer(r.decider(incident(("redemarrer", service)), T + i), i, T + i)
    d = r.decider(incident(("redemarrer", "payment")), T + 10)
    assert not d.executer and "3 actions cette heure-ci" in d.raison
