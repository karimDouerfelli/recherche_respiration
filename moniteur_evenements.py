"""
========================================================================================
MONITEUR GUIDE - EVENEMENTS (toux, parole, rire, deglutition)
========================================================================================
Le programme te dit quoi faire et quand. Tu ne touches a rien : ta main ne bouge pas.

  PREPARE-TOI 15 s, puis 12 evenements dans un ordre tire au hasard :
     TOUSSE  x3   (une toux franche)
     PARLE   x3   (compte a voix haute de 1 a 10, environ 5 s)
     RIS     x3   (un rire de 2-3 s)
     AVALE   x3   (avale ta salive)
  Entre deux evenements : CALME, 10 a 16 s, respiration normale, sans bouger.

Un bip annonce chaque evenement. Fichiers ecrits (meme format que les autres) :
  _hj180.csv ... _hj5.csv   RSSI brut
  _protocole.csv            les vrais moments de chaque evenement

Usage (meme dossier que moniteur_5_balises.py et moniteur_guide.py) :
    python moniteur_evenements.py --test evenements1
    python moniteur_evenements.py --simulation     -> essai sans balises, 10x plus vite
========================================================================================
"""

import argparse
import random
import sys
import threading
import time

import matplotlib.pyplot as plt
import pandas as pd

import moniteur_5_balises as mon
import moniteur_guide as guide

DUREES = {"TOUSSE": 3.0, "PARLE": 6.0, "RIS": 4.0, "AVALE": 3.0}
CONSIGNES = {"PREPARE-TOI": "assieds-toi, ne bouge plus",
             "CALME": "respire normalement, ne bouge pas",
             "TOUSSE": "une toux franche",
             "PARLE": "compte a voix haute de 1 a 10",
             "RIS": "ris 2-3 secondes",
             "AVALE": "avale ta salive",
             "FIN": "termine"}
COULEURS = {"PREPARE-TOI": "#888888", "CALME": "#2f9e44", "TOUSSE": "#e8590c",
            "PARLE": "#4dabf7", "RIS": "#f783ac", "AVALE": "#ffd43b", "FIN": "#888888"}


def construire_protocole(graine, repetitions=3):
    rng = random.Random(graine)
    ev = [n for n in DUREES for _ in range(repetitions)]
    rng.shuffle(ev)
    p, t = [(0.0, 15.0, "PREPARE-TOI", "prep")], 15.0
    for n in ev:
        calme = rng.uniform(10, 16)
        p.append((t, t + calme, "CALME", "test")); t += calme
        p.append((t, t + DUREES[n], n, "evenement")); t += DUREES[n]
    p.append((t, t + 12, "CALME", "test")); t += 12
    p.append((t, t + 3600, "FIN", "fin"))
    return p, t


def main():
    ap = argparse.ArgumentParser(description="Evenements guides : toux, parole, rire, deglutition")
    ap.add_argument("balises", nargs="*")
    ap.add_argument("--test", default="evenements")
    ap.add_argument("--graine", type=int, default=None)
    ap.add_argument("--simulation", action="store_true")
    args = ap.parse_args()

    demandees = [a.upper() for a in args.balises]
    cibles = [b for b in mon.BALISES if not demandees or b["cle"].upper() in demandees]
    if not cibles:
        print("[ERREUR] Aucune balise connue.")
        sys.exit(1)
    graine = args.graine if args.graine is not None else int(time.time())
    protocole, fin = construire_protocole(graine)
    nom_test = args.test.replace(" ", "_") + ("_simu" if args.simulation else "")

    vitesse = 10.0 if args.simulation else 1.0
    guide.VITESSE = vitesse
    t_reel0 = time.time()
    horloge = (lambda: (time.time() - t_reel0) * vitesse) if args.simulation \
        else (lambda: time.time() - mon.t_debut)
    t0 = [None]
    if args.simulation:
        th = threading.Thread(target=guide.worker_simulation,
                              args=(cibles, protocole, horloge, t0), daemon=True)
    else:
        th = threading.Thread(target=mon.worker_bluetooth, args=(cibles,), daemon=True)
    th.start()

    plt.style.use("dark_background")
    plt.ion()
    fig = plt.figure(figsize=(11, 5))
    fig.canvas.manager.set_window_title("Evenements guides")
    ax = fig.add_axes([0, 0, 1, 1]); ax.axis("off")
    txt = ax.text(0.5, 0.62, "Connexion aux balises...", ha="center", va="center",
                  fontsize=60, fontweight="bold", color="#cccccc")
    sous = ax.text(0.5, 0.25, "", ha="center", va="center", fontsize=16, color="#bbbbbb")
    fermee = [False]
    fig.canvas.mpl_connect("close_event", lambda e: fermee.__setitem__(0, True))
    plt.show(block=False)

    prec = None
    try:
        while not fermee[0]:
            m = horloge()
            if t0[0] is None:
                with mon.verrou:
                    act = list(mon.cles_actives)
                    pret = act and all(len(mon.historiques.get(c, [])) > 40 for c in act)
                if pret:
                    t0[0] = m
                    print(f"[GUIDE] {len(act)} balise(s) : {', '.join(act)}. Debut (graine {graine}).")
                else:
                    sous.set_text(mon.message_scan)
                    fig.canvas.flush_events(); time.sleep(0.05)
                    continue
            tp = m - t0[0]
            a, z, nom, partie = guide.phase_a(protocole, tp)
            if (a, nom) != prec:
                prec = (a, nom)
                if partie == "evenement":
                    guide.bip(1200, 300)
                print(f"[GUIDE] {tp:6.1f} s  {nom}")
            if partie == "fin":
                print("[GUIDE] Termine.")
                break
            txt.set_text(f"{nom}" + (f"   {z - tp:3.0f} s" if partie != "evenement" else ""))
            txt.set_color(COULEURS.get(nom, "white"))
            sous.set_text(f"{CONSIGNES.get(nom, '')}      ({tp:4.0f} / {fin:.0f} s)")
            fig.canvas.draw_idle(); fig.canvas.flush_events()
            time.sleep(0.05)
    except KeyboardInterrupt:
        print("\n[STOP]")
    finally:
        mon.is_running = False

    prefixe = f"{time.strftime('%Y-%m-%d')}_{nom_test}_{time.strftime('%Hh%M')}"
    t0p = t0[0] or 0.0
    for b in cibles:
        c = b["cle"]
        with mon.verrou:
            h = list(mon.historiques.get(c, []))
        if h:
            pd.DataFrame(h, columns=["Timestamp", "Temps_s", "RSSI"]).to_csv(
                f"{prefixe}_{c.lower()}.csv", index=False)
            print(f"  -> {prefixe}_{c.lower()}.csv ({len(h)} echantillons)")
    pd.DataFrame([(a + t0p, min(z, fin) + t0p, a, min(z, fin), n, p)
                  for a, z, n, p in protocole],
                 columns=["Debut_Temps_s", "Fin_Temps_s", "Debut_protocole_s",
                          "Fin_protocole_s", "Phase", "Partie"]
                 ).to_csv(f"{prefixe}_protocole.csv", index=False)
    print(f"  -> {prefixe}_protocole.csv")


if __name__ == "__main__":
    main()
