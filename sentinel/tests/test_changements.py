from sentinel.changements import avant, collecter, depuis_argocd, depuis_replicasets, services_touches, date_iso


class FauxGitHub:
    def __init__(self, diffs, commits=None):
        self.diffs, self.commits, self.appels = diffs, commits or {}, 0

    def comparer(self, base, tete):
        self.appels += 1
        return self.diffs[(base, tete)]

    def fichiers_du_commit(self, sha):
        return self.commits[sha]


class FauxKube:
    def __init__(self, reponses):
        self.reponses = reponses

    def get(self, chemin):
        return self.reponses[chemin]


def application(*historique):
    return {"metadata": {"name": "shop"},
            "status": {"history": [{"id": i, "revision": r, "deployedAt": d} for i, (r, d) in enumerate(historique)]}}


def rs(service, cree, revision, redemarre=None, incident=None):
    annotations = {"kubectl.kubernetes.io/restartedAt": redemarre} if redemarre else {}
    if incident:
        annotations["sentinel-aiops/incident"] = incident
    return {"metadata": {"name": f"{service}-x", "creationTimestamp": cree,
                         "annotations": {"deployment.kubernetes.io/revision": revision},
                         "ownerReferences": [{"kind": "Deployment", "name": service}]},
            "spec": {"template": {"metadata": {"annotations": annotations}}}}


S5_DIFF = {"fichiers": ["k8s/shop/base/orders.yaml", "scripts/chaos.py"],
           "commits": [("54faa65aa", "fix(chaos): la CI de la PR S5 ne doit pas refuser la panne elle-même"),
                       ("b9d1016bb", "fix(chaos): patienter tant que GitHub n'a enregistré aucune vérification"),
                       ("f2705ca00", "config(orders): nouvelle adresse du service de paiement")]}
S5_COMMITS = {"54faa65aa": ["scripts/chaos.py"], "b9d1016bb": ["scripts/chaos.py"],
              "f2705ca00": ["k8s/shop/base/orders.yaml"]}


def test_services_touches(cfg):
    assert services_touches(["k8s/shop/base/orders.yaml"], cfg) == ("orders",)
    assert services_touches(["apps/payment/main.py", "README.md"], cfg) == ("payment",)
    assert set(services_touches(["k8s/shop/overlays/ovh/kustomization.yaml"], cfg)) == set(cfg.services)
    assert services_touches(["sentinel/sentinel/drain.py", "scripts/chaos.py"], cfg) == ()


def test_s5_le_deploiement_argo_cd_et_son_commit(cfg):
    github = FauxGitHub({("aaa1111", "f2705ca0"): S5_DIFF,
                         ("f2705ca0", "bbb2222"): {"fichiers": ["sentinel/x.py"], "commits": [("bbb2222", "sentinel")]}},
                        S5_COMMITS)
    app = application(("aaa1111", "2027-01-01T00:20:00Z"), ("f2705ca0", "2027-01-01T00:59:10Z"),
                      ("bbb2222", "2027-01-01T01:30:00Z"))
    demarrage, s5 = depuis_argocd(app, github, cfg)  # le 3e ne touche aucun service : ignoré
    assert demarrage.type == "demarrage"
    assert s5.type == "deploiement" and s5.services == ("orders",)
    assert "nouvelle adresse du service de paiement" in s5.resume and "f2705ca" in s5.resume
    assert s5.commits == (("f2705ca00", "config(orders): nouvelle adresse du service de paiement"),)
    assert "chaos" not in s5.resume  # les deux commits du script de chaos sont écartés
    assert not s5.est_un_revert
    assert s5.t == date_iso("2027-01-01T00:59:10Z")


def test_replicasets_demarrage_redemarrage_et_nouvelle_version(cfg):
    changements = depuis_replicasets([
        rs("catalog", "2026-12-31T16:25:00Z", "1"),
        rs("catalog", "2026-12-31T16:49:05Z", "2", redemarre="2026-12-31T16:49:04Z"),
        rs("orders", "2027-01-01T00:59:20Z", "3"),
        rs("postgres", "2026-12-31T16:25:00Z", "1"),  # pas un service surveillé
    ], cfg)
    assert [c.type for c in changements] == ["demarrage", "redemarrage", "deploiement"]
    assert "redémarrage manuel" in changements[1].resume


def test_collecter_sans_doublon_entre_argo_cd_et_kubernetes(cfg):
    kube = FauxKube({
        "/apis/argoproj.io/v1alpha1/namespaces/argocd/applications/shop":
            application(("aaa1111", "2027-01-01T00:20:00Z"), ("f2705ca0", "2027-01-01T00:59:10Z")),
        "/apis/apps/v1/namespaces/shop/replicasets": {"items": [
            rs("orders", "2027-01-01T00:59:20Z", "3"),  # la même chose, vue côté Kubernetes
            rs("catalog", "2027-01-01T00:40:00Z", "2", redemarre="2027-01-01T00:40:00Z")]},
    })
    changements = collecter(cfg, kube, FauxGitHub({("aaa1111", "f2705ca0"): S5_DIFF}, S5_COMMITS))
    assert [c.type for c in changements] == ["demarrage", "redemarrage", "deploiement"]
    t0 = date_iso("2027-01-01T01:02:21Z")
    recents = avant(changements, t0, cfg.changements_fenetre_s)
    assert [c.services for c in recents] == [("orders",), ("catalog",)]  # du plus récent au plus ancien


def test_un_revert_est_reconnu(cfg):
    github = FauxGitHub({("a", "b"): {"fichiers": ["k8s/shop/base/orders.yaml"],
                                      "commits": [("fc7a2da", 'Revert "config(orders): nouvelle adresse" (#34)')]}})
    _, revert = depuis_argocd(application(("a", "2027-01-01T00:00:00Z"), ("b", "2027-01-01T01:44:42Z")), github, cfg)
    assert revert.est_un_revert


def test_un_redemarrage_par_sentinel_est_reconnu(cfg):
    (c,) = depuis_replicasets([rs("payment", "2027-01-01T03:02:40Z", "4", "2027-01-01T03:02:39Z", incident="3")], cfg)
    assert c.type == "redemarrage" and "par Sentinel (incident n°3)" in c.resume
