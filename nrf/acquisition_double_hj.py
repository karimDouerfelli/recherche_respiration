"""
========================================================================================
ACQUISITION SIMULTANEE DE DEUX MODULES RESPIRATOIRES NORDIC (DOUBLE HJ)
========================================================================================
Ce script :
  1. Detecte et connecte SIMULTANEMENT deux balises Bluetooth nRF52811 (HJ1, HJ2, etc.)
  2. Recoit les flux de notifications RSSI a 40 Hz de maniere concurrente (asyncio)
  3. Affiche en console les debits et niveaux RSSI en direct
  4. Synchronise et interpole les signaux sur une base de temps commune
  5. Sauvegarde les donnees sous forme de fichiers CSV prets pour l'analyse
========================================================================================
"""

import asyncio
import csv
import os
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

# Noms ou identifiants preferentiels des modules
BALISES_CIBLES = [
    "HJ2_Respiration",
    "HJ180_Respiration",
    "HJ1_Respiration",
    "HJ3_Respiration",
    "Nano_Respiration",
]
ADRESSES_CONNUES = {
    "DF:A8:C6:67:83:DF": "HJ180_Respiration",
    "F9:5A:51:2D:0D:C8": "HJ2_Respiration",
}

DUREE_ENREGISTREMENT_DEFAUT = 60.0  # en secondes (ou 0 pour infini jusqu'a Ctrl+C)
FS_CIBLE = 40.0  # Hz

# Buffers de donnees en memoire
donnees_hj1 = []
donnees_hj2 = []


# --------------------------------------------------------------------------------------
# DECOUVERTE DES 2 BALISES (OBLIGATOIREMENT LES DEUX)
# --------------------------------------------------------------------------------------
async def scanner_deux_balises():
    print("\n" + "=" * 70)
    print("[SCAN] Recherche active des DEUX balises HJ (Connexion simultanee)...")
    print("=" * 70)

    dev1, dev2 = None, None
    nom1, nom2 = "HJ1", "HJ2"

    while dev1 is None or dev2 is None:
        print(f"En attente... (HJ 1: {'PRÊT' if dev1 else 'NON DETECTE'} | HJ 2: {'PRÊT' if dev2 else 'NON DETECTE'})")
        try:
            devices = await BleakScanner.discover(timeout=3.5, return_adv=True)
        except Exception as e:
            print(f"Erreur scan : {e}")
            await asyncio.sleep(1.0)
            continue

        for dev, adv in devices.values():
            nom = (adv.local_name or dev.name or "").lower()
            addr = dev.address.upper()

            # Identification HJ1
            if dev1 is None:
                if addr == "DF:A8:C6:67:83:DF" or "hj180" in nom or "hj1" in nom:
                    dev1 = dev
                    nom1 = adv.local_name or dev.name or "HJ180_Respiration"
                    print(f"  --> [TROUVE] Module 1 : {nom1:<20} [{dev.address}] (RSSI: {adv.rssi} dBm)")

            # Identification HJ2
            if dev2 is None:
                if addr == "F9:5A:51:2D:0D:C8" or "hj2" in nom or "hj3" in nom:
                    if dev1 is None or dev.address != dev1.address:
                        dev2 = dev
                        nom2 = adv.local_name or dev.name or "HJ2_Respiration"
                        print(f"  --> [TROUVE] Module 2 : {nom2:<20} [{dev.address}] (RSSI: {adv.rssi} dBm)")

            # Cas generique si noms differents contenant 'hj'
            if dev1 is None and "hj" in nom and (dev2 is None or dev.address != dev2.address):
                dev1 = dev
                nom1 = adv.local_name or dev.name or "HJ_Capteur1"
            elif dev2 is None and "hj" in nom and (dev1 is not None and dev.address != dev1.address):
                dev2 = dev
                nom2 = adv.local_name or dev.name or "HJ_Capteur2"

        if dev1 is None or dev2 is None:
            await asyncio.sleep(1.5)

    print("\n" + "=" * 70)
    print("🎉 LES DEUX BALISES SONT EN LIGNE ET DETECTEES !")
    print(f"  * Voie 1 : {nom1} [{dev1.address}]")
    print(f"  * Voie 2 : {nom2} [{dev2.address}]")
    print("=" * 70)
    return (dev1, nom1), (dev2, nom2)


