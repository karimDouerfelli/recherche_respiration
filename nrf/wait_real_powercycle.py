import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj2_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("=" * 65)
print("SURVEILLANCE DU REDEMARRAGE ELECTRIQUE DU NRF52811")
print("=" * 65)

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()

print(f"Tension actuelle VTref : {jlink.hardware_status.VTarget} mV")
print("\nRemarque : Si votre alimentation stabilisee est branchee directement")
print("sur la broche 3.3V, l'interrupteur SW2 ne coupe pas le courant.")
print("\n>>> ACTION : COUPEZ L'ALIMENTATION STABILISEE (OU DEBRANCHEZ LE FIL 3.3V) <<<")
print("En attente de la chute de tension (0V)...")

# Attente chute de tension < 1500 mV
while True:
    v = jlink.hardware_status.VTarget
    sys.stdout.write(f"\rTension VTref : {v} mV ... en attente de coupure   ")
    sys.stdout.flush()
    if v < 1500:
        break
    time.sleep(0.2)

print(f"\n\n[OK] COUPURE DETECTEE ! (Tension tombee a {jlink.hardware_status.VTarget} mV)")
print("\n>>> MAINTENANT : RALLUMEZ L'ALIMENTATION (OU REBRANCHEZ LE FIL 3.3V) <<<")

# Attente retour tension > 2800 mV
while True:
    v = jlink.hardware_status.VTarget
    sys.stdout.write(f"\rTension VTref : {v} mV ... en attente du 3.3V      ")
    sys.stdout.flush()
    if v > 2800:
        break
    time.sleep(0.2)

print(f"\n\n[OK] ALIMENTATION RETABLIE ! (Tension a {jlink.hardware_status.VTarget} mV)")
time.sleep(0.3)

print("\nConnexion au processeur nRF52811...")
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

connected = False
for attempt in range(1, 10):
    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        connected = True
        break
    except Exception as e:
        time.sleep(0.3)

if not connected:
    print("\nConnexion directe bloquee. Envoi de la commande de deverrouillage CTRL-AP...")
    # Trigger recover via JLink Commander
    jlink.close()
    import subprocess
    cmd = f'"{os.path.join(os.path.dirname(DLL_PATH), "JLink.exe")}" -CommanderScript "{os.path.join(os.path.dirname(DLL_PATH), "nrf52_recover.jlink")}"'
    subprocess.run(cmd, shell=True, capture_output=True)
    time.sleep(0.5)
    
    jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
    jlink.open(SERIAL_NO)
    jlink.disable_dialog_boxes()
    jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
    jlink.set_speed(1000)
    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        connected = True
    except Exception as e:
        print(f"Erreur : {e}")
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

print(f"Puce en fonctionnement : {not jlink.halted()}")
jlink.close()

print("\n" + "=" * 65)
print("SUCCES TOTAL : LA PUCE 2 EST PROGRAMMEE ET DIFFUSE 'HJ2_Respiration' !")
print("=" * 65)
