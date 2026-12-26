"""Build the standalone IMU recorder firmware for substep 1.2.1 with Vitis.

Run with Vitis on PATH (source Vitis/settings64.sh first):
    vitis -s recording/build_recorder.py

Workspace: recording/vitis (separate from the final vitis/ workspace)
  recorder_platform : platform component from recording/hw/design_1_wrapper.xsa
                      (legacy first-attempt bitstream, standalone domain on
                      ps7_cortexa9_0, gcc)
  recorder_app      : application component with recording/firmware/recorder_fw.c
                      + protocol.h
Outputs: recording/vitis/recorder_platform/export/recorder_platform/recorder_platform.xpfm
         recording/vitis/recorder_app/build/recorder_app.elf
"""
import glob
import os
import vitis

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.join(HERE, "vitis")
XSA = os.path.join(HERE, "hw", "design_1_wrapper.xsa")
FW_DIR = os.path.join(HERE, "firmware")
FW_FILES = ["recorder_fw.c", "protocol.h"]
PLAT_NAME = "recorder_platform"
APP_NAME = "recorder_app"
DOMAIN = "standalone_ps7_cortexa9_0"


def log(*a):
    print("[build_recorder]", *a, flush=True)


client = vitis.create_client()
try:
    client.set_workspace(WS)
except Exception as e:
    log("set_workspace:", e)
    client.update_workspace(WS)

# ---------------- platform ----------------
plat = None
try:
    plat = client.get_component(name=PLAT_NAME)
except Exception as e:
    log("no existing platform:", e)
if plat is None:
    if not os.path.exists(XSA):
        raise SystemExit(f"missing XSA {XSA}")
    log("creating platform", PLAT_NAME, "from", XSA)
    plat = client.create_platform_component(
        name=PLAT_NAME,
        hw_design=XSA,
        desc="PYNQ-Z2 IMU recorder platform (legacy design_1, PS7 + PL IMU acquisition)",
        os="standalone",
        cpu="ps7_cortexa9_0",
        domain_name=DOMAIN,
        template="empty_application",
        compiler="gcc",
    )
else:
    log("platform exists; updating hardware description from XSA")
    try:
        plat.update_hw(hw_design=XSA)
    except Exception as e:
        log("update_hw skipped:", e)

log("building platform...")
plat.build()
plat.report()
log("platform report done")
xpfm = os.path.join(WS, PLAT_NAME, "export", PLAT_NAME, PLAT_NAME + ".xpfm")
if not os.path.exists(xpfm):
    cands = glob.glob(os.path.join(WS, PLAT_NAME, "export", "**", "*.xpfm"), recursive=True)
    if cands:
        xpfm = cands[0]
    else:
        raise SystemExit("platform xpfm not found after build")
log("xpfm:", xpfm)

# ---------------- app ----------------
app = None
try:
    app = client.get_component(name=APP_NAME)
except Exception as e:
    log("no existing app:", e)
if app is None:
    log("creating app", APP_NAME)
    app = client.create_app_component(
        name=APP_NAME,
        platform=xpfm,
        domain=DOMAIN,
        template="empty_application",
    )
else:
    log("app exists")

try:
    existing = app.get_files() if hasattr(app, "get_files") else []
except Exception:
    existing = []
to_remove = [f for f in existing if os.path.basename(f) in FW_FILES]
if to_remove:
    try:
        app.remove_files(to_remove)
    except Exception as e:
        log("remove_files:", e)
app.import_files(from_loc=FW_DIR, files=FW_FILES, dest_dir_in_cmp="")
log("imported firmware files")
try:
    app.generate_build_files()
except Exception as e:
    log("generate_build_files:", e)

log("building app...")
app.build()
print("APP_REPORT_BEGIN")
app.report()
print("APP_REPORT_END")
elf = os.path.join(WS, APP_NAME, "build", APP_NAME + ".elf")
log(elf, "exists" if os.path.exists(elf) else "MISSING")
vitis.dispose()
log("DONE")
