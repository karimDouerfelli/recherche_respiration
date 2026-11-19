import pylink
import time
import sys

dll_path = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
jlink = pylink.JLink(lib=pylink.library.Library(dll_path))
jlink.open(801013890)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(1000)

print("=" * 60)
print("TESTEUR DE CONTACT SWD EN DIRECT (Boucle de test)")
print("Connectez vos 4 fils (VTref, GND, CLK1, DIO1) et allumez SW2...")
print("=" * 60)

for attempt in range(1, 21):
    vtref = jlink.hardware_status.VTarget
    sys.stdout.write(f"\r[{attempt}/20] Tension VTref: {vtref} mV | Test contact SWD...")
    sys.stdout.flush()

    if vtref < 1800:
        time.sleep(1)
        continue

    try:
        jlink.connect("nRF52811_xxAA", speed=1000)
        core_id = hex(jlink.core_id())
        print(f"\n\n🎉 CONTACT RÉUSSI ! Puce nRF52811 détectée ! (Core ID: {core_id})")
        jlink.close()
        sys.exit(0)
    except Exception:
        # Tentative avec unlock si protégée
        try:
            jlink.exec_command("Device = nRF52811_xxAA")
            jlink.unlock()
            jlink.connect("nRF52811_xxAA", speed=1000)
            core_id = hex(jlink.core_id())
            print(f"\n\n🎉 CONTACT ET DÉVERROUILLAGE RÉUSSIS ! (Core ID: {core_id})")
            jlink.close()
            sys.exit(0)
        except Exception:
            pass

    time.sleep(1)

print("\n\n❌ Pas de contact SWD après 20 essais.")
jlink.close()
