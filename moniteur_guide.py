"""
========================================================================================
MONITEUR GUIDE - CALIBRATION + DETECTION D'APNEE EN DIRECT (5 balises Nordic)
========================================================================================
Le programme te dit quoi faire. Tu n'appuies sur rien : ta main ne bouge pas.

  1. PREPARE-TOI   15 s   assieds-toi, ne bouge plus
  2. APNEE 18 s puis RESPIRE 30 s, deux fois : calibration (respire AMPLE)
  4. TEST          240 s  respire normalement ; le programme annonce 4 apnees
                          (12 a 18 s) a des moments tires au hasard
  5. FIN                  sauvegarde automatique

Un bip marque chaque changement. Pendant le test, le detecteur n'utilise QUE le
RSSI et la calibration : il ne connait pas les moments tires au hasard.

A la fin, le programme compare ses detections aux vraies apnees et affiche le score.

Fichiers ecrits (prefixe AAAA-MM-JJ_<test>_<HHhMM>) :
  _hj180.csv ... _hj5.csv   RSSI brut (meme format que moniteur_5_balises.py)
  _detections.csv           apnees detectees par le programme
  _calibration.csv          score de chaque balise et balises retenues
  _protocole.csv            les vraies phases (a NE PAS m'envoyer en premier)

Usage (meme dossier que moniteur_5_balises.py) :
    python moniteur_guide.py --test guide1
    python moniteur_guide.py --test guide1 --apnees 4 --duree-test 240
    python moniteur_guide.py --simulation      -> essai sans balises, 10x plus vite
========================================================================================
"""

import argparse
import random
import sys
import threading
import time

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.signal import butter, filtfilt, medfilt

import moniteur_5_balises as mon

# --------------------------------------------------------------------------------------
# PARAMETRES
# --------------------------------------------------------------------------------------
FS = 20.0                    # Hz, grille de calcul
BANDE = (0.10, 1.00)         # Hz, bande respiratoire
FENETRE_AMP = 6.0            # s, fenetre de l'amplitude glissante
DUREE_PREP, DUREE_CAL_APNEE, DUREE_CAL_RESP = 15.0, 18.0, 30.0
CYCLES_CAL = 2              # apnee + respiration, repete 2 fois
SCORE_MIN = 1.4              # resp/apnee minimal pour retenir une balise (~ +3 dB)
MAX_BALISES = 2
MIN_DUREE_DETECTION = 4.0    # s sous le seuil avant de declarer une apnee
TOLERANCE_FIN = 8.0          # s apres la fin d'une apnee ou une detection compte encore

COULEURS_PHASE = {"PREPARE-TOI": "#888888", "APNEE": "#e8590c", "RESPIRE": "#2f9e44",
                  "FIN": "#888888"}

# --------------------------------------------------------------------------------------
# PROTOCOLE
# --------------------------------------------------------------------------------------
def construire_protocole(n_apnees, duree_test, graine):
    """Liste de (debut, fin, nom, partie). Temps en s depuis le debut du protocole."""
    rng = random.Random(graine)
    p = [(0.0, DUREE_PREP, "PREPARE-TOI", "prep")]
    t = DUREE_PREP
    for _ in range(CYCLES_CAL):
        p.append((t, t + DUREE_CAL_APNEE, "APNEE", "calibration")); t += DUREE_CAL_APNEE
        p.append((t, t + DUREE_CAL_RESP, "RESPIRE", "calibration")); t += DUREE_CAL_RESP
    debut_test = t
    # Apnees au hasard : 12-18 s, au moins 20 s de respiration avant chacune,
    # au moins 15 s de respiration a la fin.
    durees = [rng.uniform(12, 18) for _ in range(n_apnees)]
    libre = duree_test - sum(durees) - 20 * n_apnees - 15
    if libre < 0:
        raise ValueError("Test trop court pour ce nombre d'apnees.")
    coupures = sorted(rng.uniform(0, libre) for _ in range(n_apnees))
    ecarts = [coupures[0]] + [coupures[i] - coupures[i - 1] for i in range(1, n_apnees)]
    for d, e in zip(durees, ecarts):
        resp = 20 + e
        p.append((t, t + resp, "RESPIRE", "test")); t += resp
        p.append((t, t + d, "APNEE", "test")); t += d
    p.append((t, debut_test + duree_test, "RESPIRE", "test"))
    t = debut_test + duree_test
    p.append((t, t + 3600, "FIN", "fin"))
    return p, debut_test, t


