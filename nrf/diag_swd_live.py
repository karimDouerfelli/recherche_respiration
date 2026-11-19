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

print("=" * 65)
print("  MONITEUR SWD EN DIRECT & FLASHAGE AUTOMATIQUE HJ3")
print("=" * 65)
print("Appuyez doucement sur les fils / verifiez l'interrupteur SW2...")

success = False
t0 = time.time()

while time.time() - t0 < 90:
    vtref = jlink.hardware_status.VTarget
    status_str = f"VTref={vtref} mV"
    dpidr = 0
    
    for sp in [500, 100]:
        try:
            jlink.set_speed(sp)
            jlink.coresight_configure()
            dpidr = jlink.coresight_read(0, ap=False)
            if dpidr != 0:
                break
        except Exception:
            pass

    if dpidr == 0x2BA01477:
        print(f"\n>>> [CONTACT PARFAIT !] DPIDR = {hex(dpidr)} (VTarget = {vtref} mV) <<<")
        # Tentative de connexion au processeur Cortex-M4
        try:
            jlink.connect("nRF52811_xxAA", speed=500)
            core_id = hex(jlink.core_id())
            print(f">>> [PROCESSEUR ATTEINT !] Core ID: {core_id} <<<")
            success = True
            break
        except Exception as e:
            print(f"  Port DP OK mais Core en attente ({e})...")
    elif (dpidr & 0xFF) == 0x77:
        print(f"\r[FAUX CONTACT DETECTE] Signal partiel ({hex(dpidr)}) - resserrez les fils CLK/DIO/GND...", end="", flush=True)
    else:
        print(f"\r[ATTENTE CONTACT] {status_str} | Reponse: {hex(dpidr)}...", end="", flush=True)

    time.sleep(0.3)

if not success:
    print("\nSession terminee sans flashage.")
    jlink.close()
    sys.exit(1)

print("\n" + "=" * 65)
print("LANCEMENT IMMEDIAT DU FLASHAGE DE HJ3_Respiration...")
print("=" * 65)

def progress_cb(action, progress_str, percentage):
    print(f"\r[{action}] {progress_str} ({percentage}%)", end="", flush=True)

t_flash = time.time()
jlink.flash_file(HEX_FILE, addr=0x00000000, on_progress=progress_cb)
print(f"\nFlashage termine en {time.time()-t_flash:.2f}s !")

print("Reinitialisation de la puce...")
jlink.reset(ms=50, halt=False)
jlink.restart()
time.sleep(0.5)
print(f"Puce en cours d'execution : {not jlink.halted()}")
jlink.close()

print("\n" + "=" * 65)
print("SUCCES TOTAL : LA PUCE 3 (HJ3) EST FLASHEE ET EMET 'HJ3_Respiration' !")
print("=" * 65)