# --------------------------------------------------------------------------------------
# GESTIONNAIRE D'ACQUISITION CONCURRENTE
# --------------------------------------------------------------------------------------
async def acquerir_module(device, nom_balise, buffer_cible, stop_event, t_debut):
    print(f"[CONNEXION] Ouverture du tunnel BLE vers {nom_balise} [{device.address}]...")

    def notification_cb(sender, data):
        rssi = struct.unpack("<i", data)[0]
        t = time.time()
        buffer_cible.append((t, rssi))

    for tentative in range(1, 4):
        try:
            async with BleakClient(device, timeout=12.0) as client:
                print(f"[OK] {nom_balise} CONNECTE ! Abonnement au flux 40 Hz...")
                await client.start_notify(UUID_CHARACTERISTIC, notification_cb)

                while not stop_event.is_set():
                    await asyncio.sleep(0.05)

                await client.stop_notify(UUID_CHARACTERISTIC)
                print(f"[FIN] {nom_balise} : Fin des notifications.")
                return
        except Exception as e:
            if not stop_event.is_set():
                print(f"[RECONNEXION] {nom_balise} : Erreur ({e}), tentative {tentative}/3...")
                await asyncio.sleep(1.0)
            else:
                break


# --------------------------------------------------------------------------------------
# MONITEUR CONSOLE EN DIRECT
# --------------------------------------------------------------------------------------
async def moniteur_console(nom1, nom2, stop_event, duree_max, t_debut):
    dernier_affiche = 0
    while not stop_event.is_set():
        await asyncio.sleep(0.25)
        t_now = time.time()
        t_rel = t_now - t_debut

        c1 = len(donnees_hj1)
        c2 = len(donnees_hj2)

        rssi1_str = f"{donnees_hj1[-1][1]:3d} dBm" if c1 > 0 else "--- dBm"
        rssi2_str = f"{donnees_hj2[-1][1]:3d} dBm" if c2 > 0 else "--- dBm"

        f1 = (c1 / t_rel) if t_rel > 0.5 else 0.0
        f2 = (c2 / t_rel) if t_rel > 0.5 else 0.0

        delta_str = ""
        if c1 > 0 and c2 > 0:
            delta = donnees_hj1[-1][1] - donnees_hj2[-1][1]
            delta_str = f" | Δ: {delta:+3d} dB"

        limite_str = f" / {duree_max:.0f}s" if duree_max > 0 else ""
        print(
            f"\r[{t_rel:5.1f}s{limite_str}] "
            f"{nom1}: {rssi1_str} ({f1:4.1f} Hz, {c1:4d} éch.) | "
            f"{nom2}: {rssi2_str} ({f2:4.1f} Hz, {c2:4d} éch.){delta_str}",
            end="",
            flush=True,
        )

        if duree_max > 0 and t_rel >= duree_max:
            print("\n\n[INFO] Duree maximale atteinte.")
            stop_event.set()
            break


