from pynrfjprog import LowLevel
import sys

DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

def log_cb(record):
    print(f"[NRFJPROG] {record.getMessage()}", flush=True)

print("Opening API with log_cb...")
api = LowLevel.API(LowLevel.DeviceFamily.NRF52, jlink_arm_dll_path=DLL_PATH, log_str_cb=log_cb)
api.open()

print("Connecting to emulator with speed=500 kHz...")
api.connect_to_emu_with_snr(SERIAL_NO, jlink_speed_khz=500)

print("Calling api.recover()...")
try:
    api.recover()
    print("RECOVER SUCCESSFUL!")
except Exception as e:
    print("Recover error:", e)
finally:
    api.close()
    print("Done.")
