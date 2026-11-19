"""
========================================================================================
ACQUISITION SIMULTANEE DE CINQ MODULES RESPIRATOIRES NORDIC (HJ180, HJ2, HJ3, HJ4, HJ5)
========================================================================================
Ce script :
  1. Detecte et connecte SIMULTANEMENT jusqu'a 5 balises Bluetooth nRF52811
  2. Recoit les flux de notifications RSSI a 40 Hz de maniere concurrente (asyncio)
  3. Affiche en console un tableau rafraichi en direct (debit, RSSI, etat par voie)
  4. Synchronise et interpole les signaux sur une base de temps commune
  5. Sauvegarde les donnees sous forme de fichiers CSV prets pour l'analyse

Usage :
    python acquisition_5_balises.py              -> duree par defaut (60 s)
    python acquisition_5_balises.py 120          -> 120 secondes
    python acquisition_5_balises.py 0            -> infini jusqu'a Ctrl+C
    python acquisition_5_balises.py 60 HJ3 HJ4   -> uniquement HJ3 et HJ4
========================================================================================
"""

import asyncio
import os
import signal
import struct
import sys
import time
from bleak import BleakClient, BleakScanner
import numpy as np
import pandas as pd

# --------------------------------------------------------------------------------------
# CONFIGURATION
# --------------------------------------------------------------------------------------
UUID_CHARACTERISTIC = "00002a37-0000-1000-8000-00805f9b34fb"  # Heart Rate / Respiration

# Les 5 voies, dans l'ordre. Ajoutez simplement une ligne pour une 6e balise.
# 'adresse' est facultative : elle accelere et securise l'identification.
BALISES = [
    {"cle": "HJ180", "nom_ble": "HJ180_Respiration", "adresse": "DF:A8:C6:67:83:DF"},
    {"cle": "HJ2",   "nom_ble": "HJ2_Respiration",   "adresse": "F9:5A:51:2D:0D:C8"},
    {"cle": "HJ3",   "nom_ble": "HJ3_Respiration",   "adresse": None},
    {"cle": "HJ4",   "nom_ble": "HJ4_Respiration",   "adresse": "E4:21:61:62:8E:BA"},
    {"cle": "HJ5",   "nom_ble": "HJ5_Respiration",   "adresse": None},
]

DUREE_ENREGISTREMENT_DEFAUT = 60.0   # secondes (0 = infini jusqu'a Ctrl+C)
FS_CIBLE = 40.0                      # Hz, frequence nominale de chaque balise

ATTENTE_MAX_SECONDES = 45.0          # temps max d'attente des balises avant de demarrer
MIN_BALISES = 1                      # nombre minimum de balises pour demarrer
MODE_STRICT = False                  # True = attendre OBLIGATOIREMENT toutes les balises
DELAI_ENTRE_CONNEXIONS = 1.2         # etalement des connexions BLE, en secondes
CANAL_REFERENCE = None               # cle de la voie de reference (None = 1re connectee)

# Buffers de donnees en memoire : une liste de (timestamp, rssi) par voie
donnees = {b["cle"]: [] for b in BALISES}
etats = {b["cle"]: "Non detectee" for b in BALISES}

arret_demande = False


def _gestion_ctrl_c(signum, frame):
    global arret_demande
    arret_demande = True


# --------------------------------------------------------------------------------------
# DECOUVERTE DES BALISES
# --------------------------------------------------------------------------------------
def _identifier(nom, adresse, cibles, deja_pris):
    """Retourne la cle de balise correspondant a cet appareil, ou None."""
    nom_l = (nom or "").lower()
    adresse_u = (adresse or "").upper()

    for b in cibles:
        if b["cle"] in deja_pris:
            continue
        # 1. Correspondance par adresse MAC connue (la plus fiable)
        if b["adresse"] and adresse_u == b["adresse"].upper():
            return b["cle"]
    for b in cibles:
        if b["cle"] in deja_pris:
            continue
        # 2. Correspondance par nom Bluetooth complet
        if nom_l == b["nom_ble"].lower():
            return b["cle"]
    for b in cibles:
        if b["cle"] in deja_pris:
            continue
        # 3. Correspondance partielle ("HJ4" dans "HJ4_Respiration_v2")
        if b["cle"].lower() in nom_l:
            return b["cle"]
    return None


