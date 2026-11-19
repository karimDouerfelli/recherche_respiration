from pynrfjprog import LowLevel
import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj2_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("=" * 60)
print("DEVERROUILLAGE ET FLASHAGE NRF52811 (PUCE 2 - HJ2)")
print("=" * 60)

def log_cb(record):
    msg = record.getMessage()
    if "Encountered error" not in msg:
        print(f"  [Nordic DLL] {msg}")

print("\n[ETAPE 1/2] Preparation du deverrouillage de la puce...")
api = LowLevel.API(LowLevel.DeviceFamily.NRF52, jlink_arm_dll_path=DLL_PATH, log_str_cb=log_cb)
api.open()
api.connect_to_emu_with_snr(SERIAL_NO, jlink_speed_khz=500)

print("\n" + "#" * 60)
print(">>> ATTENTION : ACTION REQUISE PENDANT L'OPERATION <<<")
print("Quand le message 'ACTION :' apparait ci-dessous,")
print("BASCULEZ L'INTERRUPTEUR SW2 SUR OFF PUIS SUR ON (1 seconde) !")
print("#" * 60 + "\n")

time.sleep(1)
print("ACTION : ETEIGNEZ ET RALLUMEZ SW2 MAINTENANT (OFF -> ON) !")
print("En attente de la reponse du processeur (10 secondes max)...")

unlocked = False
try:
    api.recover()
    unlocked = True
    print("\n🎉 BRAVO ! DEVERROUILLAGE NORDIC REUSSI A 100% !")
except Exception as e:
    print(f"\nTentative recover terminee : {e}")
finally:
    api.close()

if not unlocked:
    print("\nLe deblocage n'a pas capture le redemarrage electrique.")
    print("Veuillez relancer le script et basculer SW2 OFF puis ON.")
    sys.exit(1)

print("\n[ETAPE 2/2] Connexion et flashage du firmware HJ2_Respiration...")
jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

jlink.connect("nRF52811_xxAA", speed=1000)
print(f"Connecte au Cortex-M4 ! Core ID: {hex(jlink.core_id())}")

def progress_cb(action, progress_str, percentage):
    print(f"\r[{action}] {progress_str} ({percentage}%)", end="", flush=True)

print("Flashage de la memoire (SoftDevice S112 + Application)...")
t0 = time.time()
jlink.flash_file(HEX_FILE, addr=0x00000000, on_progress=progress_cb)
print(f"\nFlashage termine avec succes en {time.time()-t0:.2f}s !")

print("Reinitialisation et lancement...")
jlink.reset(ms=50, halt=False)
jlink.restart()
time.sleep(0.5)

print(f"Puce en marche : {not jlink.halted()}")
jlink.close()

print("\n" + "=" * 60)
print("SUCCES TOTAL : LA NOUVELLE PUCE EST PROGRAMMEE ET DIFFUSE HJ2_Respiration !")
print("=" * 60)
