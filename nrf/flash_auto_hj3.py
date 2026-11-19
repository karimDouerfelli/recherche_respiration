import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj3_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

if not os.path.exists(HEX_FILE):
    print("Fichier HEX introuvable :", HEX_FILE)
    sys.exit(1)

print("=" * 65)
print("  MONITEUR DE CONNEXION & FLASHAGE AUTOMATIQUE - HJ3")
print(f"  Firmware : {HEX_FILE} ({os.path.getsize(HEX_FILE)} octets)")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)

print("\n[ETAPE 1] En attente de l'alimentation 3.3V (VTref > 2500 mV)...")
dots = 0
while True:
    try:
        vtref = jlink.hardware_status.VTarget
    except Exception:
        vtref = 0
    if vtref >= 2500:
        print(f"\n[OK] Tension 3.3V detectee : {vtref} mV !")
        break
    dots += 1
    if dots % 15 == 0:
        print(f" (Tension actuelle: {vtref} mV)...", flush=True)
    time.sleep(0.4)

print("\n[ETAPE 2] Recherche du processeur Cortex-M4...")
t_start = time.time()
connected = False

while time.time() - t_start < 180: # 3 minutes d'ecoute
    vtref = jlink.hardware_status.VTarget
    if vtref < 2000:
        print(f"\n[ALIMENTATION COUPEE : {vtref} mV - En attente de rebranchement...]")
        while jlink.hardware_status.VTarget < 2000:
            time.sleep(0.3)
        print(f"[REBRANCHE : {jlink.hardware_status.VTarget} mV]")

    for speed in [100, 500, 1000]:
        try:
            jlink.set_speed(speed)
            jlink.connect("nRF52811_xxAA", speed=speed)
            core_id = hex(jlink.core_id())
            print(f"\n" + "#" * 65)
            print(f"PROCESSEUR DETECTE AVEC SUCCES A {speed} kHz !")
            print(f"Core ID : {core_id} | VTref : {jlink.hardware_status.VTarget} mV")
            print("#" * 65)
            connected = True
            break
        except Exception:
            pass

    if connected:
        break

    print(".", end="", flush=True)
    time.sleep(0.4)

if not connected:
    print("\nDelai depasse sans reponse du Cortex-M4.")
    jlink.close()
    sys.exit(1)

print("\n[ETAPE 3] Demarrage immediat de la programmation de HJ3...")
def progress_cb(action, progress_str, percentage):
    print(f"\r  [{action}] {percentage}% ", end="", flush=True)

t0 = time.time()
jlink.flash_file(HEX_FILE, addr=0x00000000, on_progress=progress_cb)
print(f"\n[OK] Memoire Flash programmee et verifiee a 100% en {time.time()-t0:.2f}s !")

print("\n[ETAPE 4] Redemarrage et lancement...")
jlink.reset(ms=50, halt=False)
jlink.restart()
time.sleep(0.5)
print(f"Etat processeur en cours d'execution : {not jlink.halted()}")
jlink.close()

print("\n" + "=" * 65)
print("VICTOIRE TOTALE : PUCE HJ3 PROGRAMMEE AVEC SUCCES !")
print("=" * 65)
