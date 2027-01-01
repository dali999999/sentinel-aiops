from sentinel.changements import avant, collecter, depuis_argocd, depuis_replicasets, services_touches, date_iso


class FauxGitHub:
    def __init__(self, diffs):
        self.diffs, self.appels = diffs, 0

    def comparer(self, base, tete):
        self.appels += 1
        return self.diffs[(base, tete)]


class FauxKube:
    def __init__(self, reponses):
        self.reponses = reponses

    def get(self, chemin):
        return self.reponses[chemin]


def application(*historique):
    return {"metadata": {"name": "shop"},
            "status": {"history": [{"id": i, "revision": r, "deployedAt": d} for i, (r, d) in enumerate(historique)]}}


def rs(service, cree, revision, redemarre=None):
    annotations = {"kubectl.kubernetes.io/restartedAt": redemarre} if redemarre else {}
    return {"metadata": {"name": f"{service}-x", "creationTimestamp": cree,
                         "annotations": {"deployment.kubernetes.io/revision": revision},
                         "ownerReferences": [{"kind": "Deployment", "name": service}]},
            "spec": {"template": {"metadata": {"annotations": annotations}}}}


S5_DIFF = {"fichiers": ["k8s/shop/base/orders.yaml"],
           "commits": [("f2705ca", "config(orders): nouvelle adresse du service de paiement")]}


def test_services_touches(cfg):
    assert services_touches(["k8s/shop/base/orders.yaml"], cfg) == ("orders",)
    assert services_touches(["apps/payment/main.py", "README.md"], cfg) == ("payment",)
    assert set(services_touches(["k8s/shop/overlays/ovh/kustomization.yaml"], cfg)) == set(cfg.services)
    assert services_touches(["sentinel/sentinel/drain.py", "scripts/chaos.py"], cfg) == ()


def test_s5_le_deploiement_argo_cd_et_son_commit(cfg):
    github = FauxGitHub({("aaa1111", "f2705ca0"): S5_DIFF,
                         ("f2705ca0", "bbb2222"): {"fichiers": ["sentinel/x.py"], "commits": [("bbb2222", "sentinel")]}})
    app = application(("aaa1111", "2027-01-01T00:20:00Z"), ("f2705ca0", "2027-01-01T00:59:10Z"),
                      ("bbb2222", "2027-01-01T01:30:00Z"))
    demarrage, s5 = depuis_argocd(app, github, cfg)  # le 3e ne touche aucun service : ignoré
    assert demarrage.type == "demarrage"
    assert s5.type == "deploiement" and s5.services == ("orders",)
    assert "nouvelle adresse du service de paiement" in s5.resume and "f2705ca" in s5.resume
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
    changements = collecter(cfg, kube, FauxGitHub({("aaa1111", "f2705ca0"): S5_DIFF}))
    assert [c.type for c in changements] == ["demarrage", "redemarrage", "deploiement"]
    t0 = date_iso("2027-01-01T01:02:21Z")
    recents = avant(changements, t0, cfg.changements_fenetre_s)
    assert [c.services for c in recents] == [("orders",), ("catalog",)]  # du plus récent au plus ancien