def phase_a(p, t):
    for a, z, nom, partie in p:
        if a <= t < z:
            return a, z, nom, partie
    return p[-1]


# --------------------------------------------------------------------------------------
# TRAITEMENT DU SIGNAL
# --------------------------------------------------------------------------------------
_b, _a = butter(3, [BANDE[0] / (FS / 2), BANDE[1] / (FS / 2)], btype="band")


def amplitude_glissante(t, rssi, t_fin, duree=30.0):
    """Ecart-type (dB) du signal filtre sur les FENETRE_AMP dernieres secondes avant t_fin,
    calcule sur une fenetre de 'duree' s pour que le filtre soit stable."""
    if len(t) < 40:
        return None
    m = (t > t_fin - duree) & (t <= t_fin)
    if m.sum() < 40:
        return None
    g = np.arange(max(t[m][0], t_fin - duree), t_fin, 1.0 / FS)
    if len(g) < FENETRE_AMP * FS * 2:
        return None
    y = np.interp(g, t[m], rssi[m].astype(float))
    y = np.clip(y, np.median(y) - 15, np.median(y) + 15)
    y = filtfilt(_b, _a, medfilt(y, 5))
    return float(np.std(y[g > t_fin - FENETRE_AMP]))


def amplitude_serie(t, rssi, a, z):
    """Amplitudes glissantes (une par 0,5 s) entre a et z, pour la calibration."""
    out = []
    for tf in np.arange(a + FENETRE_AMP, z + 1e-9, 0.5):
        v = amplitude_glissante(t, rssi, tf)
        if v is not None:
            out.append(v)
    return np.array(out)


# --------------------------------------------------------------------------------------
# SIMULATION (essai sans balises)
# --------------------------------------------------------------------------------------
def worker_simulation(cibles, protocole, horloge, t0_protocole):
    cles = [b["cle"] for b in cibles]
    with mon.verrou:
        mon.cles_actives.extend(cles)
        mon._init_buffers(cles)
        for c in cles:
            mon.infos[c] = {"nom": c, "adresse": "SIMU", "etat": "Connectee",
                            "total": 0, "debit": 0.0, "rpm": None}
    gain = {c: g for c, g in zip(cles, [0.3, 2.0, 0.4, 2.5, 0.2])}
    rng = np.random.default_rng(0)
    phase_resp = 0.0
    t_prec = horloge()
    while mon.is_running:
        t = horloge()
        dt = t - t_prec
        t_prec = t
        tp = t - t0_protocole[0] if t0_protocole[0] else -1
        nom = phase_a(protocole, tp)[2] if tp >= 0 else "RESPIRE"
        phase_resp += 2 * np.pi * 0.25 * dt
        souffle = 0.0 if nom == "APNEE" else np.sin(phase_resp)
        with mon.verrou:
            for c in cles:
                r = -65 + gain[c] * 2 * souffle + rng.normal(0, 1.2)
                mon.historiques[c].append((time.time(), t, int(round(r))))
                mon.temps_buf[c].append(t)
                mon.rssi_buf[c].append(r)
                mon.infos[c]["total"] += 1
        time.sleep(0.025 / VITESSE)


# --------------------------------------------------------------------------------------
# PROGRAMME PRINCIPAL
# --------------------------------------------------------------------------------------
VITESSE = 1.0


def bip(frequence=880, duree_ms=250):
    def _b():
        try:
            import winsound
            winsound.Beep(frequence, duree_ms)
        except Exception:
            print("\a", end="", flush=True)
    threading.Thread(target=_b, daemon=True).start()


