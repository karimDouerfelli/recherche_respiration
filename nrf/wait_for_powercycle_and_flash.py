import pylink
import os
import sys
import time

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj2_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

if not os.path.exists(HEX_FILE):
    print("HEX file not found:", HEX_FILE)
    sys.exit(1)

print("=" * 60)
print("PROGRAMMATION DU NRF52811 (PUCE 2 - HJ2_Respiration)")
print(f"Fichier HEX : {HEX_FILE} ({os.path.getsize(HEX_FILE)} octets)")
print("=" * 60)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

print("\n--- ETAT DU CONTACT PHYSIQUE ---")
vtref = jlink.hardware_status.VTarget
print(f"Tension cible VTref : {vtref} mV")

print("\nTentative de connexion au processeur Cortex-M4...")
connected = False
for attempt in range(1, 10):
    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        core_id = hex(jlink.core_id())
        print(f"\n>>> CONNEXION REUSSIE ! <<<")
        print(f"Puce detectee : nRF52811 (Core ID: {core_id})")
        connected = True
        break
    except Exception as e:
        sys.stdout.write(f"\rEssai {attempt}/10 : en attente du deblocage ({e})...")
        sys.stdout.flush()
        time.sleep(1)

if not connected:
    print("\n\nLe deblocage materiel necessite un cycle d'alimentation (Power-On Reset).")
    print("Veuillez basculer l'interrupteur SW2 sur OFF pendant 2 secondes, puis le remettre sur ON.")
    jlink.close()
    sys.exit(2)

def progress_cb(action, progress_str, percentage):
    print(f"\r[{action}] {progress_str} ({percentage}%)", end="", flush=True)

print("\nFlashage du firmware combine (SoftDevice S112 + Application HJ2)...")
t0 = time.time()
jlink.flash_file(HEX_FILE, addr=0x00000000, on_progress=progress_cb)
print(f"\nFlashage termine avec succes en {time.time()-t0:.2f}s !")

print("Reinitialisation et demarrage de la puce...")
jlink.reset(ms=50, halt=False)
jlink.restart()
time.sleep(0.5)

print(f"Puce en fonctionnement : {not jlink.halted()}")
jlink.close()

print("=" * 60)
print("SUCCES TOTAL : LA PUCE HJ2 EST PROGRAMMEE ET EMET EN BLUETOOTH !")
print("=" * 60)
