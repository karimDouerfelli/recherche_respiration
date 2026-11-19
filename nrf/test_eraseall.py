import pylink
import time

DLL_PATH = r"C:\Users\kaoue67\tools\JLink\JLink_x64.dll"
SERIAL_NO = 801013890

jlink = pylink.JLink(lib=pylink.library.Library(DLL_PATH))
jlink.open(SERIAL_NO)
jlink.disable_dialog_boxes()
jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
jlink.set_speed(500)

print(f"Target Voltage: {jlink.hardware_status.VTarget} mV")

# SWD Select sequence
jlink.swd_sync()

# Power up debug domain (DP reg 1 = CTRL/STAT)
jlink.swd_write32(1, 0x50000000, ap=False)
dp_ctrl = jlink.swd_read32(1, ap=False)
print(f"DP CTRL/STAT: {hex(dp_ctrl)}")

# Select AP 1 (CTRL-AP), Bank 0 (DP reg 2 = SELECT)
jlink.swd_write32(2, 0x01000000, ap=False)

# Trigger ERASEALL (AP reg 1 = offset 0x04)
print("Triggering ERASEALL via CTRL-AP...")
jlink.swd_write32(1, 0x00000001, ap=True)

# Monitor ERASEALLSTATUS (AP reg 2 = offset 0x08)
t0 = time.time()
print("Waiting for ERASEALL to complete...")
while time.time() - t0 < 10.0:
    # Read AP reg 2
    jlink.swd_read32(2, ap=True)
    status = jlink.swd_read32(3, ap=False)  # RDBUFF
    print(f"ERASEALLSTATUS: {status} (elapsed: {time.time()-t0:.2f}s)")
    if status == 0 and time.time() - t0 > 0.5:
        print("ERASEALL finished successfully!")
        break
    time.sleep(0.5)

# Check APPROTECTSTATUS (AP reg 3 = offset 0x0C)
jlink.swd_read32(3, ap=True)
approtect = jlink.swd_read32(3, ap=False)
print(f"APPROTECTSTATUS: {approtect} (0=protected, 1=unprotected)")

jlink.close()
print("Done.")