async def scanner_balises(cibles):
    print("\n" + "=" * 78)
    print(f"[SCAN] Recherche des {len(cibles)} balises : {', '.join(b['cle'] for b in cibles)}")
    print(f"       Attente max {ATTENTE_MAX_SECONDES:.0f}s"
          f"{' (MODE STRICT : attente illimitee)' if MODE_STRICT else ''}")
    print("=" * 78)

    trouvees = {}   # cle -> (device, nom_ble, rssi)
    t0 = time.time()

    while True:
        try:
            vus = await BleakScanner.discover(timeout=3.5, return_adv=True)
        except Exception as e:
            print(f"  [SCAN] Erreur temporaire : {e}")
            await asyncio.sleep(1.0)
            vus = {}

        # Tri par signal decroissant : en cas d'ambiguite, la plus proche gagne
        candidats = sorted(vus.values(), key=lambda t: -t[1].rssi)
        for dev, adv in candidats:
            nom = adv.local_name or dev.name or ""
            cle = _identifier(nom, dev.address, cibles, trouvees)
            if cle and cle not in trouvees:
                trouvees[cle] = (dev, nom or f"{cle}_Respiration", adv.rssi)
                etats[cle] = "Detectee"
                print(f"  --> [TROUVEE] {cle:<6} : {nom or '(sans nom)':<22} "
                      f"[{dev.address}]  {adv.rssi} dBm")

        manquantes = [b["cle"] for b in cibles if b["cle"] not in trouvees]
        if not manquantes:
            break

        ecoule = time.time() - t0
        if arret_demande:
            print("\n  [STOP] Scan interrompu par l'utilisateur.")
            break
        if not MODE_STRICT and ecoule >= ATTENTE_MAX_SECONDES:
            if len(trouvees) >= MIN_BALISES:
                print(f"\n  [INFO] Delai de {ATTENTE_MAX_SECONDES:.0f}s atteint. "
                      f"Balises absentes : {', '.join(manquantes)}")
                print(f"  [INFO] Demarrage avec {len(trouvees)} balise(s).")
                break
            print(f"\n  [ERREUR] Delai atteint, aucune balise suffisante "
                  f"({len(trouvees)}/{MIN_BALISES} minimum).")
            break

        print(f"  En attente ({ecoule:.0f}s) : manquantes -> {', '.join(manquantes)}")
        await asyncio.sleep(1.0)

    if trouvees:
        print("\n" + "=" * 78)
        print(f"[PRET] {len(trouvees)} balise(s) sur {len(cibles)} en ligne :")
        for b in cibles:
            if b["cle"] in trouvees:
                dev, nom, rssi = trouvees[b["cle"]]
                print(f"   * {b['cle']:<6} {nom:<22} [{dev.address}]  {rssi} dBm")
            else:
                print(f"   * {b['cle']:<6} {'ABSENTE':<22} (voie ignoree)")
        print("=" * 78)

    return trouvees


# --------------------------------------------------------------------------------------
# ACQUISITION CONCURRENTE, UNE TACHE PAR BALISE
# --------------------------------------------------------------------------------------
async def acquerir_module(cle, device, nom_balise, stop_event, index):
    buffer_cible = donnees[cle]
    paquets_invalides = [0]

    def notification_cb(sender, data):
        if len(data) != 4:
            paquets_invalides[0] += 1
            return
        rssi = struct.unpack("<i", data)[0]
        buffer_cible.append((time.time(), rssi))

    # Etalement des connexions : le pile BLE de Windows supporte mal 5 connexions
    # lancees exactement en meme temps.
    await asyncio.sleep(index * DELAI_ENTRE_CONNEXIONS)

    tentative = 0
    while not stop_event.is_set():
        tentative += 1
        try:
            etats[cle] = "Connexion..."
            async with BleakClient(device, timeout=15.0) as client:
                etats[cle] = "Connectee"
                await client.start_notify(UUID_CHARACTERISTIC, notification_cb)

                while not stop_event.is_set() and client.is_connected:
                    await asyncio.sleep(0.05)

                try:
                    await client.stop_notify(UUID_CHARACTERISTIC)
                except Exception:
                    pass

            if stop_event.is_set():
                etats[cle] = "Terminee"
                if paquets_invalides[0]:
                    print(f"\n[NOTE] {cle} : {paquets_invalides[0]} paquet(s) de taille "
                          f"inattendue ignore(s).")
                return
            etats[cle] = "Perdue"
        except Exception as e:
            if stop_event.is_set():
                etats[cle] = "Terminee"
                return
            etats[cle] = f"Erreur ({type(e).__name__})"
            await asyncio.sleep(1.5)


