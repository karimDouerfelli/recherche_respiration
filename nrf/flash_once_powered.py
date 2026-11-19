import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj2_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

if not os.path.exists(HEX_FILE):
    print("Fichier HEX introuvable :", HEX_FILE)
    sys.exit(1)

print("=" * 65)
print("EN ATTENTE DE LA RECONNEXION DU 3.3V POUR FLASHER (HJ2)")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()

print(f"Tension actuelle VTref : {jlink.hardware_status.VTarget} mV (Carte actuellement hors tension)")
print("\n>>> REBRANCHEZ LE FIL ROUGE 3.3V (OU RALLUMEZ L'ALIMENTATION) MAINTENANT ! <<<")

# Attente de la tension 3.3V
while True:
    v = jlink.hardware_status.VTarget
    if v > 2800:
        break
    time.sleep(0.1)

print(f"\n[OK] TENSION 3.3V DETECTEE ({jlink.hardware_status.VTarget} mV) !")
time.sleep(0.5)

print("\nInitialisation de l'interface SWD (1000 kHz)...")
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

print("Connexion au processeur nRF52811...")
connected = False
for attempt in range(1, 15):
    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        connected = True
        break
    except Exception as e:
        time.sleep(0.3)

if not connected:
    print(f"\nErreur de connexion : {e}")
    jlink.close()
    sys.exit(1)

core_id = hex(jlink.core_id())
print("\n" + "=" * 65)
print(f"🎉 VICTOIRE TOTALE ! CONNECTE AU NRF52811 (Core ID: {core_id}) !")
print("=" * 65)

def progress_cb(action, progress_str, percentage):
    print(f"\r[{action}] {progress_str} ({percentage}%)", end="", flush=True)

print("\nFlashage du firmware combine (SoftDevice S112 + Application HJ2)...")
t0 = time.time()
jlink.flash_file(HEX_FILE, addr=0x00000000, on_progress=progress_cb)
print(f"\nFlashage termine avec succes en {time.time()-t0:.2f}s !")

print("Reinitialisation et lancement de la puce...")
jlink.reset(ms=50, halt=False)
jlink.restart()
time.sleep(0.5)

print(f"Puce en fonctionnement : {not jlink.halted()}")
jlink.close()

print("\n" + "=" * 65)
print("SUCCES TOTAL : LA PUCE 2 EST FLASHEE ET DIFFUSE 'HJ2_Respiration' !")
print("=" * 65)
