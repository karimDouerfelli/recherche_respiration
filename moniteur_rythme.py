"""
========================================================================================
MONITEUR GUIDE - RESPIRATION RYTHMEE (le programme dit INSPIRE / EXPIRE)
========================================================================================
Le programme te dit exactement quand inspirer et quand expirer, a 4 rythmes differents.
Tu ne touches a rien.

  PREPARE-TOI 15 s, puis 4 blocs de 50 s dans un ordre tire au hasard :
     6 resp/min  (5 s inspire, 5 s expire)   - tres lent
    10 resp/min  (3 s / 3 s)
    15 resp/min  (2 s / 2 s)
    20 resp/min  (1,5 s / 1,5 s)              - rapide
  Entre deux blocs : LIBRE 10 s (respire comme tu veux, ne bouge pas).

A l'ecran : INSPIRE (bleu) ou EXPIRE (orange), en gros, avec une barre qui se remplit.
Bip aigu = debut d'inspiration, bip grave = debut d'expiration.
Respire AMPLE (poitrine et ventre bien gonfles), en suivant la barre.

Fichiers ecrits :
  _hj180.csv ... _hj5.csv   RSSI brut
  _protocole.csv            chaque inspiration / expiration avec son rythme

Usage (meme dossier que moniteur_5_balises.py et moniteur_guide.py) :
    python moniteur_rythme.py --test rythme1
    python moniteur_rythme.py --test rythme1 --sans-bip      (barre seule)
    python moniteur_rythme.py --test aveugle1 --aveugle      (3 rythmes secrets 5-12/min)
    python moniteur_rythme.py --test complet1 --complet      (4 rythmes secrets + 3 apnees secretes)
    python moniteur_rythme.py --test unoq1 --consignes-seules  (le UNO Q enregistre)
    python moniteur_rythme.py --simulation                   (essai sans balises)
========================================================================================
"""

import argparse
import random
import sys
import threading
import time

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import pandas as pd

import moniteur_5_balises as mon
import moniteur_guide as guide

RYTHMES = [6, 10, 15, 20]          # respirations par minute
DUREE_BLOC = 60.0
DUREE_LIBRE = 10.0
COULEURS = {"APNEE": "#e8590c", "PREPARE-TOI": "#888888", "LIBRE": "#2f9e44", "INSPIRE": "#4dabf7",
            "EXPIRE": "#ff922b", "FIN": "#888888"}


