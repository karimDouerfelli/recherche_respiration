"""
Verifie qu'une balise tourne avec le firmware "canal" et enregistre 60 s de mesures.

    python test_canal.py HJ2            (120 s)
    python test_canal.py HJ2 60         (duree en secondes)

Etapes : recherche Bluetooth de "<balise>_Respiration" (30 s max), connexion,
liste des caracteristiques, abonnement a 0xFFF1 (RSSI + canal + compteur) si elle
existe, sinon a 0x2A37 (RSSI seul), enregistrement dans test_canal_<balise>.csv,
puis resume. Ne modifie rien sur la balise.
"""
import asyncio
import os
import struct
import sys
import time

from bleak import BleakClient, BleakScanner

UUID_CHAR = "00002a37-0000-1000-8000-00805f9b34fb"
UUID_CANAL = "0000fff1-0000-1000-8000-00805f9b34fb"
DUREE = 120.0
ICI = os.path.dirname(os.path.abspath(__file__))


async def main(balise):
    nom = balise + "_Respiration"
    print("Recherche de '%s' (30 s max)..." % nom)
    cible, t0 = None, time.time()
    vus = set()
    while cible is None and time.time() - t0 < 30.0:
        trouves = await BleakScanner.discover(timeout=4.0, return_adv=True)
        for dev, adv in trouves.values():
            n = adv.local_name or dev.name or ""
            if "Respiration" in n:
                vus.add(n)
            if n == nom:
                cible = dev
                print("  trouvee : %s [%s] %s dBm" % (n, dev.address, adv.rssi))
    if cible is None:
        print("RESULTAT : balise '%s' NON TROUVEE en 30 s." % nom)
        print("  Balises 'Respiration' vues pendant la recherche : %s" % (sorted(vus) or "aucune"))
        return 2

    mesures = []
    async with BleakClient(cible, timeout=15.0) as client:
        print("Connectee. Caracteristiques :")
        for service in client.services:
            for car in service.characteristics:
                print("  service %s | caracteristique %s | %s" % (service.uuid[4:8], car.uuid[4:8], ",".join(car.properties)))
        avec_canal = client.services.get_characteristic(UUID_CANAL) is not None
        print("Firmware detecte : %s" % ("CANAL (0xFFF1 presente)" if avec_canal else "ORIGINE (0xFFF1 absente)"))

        def cb_canal(_, data):
            if len(data) == 4:
                rssi = struct.unpack("<b", bytes(data[0:1]))[0]
                mesures.append((time.time(), rssi, data[1], data[2] | (data[3] << 8)))

        def cb_ancien(_, data):
            if len(data) == 4:
                mesures.append((time.time(), struct.unpack("<i", bytes(data))[0], -1, -1))

        uuid = UUID_CANAL if avec_canal else UUID_CHAR
        await client.start_notify(uuid, cb_canal if avec_canal else cb_ancien)
        print("Enregistrement de %.0f s..." % DUREE)
        debut = time.time()
        while time.time() - debut < DUREE and client.is_connected:
            await asyncio.sleep(1.0)
            ecoule = time.time() - debut
            if int(ecoule) % 10 == 0:
                print("  %2.0f s : %d mesures" % (ecoule, len(mesures)))
        try:
            await client.stop_notify(uuid)
        except Exception:
            pass

    chemin = os.path.join(ICI, "test_canal_%s.csv" % balise.lower())
    with open(chemin, "w") as f:
        f.write("Timestamp,RSSI,Canal,Compteur\n")
        for t, r, c, k in mesures:
            f.write("%.6f,%d,%d,%d\n" % (t, r, c, k))
    print("Fichier : %s (%d mesures)" % (chemin, len(mesures)))

    if not mesures:
        print("RESULTAT : connectee mais AUCUNE mesure recue.")
        return 3
    duree = mesures[-1][0] - mesures[0][0]
    print("Cadence : %.1f mesures/s sur %.1f s" % (len(mesures) / max(duree, 1e-9), duree))
    if avec_canal:
        compteurs = [m[3] for m in mesures]
        attendus = ((compteurs[-1] - compteurs[0]) % 65536) + 1
        canaux = sorted({m[2] for m in mesures if m[2] <= 36})
        sans = sum(1 for m in mesures if m[2] > 36)
        print("Paquets perdus : %d sur %d (%.2f %%)" % (attendus - len(mesures), attendus,
                                                       100.0 * (attendus - len(mesures)) / attendus))
        print("Canaux Bluetooth vus : %d differents, de %d a %d | mesures sans canal : %d"
              % (len(canaux), canaux[0] if canaux else -1, canaux[-1] if canaux else -1, sans))
        print("RESULTAT : firmware CANAL operationnel.")
    else:
        print("RESULTAT : la balise tourne avec le firmware d'ORIGINE (pas de canal).")
    return 0


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        print("Usage : python test_canal.py HJ2 [duree_en_secondes]")
        sys.exit(1)
    if len(sys.argv) == 3:
        DUREE = float(sys.argv[2])
    sys.exit(asyncio.run(main(sys.argv[1].upper())))
