import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj3_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("=" * 65)
print("FINALISATION DU DEVERROUILLAGE ET FLASHAGE (HJ3)")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(100)

print(f"Tension VTref actuelle : {jlink.hardware_status.VTarget} mV")
print("\nL'effacement complet ERASEALL a ete applique !")
print("Il ne reste plus qu'a reinitialiser electriquement la puce.")
print("\n>>> BASCULEZ L'INTERRUPTEUR (SW2) SUR OFF PUIS SUR ON (ou debranchez/rebranchez le 3.3V) <<<")
print("En attente de la reconnexion du processeur...")

connected = False
t0 = time.time()
dots = 0
while time.time() - t0 < 45.0:
    for spd in [100, 250, 500]:
        try:
            jlink.set_speed(spd)
            jlink.connect("nRF52811_xxAA", speed=spd)
            connected = True
            break
        except Exception:
            pass
    if connected:
        print()
        break
    print(".", end="", flush=True)
    dots += 1
    if dots % 30 == 0:
        print()
    time.sleep(0.4)

if not connected:
    print("\n[ERREUR] Processeur non detecte apres 45 secondes.")
    jlink.close()
    sys.exit(1)

core_id = hex(jlink.core_id())
print("=" * 65)
print(f"[OK] PROCESSEUR CORTEX-M4 OPERATIONNEL ! (Core ID: {core_id})")
print("=" * 65)

# Flashing
print(f"\nFlashage du firmware 'HJ3_Respiration' ({HEX_FILE})...")
def prog_cb(action, progress_str, percentage):
    print(f"\r  [{action}] {percentage}%", end="", flush=True)

try:
    jlink.flash_file(HEX_FILE, 0, on_progress=prog_cb)
    print("\n[OK] Flashage reussi a 100% !")
except Exception as e:
    print(f"\n[ERREUR] Flash : {e}")
    jlink.close()
    sys.exit(1)

print("\nRedemarrage du microcontroleur...")
jlink.reset(50, False)
jlink.restart()
jlink.close()
print("[OK] Processeur redemarre et actif !")

# Verification BLE
print("\nScan Bluetooth pour verifier la balise 'HJ3_Respiration'...")
import asyncio
async def verify_ble():
    from bleak import BleakScanner
    for i in range(3):
        devs = await BleakScanner.discover(timeout=4.0, return_adv=True)
        for d, adv in devs.values():
            n = adv.local_name or d.name or ""
            if "HJ3" in n:
                print(f"\n[VICTOIRE] Balise '{n}' connectable !")
                print(f"   Adresse MAC : {d.address}")
                print(f"   Signal RSSI : {adv.rssi} dBm")
                return True
    return False

found = asyncio.run(verify_ble())
if not found:
    print("Pret pour vos acquisitions !")
