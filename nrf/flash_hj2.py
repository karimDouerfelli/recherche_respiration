from pynrfjprog import LowLevel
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
print("DEVERROUILLAGE OFFICIEL NORDIC ET FLASHAGE (PUCE 2 - HJ2)")
print(f"Fichier : {HEX_FILE} ({os.path.getsize(HEX_FILE)} octets)")
print("=" * 65)

# Verification initiale de la tension
jlink_test = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink_test.open(SERIAL_NO)
vtref = jlink_test.hardware_status.VTarget
jlink_test.close()
print(f"Tension VTref detectee : {vtref} mV")

if vtref < 1800:
    print("ATTENTION : La carte est hors tension. Rebranchez le 3.3V.")
    sys.exit(1)

# Etape 1 : Boucle de recover Nordic
print("\n" + "#" * 65)
print(">>> ACTION : BASCULEZ L'ALIMENTATION SUR OFF PUIS SUR ON (1-2 sec) <<<")
print("    (Le script Nordic attend le redemarrage electrique pour deprotéger)")
print("#" * 65 + "\n")

api = LowLevel.API(LowLevel.DeviceFamily.NRF52, jlink_arm_dll_path=DLL_PATH)
api.open()

success = False
for attempt in range(1, 6):
    print(f"\n[Essai {attempt}/5] Execution de api.recover() (en attente d'extinction/rallumage)...")
    try:
        api.connect_to_emu_with_snr(SERIAL_NO, jlink_speed_khz=500)
        api.recover()
        print(f"\n🎉 VICTOIRE ! RECUPERATION NORDIC REUSSIE A L'ESSAI {attempt} !")
        success = True
        break
    except Exception as e:
        print(f"  Resultat de l'essai {attempt} : {e}")
        try:
            api.disconnect_from_emu()
        except:
            pass
        time.sleep(1)

api.close()

if not success:
    print("\nEchec des 5 tentatives de recover.")
    print("Veuillez verifier que vous coupez bien l'alimentation pendant qu'un essai tourne.")
    sys.exit(1)

# Etape 2 : Flashage du firmware
print("\n[ETAPE 2/2] Connexion au nRF52811 et flashage du firmware...")
time.sleep(0.5)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

jlink.connect("nRF52811_xxAA", speed=1000)
core_id = hex(jlink.core_id())
print(f"Connecte avec succes ! Core ID: {core_id}")

def progress_cb(action, progress_str, percentage):
    print(f"\r[{action}] {progress_str} ({percentage}%)", end="", flush=True)

print("Flashage de la memoire (SoftDevice S112 + Application HJ2)...")
t0 = time.time()
jlink.flash_file(HEX_FILE, addr=0x00000000, on_progress=progress_cb)
print(f"\nFlashage termine avec succes en {time.time()-t0:.2f}s !")

print("Reinitialisation et demarrage...")
jlink.reset(ms=50, halt=False)
jlink.restart()
time.sleep(0.5)

print(f"Puce en cours d'execution : {not jlink.halted()}")
jlink.close()

print("\n" + "=" * 65)
print("SUCCES TOTAL : LA PUCE 2 EST FLASHEE ET EMET 'HJ2_Respiration' !")
print("=" * 65)