# --------------------------------------------------------------------------------------
# MONITEUR CONSOLE : TABLEAU RAFRAICHI SUR PLACE
# --------------------------------------------------------------------------------------
def _activer_ansi():
    if os.name == "nt":
        os.system("")   # active les sequences ANSI sur Windows 10 et superieur


async def moniteur_console(cles_actives, noms, stop_event, duree_max, t_debut):
    global arret_demande
    _activer_ansi()

    compteurs_precedents = {c: 0 for c in cles_actives}
    t_precedent = time.time()
    debits = {c: 0.0 for c in cles_actives}
    premiere_fois = True
    nb_lignes = len(cles_actives) + 4

    while not stop_event.is_set():
        await asyncio.sleep(0.25)

        if arret_demande:
            print("\n\n[STOP] Arret demande par l'utilisateur (Ctrl+C).")
            stop_event.set()
            break

        t_now = time.time()
        t_rel = t_now - t_debut

        # Debits instantanes, recalcules une fois par seconde
        if t_now - t_precedent >= 1.0:
            dt = t_now - t_precedent
            for c in cles_actives:
                n = len(donnees[c])
                debits[c] = (n - compteurs_precedents[c]) / dt
                compteurs_precedents[c] = n
            t_precedent = t_now

        if not premiere_fois:
            print(f"\033[{nb_lignes}A", end="")
        premiere_fois = False

        limite = f" / {duree_max:.0f}s" if duree_max > 0 else " (illimite)"
        print(f"\033[2K  TEMPS : {t_rel:6.1f}s{limite}"
              f"     Ctrl+C pour arreter et sauvegarder")
        print("\033[2K  " + "-" * 74)
        print(f"\033[2K  {'VOIE':<7}{'RSSI':>10}{'DEBIT':>11}{'ECHANT.':>10}"
              f"{'ECART REF':>11}   {'ETAT':<16}")
        print("\033[2K  " + "-" * 74)

        ref = cles_actives[0]
        rssi_ref = donnees[ref][-1][1] if donnees[ref] else None

        for c in cles_actives:
            buf = donnees[c]
            if buf:
                rssi = buf[-1][1]
                rssi_str = f"{rssi:>6d} dBm"
                if rssi_ref is not None and c != ref:
                    ecart_str = f"{rssi - rssi_ref:+6d} dB"
                else:
                    ecart_str = "   (ref)" if c == ref else "       -"
            else:
                rssi_str = "    --- dBm"
                ecart_str = "       -"
            print(f"\033[2K  {c:<7}{rssi_str:>10}{debits[c]:>8.1f} Hz"
                  f"{len(buf):>10}{ecart_str:>11}   {etats[c]:<16}")

        if duree_max > 0 and t_rel >= duree_max:
            print("\n[INFO] Duree maximale atteinte.")
            stop_event.set()
            break


