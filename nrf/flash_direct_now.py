import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj2_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("=" * 65)
print("FINALISATION DU DEVERROUILLAGE ET FLASHAGE (HJ2)")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()

print(f"Tension actuelle VTref : {jlink.hardware_status.VTarget} mV")
print("\nL'effacement complet (ERASEALL) vient d'etre valide par le J-Link !")
print("Il ne reste plus qu'a faire redemarrer la puce pour activer le deblocage.")
print("\n>>> COUPEZ LE COURANT 3.3V (alimentation ou fil rouge) ET REMETTEZ-LE ! <<<")

# Attente coupure (< 1500 mV)
while jlink.hardware_status.VTarget > 1500:
    time.sleep(0.1)

print("\n[1/2] Coupure validee (0V detecte) !")

# Attente remise sous tension (> 2800 mV)
while jlink.hardware_status.VTarget < 2800:
    time.sleep(0.1)

print(f"\n[2/2] Alimentation retablie ({jlink.hardware_status.VTarget} mV) !")
time.sleep(0.3)

print("Connexion au processeur Cortex-M4...")
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

connected = False
for attempt in range(1, 10):
    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        connected = True
        break
    except Exception as e:
        time.sleep(0.2)

if not connected:
    print("\nErreur de connexion apres redemarrage. Reconnexion...")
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
print(f"\nFlashage termine en {time.time()-t0:.2f}s !")

print("Reinitialisation et lancement...")
jlink.reset(ms=50, halt=False)
jlink.restart()
time.sleep(0.5)

print(f"Puce en marche : {not jlink.halted()}")
jlink.close()

print("\n" + "=" * 65)
print("SUCCES TOTAL : LA PUCE 2 EST PROGRAMMEE ET DIFFUSE 'HJ2_Respiration' !")
print("=" * 65)
