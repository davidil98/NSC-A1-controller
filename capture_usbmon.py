import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

import usb.core


VID = 0x1589
PID = 0xA101


def check_tshark():
    path = shutil.which("tshark")
    if path is None:
        print("[X] tshark no encontrado.")
        print("    Instálalo con:")
        print("      sudo apt install tshark        # Debian/Ubuntu/Puppy")
        print("      sudo dnf install wireshark-cli # Fedora")
        print("    (tshark es una herramienta del sistema; no se instala con uv)")
        print("    Durante la instalación en Debian/Ubuntu, responde 'yes' a")
        print("    permitir que no-root capture (dumpcap con setuid).")
        sys.exit(1)
    print(f"[OK] tshark: {path}")
    return path


def check_usbmon():
    result = subprocess.run(["lsmod"], capture_output=True, text=True)
    if "usbmon" not in result.stdout:
        print("[!] usbmon no está cargado. Intentando modprobe...")
        r = subprocess.run(["sudo", "modprobe", "usbmon"], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"[X] No pude cargar usbmon: {r.stderr.strip()}")
            print("    Ejecuta: sudo modprobe usbmon")
            sys.exit(1)
    print("[OK] usbmon cargado")


def detectar_bus():
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        raise SystemExit("[X] NSC-A1 no encontrada. ¿Está conectada y encendida?")
    dev_addr = f"{dev.bus}.{dev.address}"
    print(f"[OK] NSC-A1 detectada en bus={dev.bus}, addr={dev.address} ({dev_addr})")
    return dev.bus, dev_addr


def lanzar_tshark(bus, pcap_path):
    iface = f"usbmon{bus}"
    cmd = [
        "tshark",
        "-i", iface,
        "-w", str(pcap_path),
    ]
    print(f"[run] {' '.join(cmd)}")
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def correr_driver(timeout):
    print("\n[run] Ejecutando bams_drivers.py (Ctrl+C para detener antes)\n")
    return subprocess.Popen(
        [sys.executable, "bams_drivers.py"],
        stdout=None,
        stderr=None,
    )


def esperar_y_resumir(pcap_path, tshark, driver, dev_addr, max_wait=None):
    try:
        if max_wait:
            driver.wait(timeout=max_wait)
        else:
            driver.wait()
    except KeyboardInterrupt:
        print("\n[!] Ctrl+C: terminando driver y tshark...")
    finally:
        if driver.poll() is None:
            driver.terminate()
            try:
                driver.wait(timeout=5)
            except subprocess.TimeoutExpired:
                driver.kill()
        if tshark.poll() is None:
            tshark.terminate()
            try:
                tshark.wait(timeout=5)
            except subprocess.TimeoutExpired:
                tshark.kill()

    print("\n" + "=" * 70)
    print("Resumen de captura")
    print("=" * 70)

    if not pcap_path.exists() or pcap_path.stat().st_size == 0:
        print(f"[X] {pcap_path} está vacío o no existe.")
        return

    print(f"[OK] Captura: {pcap_path} ({pcap_path.stat().st_size} bytes)")

    resumen = subprocess.run(
        [
            "tshark", "-r", str(pcap_path),
            "-Y",
            f"usb.transfer_type == 0x03 && (usb.src contains \"{dev_addr}.\" || usb.dst contains \"{dev_addr}.\")",
            "-T", "fields",
            "-e", "frame.number",
            "-e", "frame.time_relative",
            "-e", "usb.endpoint_address.direction",
            "-e", "usb.data_len",
            "-e", "usb.capdata",
        ],
        capture_output=True, text=True,
    )
    if resumen.returncode != 0:
        print(f"[!] tshark no pudo resumir: {resumen.stderr.strip()}")
        return

    lineas = [l for l in resumen.stdout.strip().splitlines() if l]
    outs = [l for l in lineas if l.split("\t")[2] == "0"]
    ins = [l for l in lineas if l.split("\t")[2] == "1"]
    print(f"    Bulk OUT (host -> device): {len(outs)} paquetes")
    print(f"    Bulk IN  (device -> host): {len(ins)} paquetes")

    if outs:
        print()
        print("    Primeros bytes enviados (host -> device):")
        for l in outs[:6]:
            _, t, _, dlen, data = l.split("\t", 4)
            payload = bytes.fromhex(data).split(b"\x00", 1)[0].decode("ascii", errors="replace") if data else ""
            print(f"      frame {l.split(chr(9))[0]:>3}  t={float(t):6.3f}s  len={dlen}  payload={payload!r}")

    print()
    print("Para inspeccionar:")
    print(f"  tshark -r {pcap_path} -Y 'usb.src contains \"{dev_addr}.\" || usb.dst contains \"{dev_addr}.\"' -V | less")
    print(f"  wireshark {pcap_path} &")


def main():
    parser = argparse.ArgumentParser(description="Captura tráfico USB del NSC-A1 con usbmon.")
    parser.add_argument("-o", "--output", default="captura_nsc_a1.pcap", help="Archivo .pcap de salida")
    parser.add_argument("-t", "--timeout", type=float, default=None, help="Segundos a esperar antes de cortar")
    parser.add_argument("--no-driver", action="store_true", help="No lanzar bams_drivers.py (captura manual)")
    args = parser.parse_args()

    check_tshark()
    check_usbmon()
    bus, dev_addr = detectar_bus()

    pcap_path = Path(args.output).resolve()

    if pcap_path.exists():
        print(f"[i] {pcap_path} existe; será sobrescrito.")
        pcap_path.unlink()

    tshark = lanzar_tshark(bus, pcap_path)
    time.sleep(1.0)

    if tshark.poll() is not None:
        _, err = tshark.communicate()
        print(f"[X] tshark murió al arrancar: {err.strip()}")
        sys.exit(1)

    if args.no_driver:
        print("\n[i] Modo --no-driver: captura activa. Ctrl+C para detener.")
        try:
            tshark.wait()
        except KeyboardInterrupt:
            tshark.terminate()
            tshark.wait()
        print(f"\n[OK] Captura guardada en {pcap_path}")
        return

    driver = correr_driver(args.timeout)
    esperar_y_resumir(pcap_path, tshark, driver, dev_addr, args.timeout)


if __name__ == "__main__":
    main()