# --------------------------------------------------------------------------------------
# SAUVEGARDE ET SYNCHRONISATION DES FICHIERS CSV
# --------------------------------------------------------------------------------------
def sauvegarder_donnees(cles_actives, noms):
    print("\n" + "=" * 78)
    print("TRAITEMENT ET SYNCHRONISATION DES FLUX DE DONNEES...")
    print("=" * 78)

    avec_donnees = [c for c in cles_actives if donnees[c]]
    if not avec_donnees:
        print("[ERREUR] Aucun echantillon enregistre, aucun fichier ecrit.")
        return

    # 1. Sauvegardes individuelles brutes
    for c in avec_donnees:
        df = pd.DataFrame(donnees[c], columns=["Timestamp", "RSSI"])
        df["Temps_s"] = df["Timestamp"] - df["Timestamp"].iloc[0]
        fichier = f"respiration_{c.lower()}_brute.csv"
        df.to_csv(fichier, index=False)
        print(f"  -> Brut {c:<6} : '{fichier}' ({len(df)} echantillons)")

    # Compatibilite avec analyse-filtresavitzky.py, qui lit 'respiration_brute.csv'
    ref = CANAL_REFERENCE if CANAL_REFERENCE in avec_donnees else avec_donnees[0]
    df_ref = pd.DataFrame(donnees[ref], columns=["Timestamp", "RSSI"])
    df_ref.to_csv("respiration_brute.csv", index=False)
    print(f"  -> Voie de reference ({ref}) copiee dans 'respiration_brute.csv'")

    # 2. Synchronisation sur une base de temps commune a toutes les voies presentes
    if len(avec_donnees) < 2:
        print("\n[NOTE] Une seule voie enregistree : pas de fichier synchronise.")
        _bilan(avec_donnees, None, ref)
        return

    t_min = max(donnees[c][0][0] for c in avec_donnees)
    t_max = min(donnees[c][-1][0] for c in avec_donnees)

    if t_max <= t_min:
        print("\n[ATTENTION] Pas de fenetre temporelle commune aux voies "
              "(une balise s'est connectee apres la fin d'une autre).")
        print("            Les fichiers bruts individuels restent exploitables.")
        _bilan(avec_donnees, None, ref)
        return

    grille = np.arange(t_min, t_max, 1.0 / FS_CIBLE)
    colonnes = {
        "Timestamp": grille,
        "Temps_s": np.round(grille - grille[0], 4),
    }
    sync = {}
    for c in avec_donnees:
        t = [x[0] for x in donnees[c]]
        r = [x[1] for x in donnees[c]]
        sync[c] = np.interp(grille, t, r)
        colonnes[f"RSSI_{c}"] = np.round(sync[c], 2)

    # Ecarts par rapport a la voie de reference
    for c in avec_donnees:
        if c != ref:
            colonnes[f"Delta_{c}_{ref}"] = np.round(sync[c] - sync[ref], 2)

    # Dispersion instantanee entre toutes les voies
    matrice = np.vstack([sync[c] for c in avec_donnees])
    colonnes["Dispersion_dB"] = np.round(matrice.max(axis=0) - matrice.min(axis=0), 2)

    df_sync = pd.DataFrame(colonnes)
    fichier_sync = "respiration_multi_synchronisee.csv"
    df_sync.to_csv(fichier_sync, index=False)

    horodatage = time.strftime("%Y%m%d_%H%M%S")
    fichier_archive = f"respiration_multi_{horodatage}.csv"
    df_sync.to_csv(fichier_archive, index=False)

    print(f"  -> Fichier synchronise principal : '{fichier_sync}'")
    print(f"  -> Copie horodatee d'archivage   : '{fichier_archive}'")

    _bilan(avec_donnees, df_sync, ref)