def main():
    global VITESSE
    ap = argparse.ArgumentParser(description="Moniteur guide : calibration + detection d'apnee")
    ap.add_argument("balises", nargs="*", help="ex. HJ2 HJ4 (defaut : toutes)")
    ap.add_argument("--test", default="guide")
    ap.add_argument("--apnees", type=int, default=4)
    ap.add_argument("--duree-test", type=float, default=240.0)
    ap.add_argument("--graine", type=int, default=None, help="pour rejouer le meme tirage")
    ap.add_argument("--ample", action="store_true",
                    help="pendant le test, consigne 'respire AMPLE' au lieu de 'normalement'")
    ap.add_argument("--simulation", action="store_true", help="essai sans balises, 10x plus vite")
    args = ap.parse_args()

    demandees = [a.upper() for a in args.balises]
    cibles = [b for b in mon.BALISES if not demandees or b["cle"].upper() in demandees]
    if not cibles:
        print("[ERREUR] Aucune balise connue.")
        sys.exit(1)

    graine = args.graine if args.graine is not None else int(time.time())
    protocole, debut_test, fin_test = construire_protocole(args.apnees, args.duree_test, graine)
    nom_test = args.test.replace(" ", "_") + ("_simu" if args.simulation else "")

    # Horloge : temps reel, ou acceleree en simulation
    VITESSE = 10.0 if args.simulation else 1.0
    t_reel0 = time.time()
    horloge = (lambda: (time.time() - t_reel0) * VITESSE) if args.simulation \
        else (lambda: time.time() - mon.t_debut)

    t0_protocole = [None]   # temps (horloge) du debut du protocole
    if args.simulation:
        th = threading.Thread(target=worker_simulation,
                              args=(cibles, protocole, horloge, t0_protocole), daemon=True)
    else:
        th = threading.Thread(target=mon.worker_bluetooth, args=(cibles,), daemon=True)
    th.start()

    # ---------------- Interface ----------------
    plt.style.use("dark_background")
    plt.ion()
    fig = plt.figure(figsize=(13, 8.5))
    fig.canvas.manager.set_window_title("Moniteur guide - detection d'apnee")
    ax_txt = fig.add_axes([0.02, 0.70, 0.96, 0.28]); ax_txt.axis("off")
    ax_amp = fig.add_axes([0.07, 0.30, 0.90, 0.36])
    ax_det = fig.add_axes([0.07, 0.08, 0.90, 0.16], sharex=ax_amp)
    txt_phase = ax_txt.text(0.5, 0.62, "Connexion aux balises...", ha="center", va="center",
                            fontsize=46, fontweight="bold", color="#cccccc")
    txt_info = ax_txt.text(0.5, 0.12, "", ha="center", va="center", fontsize=13,
                           color="#bbbbbb", family="monospace")
    ax_amp.set_ylabel("amplitude 6 s (dB)")
    ax_amp.set_title("Amplitude respiratoire par balise (trait epais = balises retenues)",
                     fontsize=11)
    ax_amp.grid(alpha=0.2)
    ax_det.set_ylabel("detecteur")
    ax_det.set_xlabel("temps depuis le debut du protocole (s)")
    ax_det.set_ylim(0, 3)
    ax_det.grid(alpha=0.2)
    lignes = {}
    for b in cibles:
        (lignes[b["cle"]],) = ax_amp.plot([], [], color=b["couleur"], lw=1, label=b["cle"])
    (ligne_score,) = ax_det.plot([], [], color="white", lw=2)
    ligne_seuil = ax_det.axhline(np.nan, color="#ff6b6b", ls="--", lw=1)
    ax_amp.legend(loc="upper left", ncol=5, fontsize=9)

    fermee = [False]
    fig.canvas.mpl_connect("close_event", lambda e: fermee.__setitem__(0, True))
    plt.show(block=False)

    # ---------------- Etat ----------------
    hist_amp = {b["cle"]: ([], []) for b in cibles}
    hist_score = ([], [])
    calib = None                 # dict une fois la calibration faite
    sous_seuil_depuis = None
    en_apnee = False
    detections = []              # (debut, fin) en temps protocole
    phase_prec = None
    t_dernier_calc = 0.0
    t_dernier_gui = 0.0

    def donnees(c):
        with mon.verrou:
            h = list(mon.historiques.get(c, []))
        if not h:
            return np.array([]), np.array([])
        a = np.array(h)
        return a[:, 1], a[:, 2]

    try:
        while not fermee[0]:
            maintenant = horloge()

            # Demarrage du protocole quand toutes les balises trouvees envoient des donnees
            if t0_protocole[0] is None:
                with mon.verrou:
                    actives = list(mon.cles_actives)
                    pretes = actives and all(len(mon.historiques.get(c, [])) > 40 for c in actives)
                if pretes:
                    t0_protocole[0] = maintenant
                    print(f"[GUIDE] {len(actives)} balise(s) : {', '.join(actives)}. "
                          f"Protocole demarre (graine {graine}).")
                else:
                    txt_info.set_text(mon.message_scan)
                    fig.canvas.flush_events()
                    time.sleep(0.05)
                    continue

            tp = maintenant - t0_protocole[0]
            a, z, nom, partie = phase_a(protocole, tp)

            if (a, nom) != phase_prec:
                phase_prec = (a, nom)
                bip(660 if nom == "APNEE" else 990)
                print(f"[GUIDE] {tp:6.1f} s  {nom} ({partie})")

            # Fin de calibration : choix des balises
            if calib is None and partie == "test":
                t0p_ = t0_protocole[0]
                fen_ap = [(t0p_ + a + 4, t0p_ + z - 1) for a, z, n_, p_ in protocole
                          if p_ == "calibration" and n_ == "APNEE"]
                fen_re = [(t0p_ + a + 4, t0p_ + z - 1) for a, z, n_, p_ in protocole
                          if p_ == "calibration" and n_ == "RESPIRE"]
                scores, niv = {}, {}
                for b in cibles:
                    c = b["cle"]
                    t_c, r_c = donnees(c)
                    if len(t_c) < 100:
                        continue
                    A_ap = np.concatenate([amplitude_serie(t_c, r_c, a, z) for a, z in fen_ap])
                    A_re = np.concatenate([amplitude_serie(t_c, r_c, a, z) for a, z in fen_re])
                    # mediane : un mouvement isole ne fausse plus la calibration
                    if len(A_ap) and len(A_re) and np.median(A_ap) > 0:
                        scores[c] = np.median(A_re) / np.median(A_ap)
                        niv[c] = (np.median(A_ap), np.median(A_re))
                ordre = sorted(scores, key=lambda c: -scores[c])
                retenues = [c for c in ordre if scores[c] >= SCORE_MIN][:MAX_BALISES]
                faible = not retenues
                if faible and ordre:
                    retenues = ordre[:1]
                # niveaux normalises par la respiration de calibration (respiration = 1)
                niveau_apnee = float(np.mean([niv[c][0] / niv[c][1] for c in retenues])) \
                    if retenues else 0.5
                seuil = float(np.sqrt(niveau_apnee * 1.0))
                calib = {"scores": scores, "niv": niv, "retenues": retenues,
                         "seuil": seuil, "faible": faible}
                print("[CALIBRATION] " + " | ".join(
                    f"{c}: {20 * np.log10(s):+.1f} dB" for c, s in scores.items()))
                print(f"[CALIBRATION] balises retenues : {', '.join(retenues) or 'aucune'}"
                      f"{'  (CALIBRATION FAIBLE)' if faible else ''} | seuil {seuil:.2f}")
                for c in retenues:
                    lignes[c].set_linewidth(2.8)
                ligne_seuil.set_ydata([seuil, seuil])

            # Calculs toutes les 0,5 s
            if maintenant - t_dernier_calc >= 0.5:
                t_dernier_calc = maintenant
                for b in cibles:
                    c = b["cle"]
                    t_c, r_c = donnees(c)
                    if len(t_c) > 100:
                        v = amplitude_glissante(t_c, r_c, t_c[-1])
                        if v is not None:
                            hist_amp[c][0].append(tp)
                            hist_amp[c][1].append(v)
                if calib and partie in ("test", "fin") and calib["retenues"]:
                    vals = []
                    for c in calib["retenues"]:
                        if hist_amp[c][1] and hist_amp[c][0][-1] >= tp - 1:
                            vals.append(hist_amp[c][1][-1] / calib["niv"][c][1])
                    if vals:
                        s = float(np.mean(vals))
                        hist_score[0].append(tp)
                        hist_score[1].append(s)
                        if s < calib["seuil"]:
                            if sous_seuil_depuis is None:
                                sous_seuil_depuis = tp
                            if not en_apnee and tp - sous_seuil_depuis >= MIN_DUREE_DETECTION:
                                en_apnee = True
                                detections.append([tp, None])
                                print(f"[DETECTEUR] {tp:6.1f} s  APNEE DETECTEE")
                        else:
                            sous_seuil_depuis = None
                            if en_apnee:
                                en_apnee = False
                                detections[-1][1] = tp
                                print(f"[DETECTEUR] {tp:6.1f} s  respiration reprise")

            # Fin du protocole
            if partie == "fin":
                if en_apnee:
                    detections[-1][1] = tp
                print("[GUIDE] Protocole termine.")
                break

            # Affichage (10 images/s)
            if maintenant - t_dernier_gui >= 0.1 * VITESSE:
                t_dernier_gui = maintenant
                reste = z - tp
                consigne = {"PREPARE-TOI": "assieds-toi, ne bouge plus",
                            "APNEE": "retiens ta respiration, detendu",
                            "RESPIRE": "respire normalement" if (partie == "test" and not args.ample)
                            else "respire AMPLE et regulier"}.get(nom, "")
                txt_phase.set_text(f"{nom}   {reste:4.0f} s")
                txt_phase.set_color(COULEURS_PHASE.get(nom, "white"))
                etat = ""
                if calib and partie == "test":
                    etat = ("   |   DETECTEUR : APNEE" if en_apnee else "   |   detecteur : respire")
                txt_info.set_text(f"{consigne}   |   {partie}   |   "
                                  f"{tp:5.0f} / {fin_test:.0f} s{etat}")
                for c, (xs, ys) in hist_amp.items():
                    lignes[c].set_data(xs, ys)
                ligne_score.set_data(*hist_score)
                ax_amp.set_xlim(0, fin_test + 2)
                ys_all = [v for _, ys in hist_amp.values() for v in ys[-600:]]
                if ys_all:
                    ax_amp.set_ylim(0, max(1.0, np.percentile(ys_all, 99) * 1.2))
                fig.canvas.draw_idle()
            fig.canvas.flush_events()
            time.sleep(0.02)
    except KeyboardInterrupt:
        print("\n[STOP] Arret demande.")
    finally:
        mon.is_running = False

    # ---------------- Bilan et sauvegarde ----------------
    vraies = [(a, z) for a, z, nom, partie in protocole if nom == "APNEE" and partie == "test"]
    dets = [(d[0], d[1] if d[1] is not None else d[0]) for d in detections]
    print("\n" + "=" * 70)
    print("BILAN DU DETECTEUR")
    print("=" * 70)
    if calib:
        print(f"Balises retenues : {', '.join(calib['retenues'])}"
              f"{'  (calibration faible : resultat peu fiable)' if calib['faible'] else ''}")
    touchees = set()
    for i, (a, z) in enumerate(vraies, 1):
        ok = [j for j, (da, dz) in enumerate(dets) if a <= da <= z + TOLERANCE_FIN]
        touchees.update(ok)
        if ok:
            retard = dets[ok[0]][0] - a
            print(f"  Apnee {i} ({a:5.0f}-{z:5.0f} s) : DETECTEE (retard {retard:+.1f} s)")
        else:
            print(f"  Apnee {i} ({a:5.0f}-{z:5.0f} s) : manquee")
    fausses = [d for j, d in enumerate(dets) if j not in touchees]
    for da, dz in fausses:
        print(f"  Fausse alarme : {da:5.0f}-{dz:5.0f} s")
    n_ok = sum(1 for a, z in vraies
               if any(a <= da <= z + TOLERANCE_FIN for da, dz in dets))
    print(f"\nSCORE : {n_ok}/{len(vraies)} apnees detectees, {len(fausses)} fausse(s) alarme(s)")
    print("=" * 70)

    prefixe = f"{time.strftime('%Y-%m-%d')}_{nom_test}_{time.strftime('%Hh%M')}"
    t0p = t0_protocole[0] or 0.0
    for b in cibles:
        c = b["cle"]
        with mon.verrou:
            h = list(mon.historiques.get(c, []))
        if h:
            pd.DataFrame(h, columns=["Timestamp", "Temps_s", "RSSI"]).to_csv(
                f"{prefixe}_{c.lower()}.csv", index=False)
            print(f"  -> {prefixe}_{c.lower()}.csv ({len(h)} echantillons)")
    pd.DataFrame([(a + t0p, z + t0p, a, z) for a, z in dets],
                 columns=["Debut_Temps_s", "Fin_Temps_s", "Debut_protocole_s", "Fin_protocole_s"]
                 ).to_csv(f"{prefixe}_detections.csv", index=False)
    if calib:
        pd.DataFrame([(c, s, 20 * np.log10(s), c in calib["retenues"], calib["seuil"])
                      for c, s in calib["scores"].items()],
                     columns=["Balise", "Score", "Score_dB", "Retenue", "Seuil"]
                     ).to_csv(f"{prefixe}_calibration.csv", index=False)
    pd.DataFrame([(a + t0p, min(z, fin_test) + t0p, a, min(z, fin_test), nom, partie)
                  for a, z, nom, partie in protocole],
                 columns=["Debut_Temps_s", "Fin_Temps_s", "Debut_protocole_s",
                          "Fin_protocole_s", "Phase", "Partie"]
                 ).to_csv(f"{prefixe}_protocole.csv", index=False)
    print(f"  -> {prefixe}_detections.csv, _calibration.csv, _protocole.csv")
    print("  (Temps_s = meme horloge que les CSV des balises)")


if __name__ == "__main__":
    main()