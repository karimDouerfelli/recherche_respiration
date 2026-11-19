from pynrfjprog import HighLevel
import time

DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

print("Initializing HighLevel API...")
api = HighLevel.API()
api.open()

print("Opening DebugProbe with speed=1000 kHz...")
try:
    with HighLevel.DebugProbe(api, snr=SERIAL_NO, clock_speed=1000, jlink_arm_dll_path=DLL_PATH) as probe:
        print("Probe opened!")
        print("Executing probe.recover()...")
        t0 = time.time()
        probe.recover()
        print(f"Recover SUCCEEDED in {time.time()-t0:.2f}s!")
except Exception as e:
    print(f"Error: {e}")
finally:
    api.close()
    print("API closed.")
