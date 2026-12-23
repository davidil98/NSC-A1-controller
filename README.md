# BAMS Controller — NSC-A1 Python Driver

Pure-Python driver for the **Newmark Systems NSC-A1** single-axis stepper motor
controller (rebaded ARCUS Performax). Talks directly to USB bulk endpoints using
`pyusb` — no vendor DLL, no Windows, no QuickMotion.

## Hardware

- NSC-A1 stepper motor controller + driver
- +24 VDC power supply (motor side)
- USB 2.0 cable (data-capable, not charge-only)
- Linux host (tested on Raspberry Pi, Debian-based)

USB identifiers (lsusb):

```
Bus 001 Device 004: ID 1589:a101 ARCUS Arcus-USB
```

And verify status:

```bash
dmesg | grep -iE '1589|a101' 
```

You should found there's no virtual serial port like /dev/ttyACM0, this is the start point to work with this driver.

```
[ 8076.248766] usb 1-2: New USB device found, idVendor=1589, idProduct=a101, bcdDevice= 1.00
```

## Installation

System packages (Fedora/Debian/Ubuntu/Raspbian):

```bash
#--for Debian/Ubuntu/Raspbian--
sudo apt install tshark
#--for Fedora--
sudo dnf install wireshark-cli

#For all systems
sudo modprobe usbmon
```

udev rule (one-time, lets any local user access the device without `sudo`):

```bash
./scripts/install_udev_rule.sh
```

This installs `/etc/udev/rules.d/99-arcus-nsc.rules` with `MODE="0666"`,
reloads the udev rules and triggers USB devices. Reconnect the NSC-A1 after
running it.

Manual equivalent:

```bash
sudo tee /etc/udev/rules.d/99-arcus-nsc.rules <<'EOF'
SUBSYSTEM=="usb", ATTR{idVendor}=="1589", ATTR{idProduct}=="a101", MODE="0666"
EOF
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Verify changes

```bash
ls -l /dev/bus/usb/*/*
```

Python environment (two supported options)

The project needs two Python packages: `pyusb` (driver) and `PyQt5` (GUI). With
conda, `libusb` is installed automatically; with uv/pip you must have the system
library `libusb-1.0` (`libusb-1.0.so.0`) already installed.

### Option A — uv (recommended, lightweight)

```bash
uv sync --extra gui
```

This creates a `.venv` in the repo and uses your system Python if it is 3.10–3.13
(e.g. Puppy/Bookworm's Python 3.11). If no compatible Python is found, install one
first with `uv python install 3.12`. Verify `libusb-1.0` is present:

```bash
ldconfig -p | grep libusb-1.0
```

Run the tools with `uv run`:

```bash
uv run bams_drivers.py
uv run --extra gui examples/gui_controller.py
```

### Option B — conda

```bash
conda env create -f environment.yml
# or update an existing environment:
# conda env update -n bams_cnt -f environment.yml
conda activate bams_cnt
python bams_drivers.py
```

`environment.yml` only lists top-level dependencies, so conda selects the
correct builds for your platform (x86_64 or Raspberry Pi aarch64). If your
shell has not initialized conda, use `conda run -n bams_cnt python ...` instead
of `conda activate`.

## Quick start

CLI smoke + motion test (with the udev rule installed; no `sudo` needed):

```bash
uv run bams_drivers.py          # uv
# or, with conda activated:
python bams_drivers.py
```

The CLI does:

1. Connects and runs the vendor handshake (control transfer `0x40/0x02/0x02`)
2. Reads `VER`, `ID`, `MST`
3. Configures `LSPD=200`, `HSPD=2000`, `POL=16`, `ACC=300`, `EO=1`
4. Runs `INC`, `X+100`, waits for `MST=0`, `X-100`, waits again
5. Disables motor (`EO=0`) and releases the device

## GUI (PyQt5)

Interactive GUI for manual deposition moves (forward / back) with keyboard
shortcuts:

```bash
uv run --extra gui examples/gui_controller.py   # uv
# or, with conda activated:
python examples/gui_controller.py
```

Install the udev rule once first (`./scripts/install_udev_rule.sh`) and reconnect
the NSC-A1 so no `sudo` is needed. With conda, if `conda activate` is not
available in your shell, use `conda run -n bams_cnt python examples/gui_controller.py`.

Two tabs:

- **Configuración** — key assignment (forward / back), movement parameters
  (LSPD, HSPD, ACC, steps per move) and a connection test.
- **Movimiento y estado** — a single toggle button Conectar/Desconectar, live
  status (connection + MST) and discrete move buttons + STOP.

Each key press moves a fixed number of steps only while the window has focus and
the **Movimiento y estado** tab is active (shortcuts are disabled in
**Configuración** to avoid accidents). Keys and parameters are persisted to
`~/.config/bams_controller/config.json` (or `$XDG_CONFIG_HOME`).

## Library usage

```python
from bams import NSC_A1

with NSC_A1() as ctrl:
    # Reads
    print(ctrl.ver())        # "V241BL"
    print(ctrl.id())         # "Ace-Series-SDE"
    print(ctrl.mst())        # "0" = ready

    # Configure
    ctrl.lspd_set(200)
    ctrl.hspd_set(2000)
    ctrl.pol_set(16)
    ctrl.acc_set(300)

    # Move
    ctrl.eo = True
    ctrl.inc()
    ctrl.x(100)
    ctrl.wait_idle(timeout=30)
    ctrl.x(-100)
    ctrl.wait_idle()

    ctrl.eo = False
```

### API

`NSC_A1` is a context manager. All methods raise `NSC_A1Error` on protocol-level failures.

| Method | Returns | Purpose |
|---|---|---|
| `connect()` / `disconnect()` | — | Open / close USB session, run vendor handshake |
| `ver()` | str | Firmware version |
| `id()` | str | Product ID |
| `mst()` | str | Motor status (`0` = ready) |
| `px()` | int \| None | Position (NOT supported in V241BL firmware) |
| `ps()` | int | Pulse speed |
| `dn()` | str | Device name |
| `rt()` | str | Response type |
| `eo` (getter) | bool \| None | Motor enabled |
| `eo` (setter) | — | Enable / disable motor |
| `hspd()` / `lspd()` / `acc()` / `dec()` | int | Read speed / accel params |
| `hspd_set(v)` / `lspd_set(v)` / `acc_set(v)` / `dec_set(v)` | — | Write params |
| `px_set(v)` | — | Set current position |
| `abs()` / `inc()` | — | Switch to absolute / incremental mode |
| `x(pos)` | — | Move (absolute if ABS, relative if INC) |
| `stop()` / `abort()` | — | Ramp stop / immediate stop |
| `jog_pos()` / `jog_neg()` | — | Continuous jog |
| `home_pos()` / `home_neg()` | — | Home routines |
| `wait_idle(timeout=30)` | bool | Block until MST == 0 |
| `send_recv(cmd, retries=3)` | str \| None | Low-level send / receive |

## Protocol details

The driver talks to two bulk endpoints (EP 2 OUT, EP 2 IN) at 64 bytes per packet.
Commands are ASCII in upper-case, terminated by `\r`, padded with `\x00`:

```
56 45 52 0D 00 00 ...   = "VER\r" + null padding (64 bytes total)
```

Responses are also 64 bytes with `\x00` padding. The device reuses its buffer, so
spurious bytes from previous responses can leak in — strip on the first `\x00`.

### The handshake (critical)

The `PerformaxCom.dll` performs a vendor-specific control transfer right after
claiming interface 0. **Without it, the firmware ignores every bulk command.**
The handshake is *not* documented in the NSC-A1 user manual.

```
1. claim_interface(0)
2. ctrl_transfer(bmRequestType=0x40, bRequest=0x02,
                 wValue=0x02, wIndex=0, data=empty)   # OPEN
3. (optional) ctrl_transfer(... wValue=0x01)            # FLUSH
... bulk transfers ...
N. ctrl_transfer(... wValue=0x04)                      # CLOSE
N+1. release_interface(0)
```

`wValue` codes (`bRequest=0x02`, `wIndex=0`):

| `wValue` | Meaning |
|---|---|
| `0x01` | Flush buffers (`fnPerformaxComFlush`) |
| `0x02` | Open / handshake (`fnPerformaxComOpen`) |
| `0x04` | Close (`fnPerformaxComClose`) |

The Linux driver source in `ArcusPerformaxDriver.c` is the authoritative reference
for this handshake — it implements the same DLL API using libusb.

## Known limitations

This is firmware **V241BL** of the NSC-A1. Several commands listed in the manual
return `?CMD` (command not recognized):

- `PX` / `EO` / `POL` / `HSPD` / `LSPD` / `ACC` / `DEC` / `DN` (reads)
- Reads may start failing after many open/close cycles. **Power cycle** of the
  +24 VDC (5–10 s off, then back on) restores normal behaviour.
- `VER` (firmware version) sometimes needs at least one *write* to be sent first
  before it answers. The CLI test sends `LSPD=` etc. before any read for this
  reason.

If `?CMD` responses appear mid-session: stop, power cycle, retry.

## Troubleshooting

**Device not found**

```bash
lsusb | grep 1589
```

If missing: check USB cable (data-capable, not charge-only), check the +24 VDC
LED on the NSC-A1.

**Permission denied on `/dev/bus/usb/...`**

Install/reload the udev rule, reconnect the device and check permissions:

```bash
./scripts/install_udev_rule.sh
ls -l /dev/bus/usb/*/*
```

The NSC-A1 device should show `crw-rw-rw-`. Do not run the GUI with `sudo`:
it changes `HOME` and `PATH`, which breaks environment resolution (uv `.venv`
or conda), display access and configuration saving.

**Wrong Python / missing `PyQt5` or `usb`**

```bash
uv run python -c "import usb, PyQt5; print('OK')"   # uv
# or, with conda activated:
python -c "import usb, PyQt5; print('OK')"
```

With conda, `which python` should point inside the `bams_cnt` environment; with
uv, `uv run python` uses the repo `.venv`.

**GUI does not start (`Could not load the Qt platform plugin "xcb"`)**

The pip `PyQt5` wheel bundles Qt5 but links against some system X11 libraries
that a minimal Linux may lack. Diagnose with:

```bash
QT_DEBUG_PLUGINS=1 uv run --extra gui examples/gui_controller.py
ldd .venv/lib/python3.11/site-packages/PyQt5/Qt5/plugins/platforms/libqxcb.so | grep "not found"
```

Then install the missing libraries with your package manager, e.g. on Debian /
Puppy (PPM): `libxkbcommon-x11-0`, `libxcb-xinerama0`, `libxcb-icccm4`,
`libxcb-image0`, `libxcb-keysyms1`, `libxcb-render-util0`, `libxcb-shape0`,
`libxcb-xkb1`, `libegl1`.

**Firmware stops responding after many tests**

Power cycle the NSC-A1 (turn +24 VDC off for ~10 s, back on). Do not skip this —
V241BL loses state quickly under repeated open/close.

**Capture USB traffic for debugging**

```bash
./capture_usbmon.py -t 25 -o /tmp/nsc.pcap
tshark -r /tmp/nsc.pcap -V | less
```

The capture script wraps `tshark` on `usbmon` and runs `bams_drivers.py` in
parallel so you can see exactly which bytes are exchanged.

## Project layout

```
bams_controller/
├── bams/                 # reusable library
│   ├── __init__.py       # exports NSC_A1, NSC_A1Error
│   ├── driver.py         # NSC_A1 class + vendor handshake
│   └── commands.py       # command strings and constants
├── bams_drivers.py       # CLI: smoke test + motion test
├── capture_usbmon.py     # USB traffic capture helper
├── docs/                 # NSC-A1 manual
├── exe_files/            # NOT in git — fetch via scripts/fetch_vendor_files.sh
├── scripts/
│   ├── fetch_vendor_files.sh
│   ├── install_udev_rule.sh
│   └── 99-arcus-nsc.rules
└── README.md             # this file
```

### Vendor binaries

`exe_files/` is git-ignored. The repo runs without it, but if you want the
Windows installers and the full vendor Sample-Source-Code for reference:

```bash
./scripts/fetch_vendor_files.sh           # download + verify SHA256
./scripts/fetch_vendor_files.sh --verify  # verify only
./scripts/fetch_vendor_files.sh --clean   # remove fetched files
```

Fetched files:

| File | Source | Size |
|---|---|---|
| `Performax USB Setup 4.01.3.exe` | Newmark Systems | 12 MB |
| `QuickMotion_NSC-A1_Setup_1.0.2.exe` | Newmark Systems | 6 MB |
| `Sample-Source-Code.zip` | Newmark Systems (extracts into `exe_files/Sample-Source-Code/`) | 2.6 MB |
| `NSC-A1.STEP` | Newmark Systems (CAD, from `NSC-A1.zip`) | 2.7 MB |

## References

- `docs/NSC-A1_Manual_Rev_1.3.0.pdf` — vendor manual
- `exe_files/Sample-Source-Code/Sample Code/Performax_Linux_Driver_104/ArcusPerformaxDriver.c` — Linux driver source (key reference)
- `exe_files/Sample-Source-Code/Sample Code/PerformaxCom.h` — DLL API
- Newmark Systems product page: https://www.newmarksystems.com/motion-controllers/nsc-a1/
- ARCUS Performax framework: https://www.arcus.com/

## License

For internal use at the BAMS lab. The vendor sample code in `exe_files/` is the
property of ARCUS Technology / Newmark Systems Inc. — refer to its license file
in `ArcusPerformaxDriver.lic`.