def construire_protocole(graine, aveugle=False, complet=False):
    rng = random.Random(graine)
    if complet:
        # 4 rythmes secrets entre 5 et 12 resp/min (ecart >= 1,5), 3 apnees entre les blocs
        while True:
            ordre = [round(rng.uniform(5, 12) * 2) / 2 for _ in range(4)]
            s_ = sorted(ordre)
            if all(s_[i + 1] - s_[i] >= 1.5 for i in range(3)):
                break
    elif aveugle:
        # 3 rythmes au hasard entre 5 et 12 resp/min, au moins 2 resp/min d'ecart
        while True:
            ordre = [round(rng.uniform(5, 12) * 2) / 2 for _ in range(3)]
            s_ = sorted(ordre)
            if all(s_[i + 1] - s_[i] >= 2 for i in range(2)):
                break
    else:
        ordre = RYTHMES[:]
        rng.shuffle(ordre)
    # Liste des segments (nom, duree, rythme), puis apnees inserees a des moments au hasard
    seg = []
    for i, r in enumerate(ordre):
        if i > 0:
            seg.append(("LIBRE", DUREE_LIBRE, 0))
        demi = 60.0 / r / 2
        n_cycles = int((45.0 if complet else DUREE_BLOC) // (2 * demi))
        for _ in range(n_cycles):
            seg.append(("INSPIRE", demi, r))
            seg.append(("EXPIRE", demi, r))
    if complet:
        # 3 apnees, chacune apres une expiration choisie au hasard, a >= 25 s l'une de l'autre
        # et pas pendant les 15 premieres secondes
        t_fin_exp, tt = [], 15.0
        for k, (n, d, r) in enumerate(seg):
            tt += d
            if n == "EXPIRE" and tt > 30:
                t_fin_exp.append((k, tt))
        for _ in range(1000):
            choix = sorted(rng.sample(t_fin_exp, 3), key=lambda x: x[1])
            if all(choix[i + 1][1] - choix[i][1] >= 25 for i in range(2)):
                break
        for k, _ in sorted(choix, key=lambda x: -x[0]):
            seg.insert(k + 1, ("APNEE", rng.uniform(12, 18), 0))
    p, t = [(0.0, 15.0, "PREPARE-TOI", 0)], 15.0
    for n, d, r in seg:
        p.append((t, t + d, n, r)); t += d
    p.append((t, t + 8, "LIBRE", 0)); t += 8
    p.append((t, t + 3600, "FIN", 0))
    return p, t, ordre


def phase_a(p, t):
    for a, z, nom, r in p:
        if a <= t < z:
            return a, z, nom, r
    return p[-1]


def main():
    ap = argparse.ArgumentParser(description="Respiration rythmee guidee")
    ap.add_argument("balises", nargs="*")
    ap.add_argument("--test", default="rythme")
    ap.add_argument("--graine", type=int, default=None)
    ap.add_argument("--sans-bip", action="store_true")
    ap.add_argument("--aveugle", action="store_true",
                    help="3 rythmes secrets entre 5 et 12 resp/min, non affiches")
    ap.add_argument("--complet", action="store_true",
                    help="aveugle complet : 4 rythmes secrets + 3 apnees a des moments secrets")
    ap.add_argument("--consignes-seules", action="store_true",
                    help="affiche seulement les consignes (pas de Bluetooth) : un autre appareil "
                         "(ex. UNO Q) enregistre les balises")
    ap.add_argument("--simulation", action="store_true")
    args = ap.parse_args()
    if args.complet:
        args.aveugle = True

    demandees = [a.upper() for a in args.balises]
    cibles = [b for b in mon.BALISES if not demandees or b["cle"].upper() in demandees]
    if not cibles:
        print("[ERREUR] Aucune balise connue.")
        sys.exit(1)
    graine = args.graine if args.graine is not None else int(time.time())
    protocole, fin, ordre = construire_protocole(graine, args.aveugle, args.complet)
    secret = args.aveugle
    nom_test = args.test.replace(" ", "_") + ("_simu" if args.simulation else "")

    vitesse = 10.0 if args.simulation else 1.0
    guide.VITESSE = vitesse
    t_reel0 = time.time()
    horloge = (lambda: (time.time() - t_reel0) * vitesse) if args.simulation \
        else (lambda: time.time() - mon.t_debut)
    t0 = [None]
    proto_simu = [(a, z, "APNEE" if n == "PREPARE-TOI" else n, "x") for a, z, n, r in protocole]
    t0_abs = [None]
    if args.consignes_seules:
        th = None
    elif args.simulation:
        th = threading.Thread(target=guide.worker_simulation,
                              args=(cibles, proto_simu, horloge, t0), daemon=True)
    else:
        th = threading.Thread(target=mon.worker_bluetooth, args=(cibles,), daemon=True)
    if th:
        th.start()

    plt.style.use("dark_background")
    plt.ion()
    fig = plt.figure(figsize=(11, 6))
    fig.canvas.manager.set_window_title("Respiration rythmee")
    ax = fig.add_axes([0, 0, 1, 1]); ax.axis("off"); ax.set_xlim(0, 1); ax.set_ylim(0, 1)
    txt = ax.text(0.5, 0.68, "Connexion aux balises...", ha="center", va="center",
                  fontsize=64, fontweight="bold", color="#cccccc")
    ax.add_patch(Rectangle((0.1, 0.38), 0.8, 0.08, fill=False, ec="#666666", lw=2))
    barre = Rectangle((0.1, 0.38), 0.0, 0.08, color="#4dabf7")
    ax.add_patch(barre)
    sous = ax.text(0.5, 0.2, "", ha="center", va="center", fontsize=16, color="#bbbbbb")
    fermee = [False]
    fig.canvas.mpl_connect("close_event", lambda e: fermee.__setitem__(0, True))
    plt.show(block=False)

    prec = None
    try:
        while not fermee[0]:
            m = horloge()
            if t0[0] is None and args.consignes_seules:
                t0[0] = m
                t0_abs[0] = time.time()
                print(f"[GUIDE] Consignes seules (pas de Bluetooth). Demarre (graine {graine}).")
            if t0[0] is None:
                with mon.verrou:
                    act = list(mon.cles_actives)
                    pret = act and all(len(mon.historiques.get(c, [])) > 40 for c in act)
                if pret:
                    t0[0] = m
                    t0_abs[0] = time.time()
                    print(f"[GUIDE] {len(act)} balise(s) : {', '.join(act)}. "
                          + ("Rythmes secrets (mode aveugle)." if secret else f"Ordre des rythmes : {ordre} (graine {graine})."))
                else:
                    sous.set_text(mon.message_scan)
                    fig.canvas.flush_events(); time.sleep(0.05)
                    continue
            tp = m - t0[0]
            a, z, nom, r = phase_a(protocole, tp)
            if (a, nom) != prec:
                if not args.sans_bip and nom in ("INSPIRE", "EXPIRE"):
                    guide.bip(1100 if nom == "INSPIRE" else 500, 120)
                elif nom == "APNEE":
                    guide.bip(700, 400)
                if prec is None or prec[2] != r:
                    print(f"[GUIDE] {tp:6.1f} s  " + (("nouveau rythme" if secret else f"rythme {r} resp/min") if r else nom))
                prec = (a, nom, r)
            if nom == "FIN":
                print("[GUIDE] Termine.")
                break
            frac = min(max((tp - a) / (z - a), 0), 1)
            if nom == "INSPIRE":
                barre.set_width(0.8 * frac)
            elif nom == "EXPIRE":
                barre.set_width(0.8 * (1 - frac))
            else:
                barre.set_width(0)
            barre.set_color(COULEURS.get(nom, "white"))
            txt.set_text(nom if nom in ("INSPIRE", "EXPIRE") else f"{nom}   {z - tp:3.0f} s")
            txt.set_color(COULEURS.get(nom, "white"))
            info = (("suis la barre - respire AMPLE" if secret else f"rythme {r} resp/min - respire AMPLE") if r else
                ("retiens ta respiration, detendu" if nom == "APNEE" else
                     "respire comme tu veux, ne bouge pas" if nom == "LIBRE" else "assieds-toi, ne bouge plus"))
            sous.set_text(f"{info}      ({tp:4.0f} / {fin:.0f} s)")
            fig.canvas.draw_idle(); fig.canvas.flush_events()
            time.sleep(0.03)
    except KeyboardInterrupt:
        print("\n[STOP]")
    finally:
        mon.is_running = False

    prefixe = f"{time.strftime('%Y-%m-%d')}_{nom_test}_{time.strftime('%Hh%M')}"
    if secret:
        print("  (mode aveugle : n'envoie PAS le fichier _protocole.csv en premier)")
    t0p = t0[0] or 0.0
    for b in cibles:
        c = b["cle"]
        with mon.verrou:
            h = list(mon.historiques.get(c, []))
        if h:
            pd.DataFrame(h, columns=["Timestamp", "Temps_s", "RSSI"]).to_csv(
                f"{prefixe}_{c.lower()}.csv", index=False)
            print(f"  -> {prefixe}_{c.lower()}.csv ({len(h)} echantillons)")
    ta = t0_abs[0] or 0.0
    pd.DataFrame([(a + t0p, min(z, fin) + t0p, a, min(z, fin), n, r,
                   a + ta, min(z, fin) + ta)
                  for a, z, n, r in protocole],
                 columns=["Debut_Temps_s", "Fin_Temps_s", "Debut_protocole_s",
                          "Fin_protocole_s", "Phase", "Rythme_rpm",
                          "Debut_Timestamp", "Fin_Timestamp"]
                 ).to_csv(f"{prefixe}_protocole.csv", index=False)
    print(f"  -> {prefixe}_protocole.csv")


if __name__ == "__main__":
    main()
