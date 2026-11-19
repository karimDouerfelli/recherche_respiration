import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj3_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("=" * 65)
print("DEVERROUILLAGE AUTOMATIQUE PAR CYCLE D'ALIMENTATION (HJ3)")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()

print(f"Tension actuelle : {jlink.hardware_status.VTarget} mV")
print("\n[ETAPE 1/2] COUPEZ LE COURANT (debranchez le fil 3.3V ou switch OFF)...")

# Attente de la coupure (VTref < 1000 mV)
while jlink.hardware_status.VTarget > 1000:
    time.sleep(0.1)

print("\n>>> COUPURE DETECTEE (0 Volt) ! <<<")
print("[ETAPE 2/2] REMETTEZ LE COURANT (rebranchez le fil 3.3V ou switch ON)...")

# Attente du retour de tension (VTref > 2500 mV)
while jlink.hardware_status.VTarget < 2500:
    time.sleep(0.1)

v_retabli = jlink.hardware_status.VTarget
print(f"\n>>> ALIMENTATION RETABLIE ({v_retabli} mV) ! <<<")
time.sleep(0.3)

print("Connexion au processeur ARM Cortex-M4...")
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(100)

connected = False
for attempt in range(1, 15):
    try:
        jlink.connect("nRF52811_xxAA", speed=100)
        connected = True
        break
    except Exception:
        time.sleep(0.2)

if not connected:
    print("[ERREUR] Impossible de connecter le processeur.")
    jlink.close()
    sys.exit(1)

core_id = hex(jlink.core_id())
print("=" * 65)
print(f"[SUCCES] PROCESSEUR DEBLOQUE ET CONNECTE ! Core ID: {core_id}")
print("=" * 65)

print("\nFlashage du firmware combine 'HJ3_Respiration'...")
def progress(action, progress_str, percentage):
    print(f"\r  Progression : {percentage}%", end="", flush=True)

try:
    jlink.flash_file(HEX_FILE, 0, on_progress=progress)
    print("\n[OK] Memoire programmee a 100% !")
except Exception as e:
    print(f"\n[ERREUR] Flashage : {e}")
    jlink.close()
    sys.exit(1)

print("Redemarrage du microcontroleur...")
jlink.reset(50, False)
jlink.restart()
jlink.close()
print("[OK] Microcontroleur redemarre et operationnel !")

# Verification BLE
print("\nScan Bluetooth pour verifier la diffusion de 'HJ3_Respiration'...")
import asyncio
async def verif_ble():
    from bleak import BleakScanner
    for _ in range(3):
        devs = await BleakScanner.discover(timeout=4.0, return_adv=True)
        for d, adv in devs.values():
            n = adv.local_name or d.name or ""
            if "HJ3" in n:
                print(f"[VICTOIRE] Balise '{n}' connectable en direct [{d.address}] (RSSI: {adv.rssi} dBm) !")
                return True
    return False

asyncio.run(verif_ble())
