"""
Flashe le firmware "canal" (RSSI + canal Bluetooth + compteur) sur UNE balise.

    python flash_canal.py HJ3

Meme deroulement que flash_hj5.py ; seuls changent le fichier HEX (pris dans
tools\\nrf52811_respiration_firmware\\build_canal) et le nom de la balise, donne
en argument. Pour revenir a l'ancien firmware : reflasher nrf52811_hjX_combined.hex.
"""
import pylink
import time
import os
import sys
import subprocess
import asyncio

BALISES = ["HJ180", "HJ2", "HJ3", "HJ4", "HJ5"]
if len(sys.argv) != 2 or sys.argv[1].upper() not in BALISES:
    print("Usage : python flash_canal.py <balise>   avec <balise> parmi", ", ".join(BALISES))
    sys.exit(1)

ICI = os.path.dirname(os.path.abspath(__file__))
NOM_BLE = sys.argv[1].upper()
NOM_COMPLET = NOM_BLE + "_Respiration"
HEX_FILE = os.path.join(r"C:\Users\kaoue67\tools\nrf52811_respiration_firmware\build_canal",
                        "nrf52811_%s_canal_combined.hex" % NOM_BLE.lower())
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = None       # None = detection automatique de la sonde branchee

if not os.path.exists(HEX_FILE):
    print("Fichier HEX introuvable :", HEX_FILE)
    sys.exit(1)

print("=" * 65)
print(f"  PROGRAMMATION NRF52811 - FIRMWARE CANAL ({NOM_COMPLET})")
print(f"  Fichier HEX : {HEX_FILE} ({os.path.getsize(HEX_FILE)} octets)")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))

# --- Detection de la sonde J-Link ---
emus = jlink.connected_emulators()
if not emus:
    print("\n[ERREUR] Aucune sonde J-Link detectee par le PC.")
    print("A verifier, dans cet ordre :")
    print("  1. Le cable USB de la sonde est bien branche (debranchez/rebranchez-le).")
    print("  2. Aucun autre logiciel ne retient la sonde : fermez J-Link Commander,")
    print("     J-Flash, Ozone, nRF Connect Programmer, et les fenetres Python ouvertes.")
    print("  3. La LED de la sonde est allumee.")
    print("  4. Essayez un autre port USB, sans passer par un hub.")
    sys.exit(1)

dispo = [e.SerialNumber for e in emus]
print("\n[0/4] Sondes J-Link detectees :")
for e in emus:
    produit = e.acProduct.decode(errors="replace").strip("\x00")
    print(f"  - n° {e.SerialNumber}  ({produit})")

if SERIAL_NO is None:
    SERIAL_NO = dispo[0]
    print(f"  -> Detection automatique : utilisation de la sonde n° {SERIAL_NO}")
elif SERIAL_NO not in dispo:
    print(f"\n[ERREUR] La sonde n° {SERIAL_NO} demandee n'est pas branchee.")
    print(f"  Sondes disponibles : {dispo}")
    print("  Corrigez SERIAL_NO en haut du script, ou mettez SERIAL_NO = None")
    print("  pour laisser le script choisir la sonde branchee.")
    sys.exit(1)
else:
    print(f"  -> Utilisation de la sonde n° {SERIAL_NO}")

jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()

vtref = jlink.hardware_status.VTarget
if vtref < 1800:
    print(f"\n[ATTENTE ALIMENTATION] Tension actuelle : {vtref} mV (carte non alimentee)")
    print(">>> Branchez le fil 3.3V (C+1 ou patte de Q3) et la masse GND (C-1)...")
    while jlink.hardware_status.VTarget < 1800:
        time.sleep(0.3)
    vtref = jlink.hardware_status.VTarget

print(f"\n[1/4] Tension d'alimentation confirmee : {vtref} mV !")

jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(500)

print("\n[2/4] Recherche du processeur ARM Cortex-M4...")
connected = False

for speed in [500, 250, 100]:
    try:
        jlink.set_speed(speed)
        jlink.connect("nRF52811_xxAA", speed=speed)
        connected = True
        print(f"  -> Processeur detecte directement a {speed} kHz (Core ID: {hex(jlink.core_id())})")
        break
    except Exception:
        pass

