import asyncio
import struct
import time
from bleak import BleakClient, BleakScanner
import pandas as pd

donnees_rssi = []
duree_ecoute = 60.0  # Duree d'enregistrement en secondes (ex: 60.0)

# Balises supportees : Nordic nRF52811 Puce 3 (HJ3), Puce 2 (HJ2), Puce 1 (HJ180), ou Arduino Nano
NOMS_BALISES = ["HJ5_Respiration","HJ4_Respiration","HJ3_Respiration", "HJ2_Respiration", "HJ180_Respiration", "Nano_Respiration"]
ADRESSE_CONNUE_HJ180 = "DF:A8:C6:67:83:DF"

# UUID standard complet correspondant a "2A37" (Service Heart Rate / Streaming)
UUID_CHARACTERISTIC = "00002a37-0000-1000-8000-00805f9b34fb"


# Callback declenche a chaque notification recue du module RF (cadence ~40 Hz)
def reception_streaming(sender, data):
    rssi = struct.unpack("<i", data)[0]
    timestamp = time.time()
    donnees_rssi.append({"Timestamp": timestamp, "RSSI": rssi})
    
    count = len(donnees_rssi)
    if count == 1 or count % 20 == 0:
        temps_ecoule = timestamp - donnees_rssi[0]["Timestamp"] if count > 1 else 0.01
        freq_actuelle = (count - 1) / temps_ecoule if temps_ecoule > 0 else 40.0
        print(f"[{count:4d} ech.] Signal HJ-180 : {rssi:3d} dBm | Debit : {freq_actuelle:.1f} Hz | T: {temps_ecoule:.1f}s / {duree_ecoute:.0f}s")


async def trouver_peripherique():
    print(f"[SCAN] Recherche du module RF ({', '.join(NOMS_BALISES)})...")
    
    # 1. Tentative par decouverte rapide
    devices = await BleakScanner.discover(timeout=4.0, return_adv=True)
    for device, adv in devices.values():
        nom = adv.local_name or device.name or ""
        if nom in NOMS_BALISES or device.address.upper() == ADRESSE_CONNUE_HJ180:
            return device, nom or "HJ180"

    # 2. Deuxieme tentative ciblee par nom
    for nom in NOMS_BALISES:
        dev = await BleakScanner.find_device_by_name(nom, timeout=3.0)
        if dev:
            return dev, nom
            
    return None, None


async def main():
    print("=" * 65)
    print("  ACQUISITION RSSI TEMPS REEL - NORDIC nRF52811 (HJ-180IMH)")
    print("=" * 65)

    device, nom_trouve = await trouver_peripherique()

    if not device:
        print("\n[ERREUR] Aucun module nRF52811 / HJ180 detecte.")
        print("   Verifiez que le PCB est bien alimente (3.3V) et que SW2 est active.")
        return

    print(f"\n[CONNECTE] Module identifie : '{nom_trouve}' [{device.address}]")
    print("[BLE] Ouverture du tunnel de donnees...")

    try:
        async with BleakClient(device, timeout=12.0) as client:
            print("[OK] Connexion etablie avec succes !")
            print("[STREAM] Streaming a 40 Hz actif... Respirez calmement devant l'antenne.")
            print("-" * 65)

            await client.start_notify(UUID_CHARACTERISTIC, reception_streaming)
            await asyncio.sleep(duree_ecoute)
            await client.stop_notify(UUID_CHARACTERISTIC)

            print("-" * 65)
            print("[FIN] Enregistrement termine.")

    except Exception as e:
        print(f"\n[ATTENTION] Erreur de communication BLE : {e}")

    if donnees_rssi:
        df = pd.DataFrame(donnees_rssi)
        
        # 1. Sauvegarde principale dans le dossier courant (pour analyse-filtresavitzky.py)
        fichier_csv = "respiration_brute.csv"
        df.to_csv(fichier_csv, index=False)
        
        # 2. Copie horodatee pour archivage
        timestamp_str = time.strftime("%Y%m%d_%H%M%S")
        fichier_historique = f"respiration_hj180_{timestamp_str}.csv"
        df.to_csv(fichier_historique, index=False)

        duree_reelle = df["Timestamp"].iloc[-1] - df["Timestamp"].iloc[0]
        freq_moy = len(df) / duree_reelle if duree_reelle > 0 else 0
        
        print("\n" + "=" * 65)
        print("RESULTAT DE L'ACQUISITION :")
        print(f"   * Echantillons recus : {len(df)}")
        print(f"   * Duree reelle       : {duree_reelle:.2f} s")
        print(f"   * Frequence moyenne  : {freq_moy:.1f} Hz (cible : 40.0 Hz)")
        print(f"   * Puissance min/max  : {df['RSSI'].min()} dBm / {df['RSSI'].max()} dBm")
        print(f"   * Puissance moyenne  : {df['RSSI'].mean():.1f} dBm")
        print(f"   * Fichier analyse    : '{fichier_csv}'")
        print(f"   * Copie archive      : '{fichier_historique}'")
        print("=" * 65)


if __name__ == "__main__":
    asyncio.run(main())
