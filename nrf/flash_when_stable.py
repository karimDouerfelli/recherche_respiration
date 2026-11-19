import pylink
import time
import os
import sys
import subprocess
import asyncio

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj3_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("=" * 65)
print("FLASHEUR AUTOMATIQUE AVEC DETECTION DE TENSION STABLE")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()

print("En attente d'une alimentation stable (VTref >= 2800 mV)...")
print("(Fixez bien vos fils 3.3V et GND, la tension ne doit pas osciller)")

stable_count = 0
last_v = -1
while stable_count < 3:
    v = jlink.hardware_status.VTarget
    if v != last_v:
        print(f"  Tension mesuree : {v} mV")
        last_v = v
    if v >= 2800:
        stable_count += 1
    else:
        stable_count = 0
    time.sleep(0.3)

print(f"\n[OK] ALIMENTATION STABLE ET CONFIRMEE : {v} mV !")

jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(100)

print("\nTentative de connexion au processeur nRF52811...")
connected = False
for spd in [100, 250, 500]:
    try:
        jlink.set_speed(spd)
        jlink.connect("nRF52811_xxAA", speed=spd)
        connected = True
        print(f"[OK] Connecte directement a {spd} kHz (Core ID: {hex(jlink.core_id())})")
        break
    except Exception:
        pass

if not connected:
    print("\nProcesseur non accessible directement. Lancement ERASEALL Nordic...")
    jlink.close()

    cmd = [
        r"C:\Users\kaoue67\tools\JLink\JLink.exe",
        "-Device", "nRF52811_xxAA",
        "-If", "SWD",
        "-Speed", "100",
        "-SelectEmuBySN", str(SERIAL_NO),
        "-CommandFile", r"C:\Users\kaoue67\recherche_respiration\nrf52_recover.jlink"
    ]
    subprocess.run(cmd, capture_output=True, text=True)

    jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
    jlink.open(SERIAL_NO)
    jlink.disable_dialog_boxes()
    jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
    jlink.set_speed(100)

    print("Reconnexion apres deverrouillage...")
    t0 = time.time()
    while time.time() - t0 < 30.0:
        try:
            jlink.connect("nRF52811_xxAA", speed=100)
            connected = True
            print()
            break
        except Exception:
            print(".", end="", flush=True)
            time.sleep(0.4)

if not connected:
    print("\n[ERREUR] Impossible de joindre le processeur. Verifiez l'interrupteur et le 3.3V.")
    jlink.close()
    sys.exit(1)

print(f"\n[SUCCES] Processeur pret (Core ID: {hex(jlink.core_id())})")
print("Flashage de 'nrf52811_hj3_combined.hex' en cours...")

def prog(a, s, p):
    print(f"\r  Progression : {p}%", end="", flush=True)

try:
    jlink.flash_file(HEX_FILE, 0, on_progress=prog)
    print("\n[OK] Memoire 100% programmee !")
except Exception as e:
    print(f"\n[ERREUR] Flashage : {e}")
    jlink.close()
    sys.exit(1)

print("Redemarrage de la puce...")
jlink.reset(50, False)
jlink.restart()
jlink.close()
print("[OK] Redemarre !")

# Scan BLE rapide
print("\nVerification de la diffusion Bluetooth...")
async def check():
    from bleak import BleakScanner
    for _ in range(3):
        devs = await BleakScanner.discover(timeout=4.0, return_adv=True)
        for d, adv in devs.values():
            nom = adv.local_name or d.name or ""
            if "HJ3" in nom:
                print(f"[VICTOIRE] Balise '{nom}' detectee en direct [{d.address}] ({adv.rssi} dBm) !")
                return True
    return False

asyncio.run(check())
