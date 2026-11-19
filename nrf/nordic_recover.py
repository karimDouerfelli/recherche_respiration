from pynrfjprog import LowLevel
import sys

print("Initializing Nordic pynrfjprog API for NRF52...")
api = LowLevel.API(LowLevel.DeviceFamily.NRF52)
api.open()

print("Connecting to J-Link EDU Mini (801013890)...")
api.connect_to_emu_with_snr(801013890)

print("Executing official Nordic recover (ERASEALL + unlock UICR + POR)...")
try:
    api.recover()
    print("SUCCESS: Nordic recover completed!")
except Exception as e:
    print(f"Recover error: {e}")
finally:
    api.close()
    print("API closed.")
