import pylink
import time
import os
import sys

HEX_FILE = r"C:\Users\kaoue67\recherche_respiration\nrf52811_hj3_combined.hex"
DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

print("Ecoute en continu... (Bascule l'interrupteur SW2 ou touche le fil d'alim)")
t0 = time.time()
connected = False
while time.time() - t0 < 60.0:
    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        connected = True
        print(f"\n🎉 CONNECTE AU PROCESSEUR ! Core ID : {hex(jlink.core_id())}")
        break
    except Exception:
        print(".", end="", flush=True)
        time.sleep(0.5)

if connected:
    print("FLASHAGE EN COURS...")
    def prog(a, s, p):
        print(f"\rProgression: {p}%", end="", flush=True)
    jlink.flash_file(HEX_FILE, 0, on_progress=prog)
    print("\nFLASHAGE REUSSI !")
    jlink.reset(50, False)
    jlink.restart()
    print("Redemarre avec succes !")
else:
    print("\nToujours pas connecte.")
jlink.close()