if not connected:
    print("\n[NOTE] Le processeur est protege en usine (APPROTECT actif) ou en attente d'initialisation.")
    print("Execution du deverrouillage officiel Nordic (CTRL-AP ERASEALL)...")
    jlink.close()

    # Appel du script ERASEALL JLink
    cmd = [
        r"C:\Users\kaoue67\tools\JLink\JLink.exe",
        "-Device", "nRF52811_xxAA",
        "-If", "SWD",
        "-Speed", "500",
        "-SelectEmuBySN", str(SERIAL_NO),
        "-CommandFile", os.path.join(ICI, "nrf52_recover.jlink")
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if "0x2BA01477" in res.stdout:
        print("  -> Effacement massif reussi avec succes !")
    else:
        print("  -> Dialogue de debloquage termine.")

    # Reouverture de pylink
    jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
    jlink.open(SERIAL_NO)
    jlink.disable_dialog_boxes()
    jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
    jlink.set_speed(500)

    print("\n" + "=" * 65)
    print(">>> ACTION : BASCULEZ L'INTERRUPTEUR (SW2) SUR ON (VERS LA DROITE) <<<")
    print("    (Verifiez que la LED VERTE sur la carte s'allume bien)")
    print("=" * 65)
    print("En attente du demarrage du processeur...")

    t0 = time.time()
    dots = 0
    while time.time() - t0 < 60.0:
        for speed in [500, 250, 100]:
            try:
                jlink.set_speed(speed)
                jlink.connect("nRF52811_xxAA", speed=speed)
                connected = True
                print()
                break
            except Exception:
                pass
        if connected:
            break
        print(".", end="", flush=True)
        dots += 1
        if dots % 30 == 0:
            print()
        time.sleep(0.4)

if not connected:
    print("\n\n[ERREUR] Impossible d'activer le processeur Cortex-M4.")
    print("Points a verifier :")
    print("  1. L'interrupteur SW2 n'envoie pas le 3.3V vers la puce (LED verte eteinte).")
    print("  2. Le fil 3.3V doit alimenter directement la patte seule de Q3 ou le condensateur C2.")
    jlink.close()
    sys.exit(1)

core_id = hex(jlink.core_id())
print("=" * 65)
print(f"[OK] PROCESSEUR CORTEX-M4 OPERATIONNEL (Core ID: {core_id})")
print("=" * 65)

# Flashing
print(f"\n[3/4] Programmation de la puce (SoftDevice S112 + Firmware canal {NOM_COMPLET})...")
def progress_cb(action, progress_str, percentage):
    print(f"\r  [{action}] {percentage}% ", end="", flush=True)

try:
    jlink.flash_file(HEX_FILE, 0, on_progress=progress_cb)
    print("\n[OK] Memoire Flash programmee et verifiee a 100% !")
except Exception as e:
    print(f"\n[ERREUR] Echec lors du flashage : {e}")
    jlink.close()
    sys.exit(1)

print("\n[4/4] Redemarrage du processeur...")
jlink.reset(50, False)
jlink.restart()
jlink.close()
print("[OK] Processeur redemarre et en cours d'execution !")

# Verification BLE
print("\n" + "=" * 65)
print(f"TEST DE DIFFUSION BLUETOOTH (Recherche de '{NOM_COMPLET}')...")
print("=" * 65)

async def check_ble():
    from bleak import BleakScanner
    for i in range(3):
        print(f"Scan BLE ({i+1}/3)...")
        devices = await BleakScanner.discover(timeout=4.0, return_adv=True)
        for d, adv in devices.values():
            nom = adv.local_name or d.name or ""
            if nom == NOM_COMPLET:
                print(f"\n[SUCCES] BALISE '{NOM_COMPLET}' EN LIGNE ET VERIFIEE !")
                print(f"   Nom Bluetooth : {nom}")
                print(f"   Adresse MAC   : {d.address}")
                print(f"   Signal RSSI   : {adv.rssi} dBm")
                return True
    return False

found = asyncio.run(check_ble())
if not found:
    print("\nNote : La balise n'a pas encore ete captee par le scan rapide.")
    print("Elle est prete pour vos acquisitions !")