# --------------------------------------------------------------------------------------
# SAUVEGARDE ET SYNCHRONISATION DES FICHIERS CSV
# --------------------------------------------------------------------------------------
def sauvegarder_donnees(nom1, nom2):
    print("\n\n" + "=" * 70)
    print("TRAITEMENT ET SYNCHRONISATION DES FLUX DE DONNEES...")
    print("=" * 70)

    if not donnees_hj1 and not donnees_hj2:
        print("[ERREUR] Aucun echantillon enregistre.")
        return

    # 1. Sauvegardes individuelles brutes
    if donnees_hj1:
        df1 = pd.DataFrame(donnees_hj1, columns=["Timestamp", "RSSI"])
        df1["Temps_s"] = df1["Timestamp"] - df1["Timestamp"].iloc[0]
        df1.to_csv("respiration_hj1_brute.csv", index=False)
        print(f"  -> Fichier brut {nom1} : 'respiration_hj1_brute.csv' ({len(df1)} echantillons)")

    if donnees_hj2:
        df2 = pd.DataFrame(donnees_hj2, columns=["Timestamp", "RSSI"])
        df2["Temps_s"] = df2["Timestamp"] - df2["Timestamp"].iloc[0]
        df2.to_csv("respiration_hj2_brute.csv", index=False)
        print(f"  -> Fichier brut {nom2} : 'respiration_hj2_brute.csv' ({len(df2)} echantillons)")

    # 2. Synchronisation et interpolation sur une base de temps unifiee
    if donnees_hj1 and donnees_hj2:
        t_min = max(donnees_hj1[0][0], donnees_hj2[0][0])
        t_max = min(donnees_hj1[-1][0], donnees_hj2[-1][0])

        if t_max > t_min:
            # Grille de temps commune a 40 Hz exacts
            dt = 1.0 / FS_CIBLE
            grille_temps = np.arange(t_min, t_max, dt)

            t1 = [x[0] for x in donnees_hj1]
            r1 = [x[1] for x in donnees_hj1]
            t2 = [x[0] for x in donnees_hj2]
            r2 = [x[1] for x in donnees_hj2]

            rssi1_sync = np.interp(grille_temps, t1, r1)
            rssi2_sync = np.interp(grille_temps, t2, r2)
            delta_sync = rssi1_sync - rssi2_sync

            df_sync = pd.DataFrame({
                "Timestamp": grille_temps,
                "Temps_s": np.round(grille_temps - grille_temps[0], 4),
                "RSSI_HJ1": np.round(rssi1_sync, 2),
                "RSSI_HJ2": np.round(rssi2_sync, 2),
                "Delta_RSSI": np.round(delta_sync, 2),
            })

            fichier_sync = "respiration_double_synchronisee.csv"
            df_sync.to_csv(fichier_sync, index=False)

            horodatage = time.strftime("%Y%m%d_%H%M%S")
            fichier_archive = f"respiration_double_{horodatage}.csv"
            df_sync.to_csv(fichier_archive, index=False)

            duree_commune = t_max - t_min
            print(f"  -> Fichier synchronise principal : '{fichier_sync}'")
            print(f"  -> Copie horodatee d'archivage   : '{fichier_archive}'")
            print("\n" + "=" * 70)
            print("BILAN DE L'ACQUISITION SIMULTANEE :")
            print(f"  * Duree d'enregistrement commune : {duree_commune:.2f} s")
            print(f"  * Echantillons synchronises      : {len(df_sync)} (a {FS_CIBLE:.1f} Hz)")
            print(f"  * {nom1:<15} : Moyenne = {df_sync['RSSI_HJ1'].mean():.1f} dBm | Min/Max = {df_sync['RSSI_HJ1'].min():.1f} / {df_sync['RSSI_HJ1'].max():.1f} dBm")
            print(f"  * {nom2:<15} : Moyenne = {df_sync['RSSI_HJ2'].mean():.1f} dBm | Min/Max = {df_sync['RSSI_HJ2'].min():.1f} / {df_sync['RSSI_HJ2'].max():.1f} dBm")
            print(f"  * Ecart (Delta) : Moyenne = {df_sync['Delta_RSSI'].mean():.1f} dB | Ecart-type = {df_sync['Delta_RSSI'].std():.2f} dB")
            print("=" * 70)


# --------------------------------------------------------------------------------------
# POINT D'ENTREE
# --------------------------------------------------------------------------------------
async def main():
    duree = DUREE_ENREGISTREMENT_DEFAUT
    if len(sys.argv) > 1:
        try:
            duree = float(sys.argv[1])
        except ValueError:
            pass

    print("=" * 70)
    print("  ACQUISITION RESPIRATOIRE DOUBLE BALISE NORDIC (HJ1 & HJ2)")
    print(f"  Duree demandee : {'Infinie (Ctrl+C pour arreter)' if duree <= 0 else f'{duree} secondes'}")
    print("=" * 70)

    (dev1, nom1), (dev2, nom2) = await scanner_deux_balises()

    if not dev1:
        print("[ERREUR] Aucune balise detectee.")
        return

    if not dev2:
        print(f"\n[NOTE] Seule la balise {nom1} est connectable. Acquisition sur 1 seule balise.")
        nom2 = "Inactif"

    stop_event = asyncio.Event()
    t_debut = time.time()

    taches = []
    taches.append(acquerir_module(dev1, nom1, donnees_hj1, stop_event, t_debut))
    if dev2:
        taches.append(acquerir_module(dev2, nom2, donnees_hj2, stop_event, t_debut))

    taches.append(moniteur_console(nom1, nom2, stop_event, duree, t_debut))

    try:
        await asyncio.gather(*taches)
    except KeyboardInterrupt:
        print("\n\n[STOP] Arret demande par l'utilisateur (Ctrl+C).")
        stop_event.set()
    finally:
        sauvegarder_donnees(nom1, nom2)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nProgramme arrete.")
