import pylink
import time
import sys

DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

print("=" * 60)
print("DETECTEUR DE CONTACT CPU EN DIRECT (BASCULEZ SW2)")
print("Poussez l'interrupteur SW2 de l'autre cote (vers la droite)...")
print("=" * 60)

for i in range(1, 40):
    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        core_id = hex(jlink.core_id())
        print(f"\n\n🎉 VICTOIRE TOTALE ! LE PROCESSEUR S'EST ALLUME ! (Core ID: {core_id})")
        jlink.close()
        sys.exit(0)
    except Exception as e:
        sys.stdout.write(f"\r[{i}/40] En attente de l'allumage du CPU (SW2)... ({e})")
        sys.stdout.flush()
        time.sleep(0.5)

print("\n\nLe CPU n'est toujours pas alimente.")
jlink.close()
sys.exit(1)
