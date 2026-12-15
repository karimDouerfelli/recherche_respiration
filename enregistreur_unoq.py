"""
========================================================================================
ENREGISTREUR SANS ECRAN (pour l'Arduino UNO Q, ou tout Linux) - 5 balises
========================================================================================
Se connecte aux balises comme moniteur_5_balises.py, mais sans fenetre :
affiche un bilan toutes les 5 s dans le terminal (debit, RSSI, paquets) et ecrit les CSV.

Les CSV ont la colonne Timestamp (heure absolue) : on peut les aligner apres coup avec
le _protocole.csv ecrit par le PC (moniteur_rythme.py --consignes-seules).
Les deux horloges doivent etre a l'heure (sur le UNO Q : timedatectl doit dire
"System clock synchronized: yes").

Usage (dans le meme dossier que moniteur_5_balises.py) :
    python3 enregistreur_unoq.py --test unoq_table --duree 120
    python3 enregistreur_unoq.py HJ180 HJ3 --test essai --duree 300
    Ctrl+C pour arreter avant la fin (les fichiers sont quand meme ecrits).
========================================================================================
"""

import os
os.environ.setdefault("MPLBACKEND", "Agg")   # pas d'ecran

import argparse
import sys
import threading
import time

import numpy as np
import pandas as pd

import moniteur_5_balises as mon


def main():
    ap = argparse.ArgumentParser(description="Enregistreur BLE sans ecran")
    ap.add_argument("balises", nargs="*", help="ex. HJ180 HJ2 (defaut : toutes)")
    ap.add_argument("--test", default="unoq")
    ap.add_argument("--duree", type=float, default=0,
                    help="secondes d'enregistrement a partir du 1er echantillon (0 = Ctrl+C)")
    args = ap.parse_args()

    demandees = [a.upper() for a in args.balises]
    cibles = [b for b in mon.BALISES if not demandees or b["cle"].upper() in demandees]
    if not cibles:
        print("[ERREUR] Aucune balise connue.")
        sys.exit(1)

    th = threading.Thread(target=mon.worker_bluetooth, args=(cibles,), daemon=True)
    th.start()
    print(f"[UNOQ] Recherche de {', '.join(b['cle'] for b in cibles)}...")

    t_premier = None
    dernier_bilan = time.time()
    compte_prec = {}
    try:
        while True:
            time.sleep(0.5)
            with mon.verrou:
                h = {c: list(mon.historiques.get(c, [])) for c in mon.cles_actives}
            n_total = sum(len(v) for v in h.values())
            if t_premier is None and n_total > 0:
                t_premier = time.time()
                print("[UNOQ] Premiers echantillons recus, enregistrement en cours.")
            if time.time() - dernier_bilan >= 5:
                dernier_bilan = time.time()
                lignes = []
                for c, v in sorted(h.items()):
                    n = len(v)
                    debit = (n - compte_prec.get(c, 0)) / 5.0
                    compte_prec[c] = n
                    rssi = v[-1][2] if v else None
                    lignes.append(f"{c}: {debit:4.1f} Hz, {rssi} dBm")
                ecoule = time.time() - t_premier if t_premier else 0
                print(f"[{ecoule:6.0f} s] " + " | ".join(lignes) if lignes else mon.message_scan)
            if args.duree and t_premier and time.time() - t_premier >= args.duree:
                print("[UNOQ] Duree atteinte.")
                break
    except KeyboardInterrupt:
        print("\n[UNOQ] Arret demande.")
    finally:
        mon.is_running = False

    prefixe = f"{time.strftime('%Y-%m-%d')}_{args.test}_{time.strftime('%Hh%M')}"
    for b in cibles:
        c = b["cle"]
        with mon.verrou:
            v = list(mon.historiques.get(c, []))
        if not v:
            print(f"  {c} : aucune donnee")
            continue
        df = pd.DataFrame(v, columns=["Timestamp", "Temps_s", "RSSI"])
        df.to_csv(f"{prefixe}_{c.lower()}.csv", index=False)
        dt = np.diff(df.Temps_s.values)
        trous = int((dt > 0.5).sum())
        duree = df.Temps_s.iloc[-1] - df.Temps_s.iloc[0]
        print(f"  -> {prefixe}_{c.lower()}.csv : {len(df)} echantillons, "
              f"{len(df) / max(duree, 1e-9):.1f} Hz moyen, mediane {df.RSSI.median():.0f} dBm, "
              f"{trous} coupure(s) > 0,5 s")


if __name__ == "__main__":
    main()
