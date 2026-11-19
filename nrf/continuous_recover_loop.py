from pynrfjprog import LowLevel
import time
import sys

DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("=" * 60)
print("BOUCLE DE RECUPERATION AUTOMATIQUE NORDIC (RECOVER LOOP)")
print("=" * 60)

print("\nLe script va tenter la recuperation Nordic en continu.")
print(">>> BASCULEZ L'ALIMENTATION SUR OFF PUIS SUR ON (ou debranchez/rebranchez 3.3V) <<<")
print("Le script attendra que la puce redemarre pendant l'operation...\n")

api = LowLevel.API(LowLevel.DeviceFamily.NRF52, jlink_arm_dll_path=DLL_PATH)
api.open()

success = False
for attempt in range(1, 10):
    try:
        sys.stdout.write(f"\r[Essai {attempt}/10] Tentative de recover Nordic en cours...")
        sys.stdout.flush()
        api.connect_to_emu_with_snr(SERIAL_NO, jlink_speed_khz=500)
        api.recover()
        print(f"\n\n🎉 VICTOIRE ! RECOVER NORDIC REUSSI A L'ESSAI {attempt} !")
        success = True
        break
    except Exception as e:
        sys.stdout.write(f" (echec: {e})")
        sys.stdout.flush()
        try:
            api.disconnect_from_emu()
        except:
            pass
        time.sleep(1)

api.close()

if success:
    print("\nPuce deverrouillee avec succes !")
    sys.exit(0)
else:
    print("\nEchec de la boucle de recover.")
    sys.exit(1)