def _bilan(avec_donnees, df_sync, ref):
    print("\n" + "=" * 78)
    print("BILAN DE L'ACQUISITION SIMULTANEE :")
    print("-" * 78)
    print(f"  {'VOIE':<7}{'ECHANT.':>9}{'DUREE':>9}{'DEBIT':>10}"
          f"{'MOYENNE':>11}{'MIN':>8}{'MAX':>8}")
    print("-" * 78)

    for c in avec_donnees:
        arr = donnees[c]
        t = np.array([x[0] for x in arr])
        r = np.array([x[1] for x in arr], dtype=float)
        duree = t[-1] - t[0] if len(t) > 1 else 0.0
        debit = (len(t) - 1) / duree if duree > 0 else 0.0
        marque = " (ref)" if c == ref else ""
        print(f"  {c:<7}{len(arr):>9}{duree:>8.1f}s{debit:>8.1f} Hz"
              f"{r.mean():>9.1f} dBm{r.min():>7.0f}{r.max():>8.0f}{marque}")

    print("-" * 78)
    print(f"  Frequence cible par voie : {FS_CIBLE:.1f} Hz")
    print(f"  Debit cumule theorique   : {FS_CIBLE * len(avec_donnees):.0f} notifications/s")

    if df_sync is not None:
        print(f"\n  Fenetre commune synchronisee : {df_sync['Temps_s'].iloc[-1]:.2f} s "
              f"({len(df_sync)} points a {FS_CIBLE:.1f} Hz)")
        for col in df_sync.columns:
            if col.startswith("Delta_"):
                serie = df_sync[col]
                print(f"  {col:<22} moyenne {serie.mean():+6.2f} dB | "
                      f"ecart-type {serie.std():5.2f} dB")
        print(f"  Dispersion entre voies : moyenne "
              f"{df_sync['Dispersion_dB'].mean():.2f} dB | "
              f"max {df_sync['Dispersion_dB'].max():.2f} dB")
    print("=" * 78)


# --------------------------------------------------------------------------------------
# POINT D'ENTREE
# --------------------------------------------------------------------------------------
async def main():
    duree = DUREE_ENREGISTREMENT_DEFAUT
    args = sys.argv[1:]
    if args:
        try:
            duree = float(args[0])
            args = args[1:]
        except ValueError:
            pass

    # Filtrage eventuel des balises demandees en ligne de commande
    cibles = BALISES
    if args:
        demandees = [a.upper() for a in args]
        cibles = [b for b in BALISES if b["cle"].upper() in demandees]
        if not cibles:
            print(f"[ERREUR] Aucune balise connue parmi {demandees}.")
            print(f"         Balises configurees : "
                  f"{', '.join(b['cle'] for b in BALISES)}")
            return

    print("=" * 78)
    print(f"  ACQUISITION RESPIRATOIRE MULTI-BALISES NORDIC nRF52811 "
          f"({len(cibles)} VOIES)")
    print(f"  Voies demandees : {', '.join(b['cle'] for b in cibles)}")
    print(f"  Duree demandee  : "
          f"{'illimitee (Ctrl+C pour arreter)' if duree <= 0 else f'{duree:.0f} secondes'}")
    print("=" * 78)

    trouvees = await scanner_balises(cibles)
    if not trouvees:
        print("\n[ERREUR] Aucune balise detectee.")
        print("   Verifiez que les PCB sont alimentes en 3.3V et que SW2 est active.")
        return

    cles_actives = [b["cle"] for b in cibles if b["cle"] in trouvees]
    noms = {c: trouvees[c][1] for c in cles_actives}

    if len(cles_actives) >= 4:
        print(f"\n[NOTE] {len(cles_actives)} connexions BLE simultanees demandees.")
        print("       Les connexions sont etalees pour menager la pile Bluetooth de Windows.")
        print("       Surveillez la colonne DEBIT : un debit tombant nettement sous")
        print(f"       {FS_CIBLE:.0f} Hz signale une saturation de l'adaptateur.\n")

    stop_event = asyncio.Event()
    t_debut = time.time()

    taches = [
        asyncio.create_task(
            acquerir_module(c, trouvees[c][0], noms[c], stop_event, i)
        )
        for i, c in enumerate(cles_actives)
    ]
    taches.append(asyncio.create_task(
        moniteur_console(cles_actives, noms, stop_event, duree, t_debut)
    ))

    try:
        await asyncio.gather(*taches)
    except asyncio.CancelledError:
        pass
    finally:
        stop_event.set()
        for t in taches:
            t.cancel()
        await asyncio.gather(*taches, return_exceptions=True)
        sauvegarder_donnees(cles_actives, noms)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, _gestion_ctrl_c)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nProgramme arrete.")
