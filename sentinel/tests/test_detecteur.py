"""Le détecteur sur des pannes simulées, calquées sur les incidents réels de l'étape 6."""
from conftest import T0, bruit

from sentinel.detecteur import Detecteur, ecart, periodes, recuperer, saturation


def derouler(cfg, mimir, debut, fin):
    series = recuperer(cfg, mimir, debut, fin)
    det, evenements, t = Detecteur(cfg), [], debut
    while t <= fin:
        evenements += det.evaluer(series, t)
        t += cfg.pas_s
    return evenements


def premiers(evenements, type_="debut"):
    return [a for e, a in evenements if e == type_]


def test_s4_base_lente_sous_le_seuil_classique(cfg, fausse_mimir):
    """0,02 s -> 0,85 s : sous le seuil fixe de 1 s, mais 40 fois l'habitude."""
    normal = bruit(0.02, 0.004)
    mimir = fausse_mimir({"latence": {"orders": lambda t: normal(t) if t < T0 else 0.85}})
    debuts = premiers(derouler(cfg, mimir, T0 - 600, T0 + 300))
    assert len(debuts) == 1
    a = debuts[0]
    assert (a.signal, a.service) == ("latence", "orders")
    assert T0 <= a.confirmee <= T0 + 2 * cfg.pas_s  # détectée en 30 s au plus
    assert "850 ms" in a.message
    assert 0.015 < a.reference < 0.025  # l'habitude apprise : 20 ms environ


def test_un_pic_isole_n_est_pas_une_anomalie(cfg, fausse_mimir):
    normal = bruit(0.02, 0.004)
    mimir = fausse_mimir({"latence": {"catalog": lambda t: 0.4 if abs(t - T0) < 1 else normal(t)}})
    assert premiers(derouler(cfg, mimir, T0 - 600, T0 + 600)) == []


def test_s1_erreurs_sur_payment(cfg, fausse_mimir):
    mimir = fausse_mimir({"erreurs": {"payment": lambda t: 0.0 if t < T0 else 0.3,
                                      "catalog": lambda t: 0.0}})
    (a,) = premiers(derouler(cfg, mimir, T0 - 600, T0 + 300))
    assert (a.signal, a.service) == ("erreurs", "payment")
    assert "30.0 %" in a.message and "habituellement 0.0 %" in a.message


def test_quelques_erreurs_habituelles_ne_declenchent_rien(cfg, fausse_mimir):
    habituel = bruit(0.01, 0.003)  # 1 % d'erreurs en temps normal
    mimir = fausse_mimir({"erreurs": {"orders": lambda t: habituel(t) if t < T0 else 0.02}})
    assert premiers(derouler(cfg, mimir, T0 - 600, T0 + 600)) == []


def test_s3_la_fuite_memoire_est_vue_avant_le_crash(cfg, fausse_mimir):
    """De 25 % à 100 % en 190 s, comme la fuite de 1 Mo/s sur 256 Mio."""
    pente = 0.75 / 190
    mimir = fausse_mimir({"memoire": {"orders": lambda t: 0.25 if t < T0 else min(1.0, 0.25 + pente * (t - T0))}})
    (a,) = premiers(derouler(cfg, mimir, T0 - 600, T0 + 180))
    assert a.signal == "memoire"
    assert a.confirmee < T0 + 190  # avant l'OOMKill
    assert "limite atteinte dans" in a.message


def test_une_memoire_haute_mais_stable_est_normale(cfg, fausse_mimir):
    mimir = fausse_mimir({"memoire": {"orders": bruit(0.7, 0.01)}})
    assert premiers(derouler(cfg, mimir, T0 - 600, T0 + 600)) == []


def test_pas_de_jugement_pendant_l_apprentissage(cfg, fausse_mimir):
    """Moins de 15 min d'historique : Sentinel apprend et ne dit rien."""
    mimir = fausse_mimir({"latence": {"orders": lambda t: None if t < T0 - 600 else (0.02 if t < T0 else 0.85)}})
    assert premiers(derouler(cfg, mimir, T0 - 60, T0 + 300)) == []


def test_fin_d_anomalie_apres_retour_a_la_normale(cfg, fausse_mimir):
    mimir = fausse_mimir({"latence": {"orders": lambda t: 0.85 if T0 <= t < T0 + 300 else 0.02}})
    evenements = derouler(cfg, mimir, T0 - 600, T0 + 600)
    (debut,), (fin,) = premiers(evenements), premiers(evenements, "fin")
    assert debut is fin and T0 + 300 <= fin.fin <= T0 + 300 + 2 * cfg.pas_s


def test_les_services_hors_configuration_sont_ignores(cfg, fausse_mimir):
    mimir = fausse_mimir({"latence": {"postgres": lambda t: 0.02 if t < T0 else 5.0}})
    assert premiers(derouler(cfg, mimir, T0 - 600, T0 + 300)) == []


def test_ecart_sur_un_service_parfaitement_stable(cfg):
    latence = next(s for s in cfg.signaux if s.nom == "latence")
    assert ecart(0.021, [0.02] * 100, latence)[0] is False  # +1 ms : rien
    assert ecart(0.30, [0.02] * 100, latence)[0] is True


def test_saturation():
    niveau, secondes = saturation([(t, 0.5 + 0.01 * t) for t in range(0, 60, 15)])
    assert round(niveau, 2) == 0.95 and round(secondes) == 5
    assert saturation([(t, 0.6) for t in range(0, 60, 15)])[1] is None
    assert saturation([(t, 0.6 - 0.001 * t) for t in range(0, 60, 15)])[1] is None


def test_une_panne_qui_suit_une_autre_de_pres_est_vue(cfg, fausse_mimir):
    """Comme S4 juste après S2 : la latence de la panne précédente ne devient pas l'habitude."""
    def latence(t):
        if T0 - 1200 <= t < T0 - 360:
            return 4.5  # incident précédent (14 min)
        return 0.85 if t >= T0 else 0.24
    mimir = fausse_mimir({"latence": {"orders": latence}})
    evenements = derouler(cfg, mimir, T0 - 3900, T0 + 300)
    apres = [a for a in premiers(evenements) if a.confirmee >= T0]
    assert len(apres) == 1 and apres[0].confirmee <= T0 + 2 * cfg.pas_s
    assert "habituellement 240 ms" in apres[0].message


def test_l_habitude_vient_de_la_session_precedente(cfg, fausse_mimir):
    """Cluster éteint pendant 4 h puis rallumé 5 min avant la panne : Mimir se souvient."""
    def latence(t):
        if T0 - 5 * 3600 <= t < T0 - 4 * 3600:
            return 0.02  # session précédente
        if t < T0 - 300:
            return None  # cluster éteint : aucune donnée
        return 0.02 if t < T0 else 1.5
    mimir = fausse_mimir({"latence": {"catalog": latence}})
    (a,) = premiers(derouler(cfg, mimir, T0 - 240, T0 + 300))
    assert a.service == "catalog" and a.confirmee <= T0 + 2 * cfg.pas_s


def test_periodes_depuis_les_instants_d_anomalie():
    points = [(t, 1.0) for t in (0, 60, 120, 180)] + [(t, 1.0) for t in (600, 660)]
    assert periodes(points, 60) == [(0, 240), (600, 720)]
    assert periodes([], 60) == []
