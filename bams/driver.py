from .commands import (
    CMD_TERMINATOR,
    CTRL_BMREQUESTTYPE,
    CTRL_BREQUEST,
    CTRL_CLOSE,
    CTRL_FLUSH,
    CTRL_OPEN,
    CTRL_WINDEX,
    INTERFACE_NUMBER,
    MOTION_POLL_S,
    MOTION_TIMEOUT_S,
    PACKET_SIZE,
    PID,
    READ_TIMEOUT_MS,
    VID,
    WRITE_TIMEOUT_MS,
)
from . import commands as cmds

import errno
import time

import usb.core
import usb.util


class NSC_A1Error(Exception):
    pass


class NSC_A1:
    """Driver para el NSC-A1 sobre USB bulk.

    El dispositivo requiere un control transfer vendor-specific (0x40/0x02/0x02)
    justo después de `claim_interface(0)`. Sin él, el firmware ignora los comandos
    bulk. Ver `bams/commands.py` para los códigos de control.
    """

    def __init__(self):
        self.dev = None
        self.ep_out = None
        self.ep_in = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()

    @staticmethod
    def _is_permission_error(exc):
        texto = str(exc).lower()
        return (
            getattr(exc, "errno", None) == errno.EACCES
            or "access denied" in texto
            or "permission denied" in texto
        )

    @classmethod
    def _translate_usb_error(cls, exc, dev=None):
        if dev is not None:
            try:
                usb.util.dispose_resources(dev)
            except Exception:
                pass
        if cls._is_permission_error(exc):
            return NSC_A1Error(
                "Permiso denegado al dispositivo USB (EACCES). "
                "Instala la regla udev con ./scripts/install_udev_rule.sh, "
                "reconecta el NSC-A1 y ejecuta sin sudo."
            )
        return NSC_A1Error(f"Error USB durante la conexión: {exc}")

    def connect(self):
        if self.dev is not None:
            raise NSC_A1Error("Ya conectado.")

        try:
            dev = usb.core.find(idVendor=VID, idProduct=PID)
        except usb.core.USBError as e:
            raise self._translate_usb_error(e) from e
        if dev is None:
            raise NSC_A1Error("No se encontró el NSC-A1.")

        try:
            print(f"[1/6] Dispositivo: bus={dev.bus}, addr={dev.address}, bcdDevice={dev.bcdDevice:#06x}")

            if dev.is_kernel_driver_active(INTERFACE_NUMBER):
                dev.detach_kernel_driver(INTERFACE_NUMBER)
                print(f"[2/6] Kernel driver desvinculado de interfaz {INTERFACE_NUMBER}")
            else:
                print("[2/6] Sin kernel driver activo")

            dev.set_configuration()
            print("[3/6] Configuración activada")

            usb.util.claim_interface(dev, INTERFACE_NUMBER)
            print(f"[4/6] Interfaz {INTERFACE_NUMBER} reclamada")

            self._vendor_control(dev, CTRL_OPEN, "OPEN")
            print("[5/6] Handshake vendor control transfer enviado")
            time.sleep(0.1)

            self._vendor_control(dev, CTRL_FLUSH, "FLUSH")
            print("[5b/6] vendor_control FLUSH enviado")

            cfg = dev.get_active_configuration()
            intf = cfg[(INTERFACE_NUMBER, 0)]

            ep_out = usb.util.find_descriptor(
                intf,
                custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT,
            )
            ep_in = usb.util.find_descriptor(
                intf,
                custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN,
            )

            if ep_out is None or ep_in is None:
                raise NSC_A1Error("Endpoints OUT o IN no encontrados.")

            print(
                f"[6/6] Endpoints: OUT=0x{ep_out.bEndpointAddress:02X} "
                f"(wMaxPacketSize={ep_out.wMaxPacketSize}, bmAttributes=0x{ep_out.bmAttributes:02X}) "
                f"IN=0x{ep_in.bEndpointAddress:02X} "
                f"(wMaxPacketSize={ep_in.wMaxPacketSize}, bmAttributes=0x{ep_in.bmAttributes:02X})"
            )

            if ep_out.wMaxPacketSize != PACKET_SIZE or ep_in.wMaxPacketSize != PACKET_SIZE:
                print(f"[!] Aviso: wMaxPacketSize != {PACKET_SIZE}")

            print("[6b/6] Drenando buffer IN (3 reads de 200ms)...")
            for _ in range(3):
                try:
                    data = bytes(ep_in.read(PACKET_SIZE, timeout=200))
                    print(f"       drain: {data[:16]!r}")
                except usb.core.USBTimeoutError:
                    print("       buffer limpio")
                    break

            self.dev = dev
            self.ep_out = ep_out
            self.ep_in = ep_in
        except usb.core.USBError as e:
            raise self._translate_usb_error(e, dev) from e
        except Exception:
            try:
                usb.util.dispose_resources(dev)
            except Exception:
                pass
            raise

    def disconnect(self):
        if self.dev is None:
            return
        try:
            self._vendor_control(self.dev, CTRL_CLOSE, "CLOSE")
        except usb.core.USBError:
            pass
        usb.util.dispose_resources(self.dev)
        self.dev = None
        self.ep_out = None
        self.ep_in = None
        print("Recursos USB liberados.")

    def _vendor_control(self, dev, wvalue, label="?"):
        try:
            dev.ctrl_transfer(
                CTRL_BMREQUESTTYPE,
                CTRL_BREQUEST,
                wvalue,
                CTRL_WINDEX,
                0,
                WRITE_TIMEOUT_MS,
            )
            print(f"       vendor_control({label}=0x{wvalue:02X}) OK")
        except usb.core.USBError as e:
            print(f"       vendor_control({label}=0x{wvalue:02X}) falló: {e}")
            raise

    def send_recv(self, cmd, retries=3, timeout=READ_TIMEOUT_MS):
        """Envía un comando ASCII y devuelve la respuesta decodificada.

        El firmware puede responder con ZLP (0 bytes) antes de la respuesta real;
        el loop de retries absorbe ese patrón. Si el firmware responde "?[cmd]"
        (comando no reconocido), se devuelve None y se imprime aviso.
        """
        if self.dev is None:
            raise NSC_A1Error("No conectado.")

        paquete = (cmd + CMD_TERMINATOR).encode("ascii").ljust(PACKET_SIZE, b"\x00")
        print(f"[OUT ] {cmd:<14} | {self._hex(paquete)}")
        self.ep_out.write(paquete)
        time.sleep(0.05)

        for intento in range(retries):
            try:
                data = bytes(self.ep_in.read(PACKET_SIZE, timeout=timeout))
                print(f"[IN  ]              | {self._hex(data)}")
                texto = data.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
                if texto:
                    if texto.startswith("?"):
                        print(f"    [!] Firmware rechazó {cmd!r}: {texto!r}")
                        return None
                    return texto
            except usb.core.USBTimeoutError:
                print(f"    [i] Intento {intento + 1}: timeout")
        return None

    @staticmethod
    def _hex(buf):
        return " ".join(f"{b:02X}" for b in buf[:16]) + ("..." if len(buf) > 16 else "")

    def ver(self):
        return self.send_recv(cmds.CMD_VER)

    def id(self):
        return self.send_recv(cmds.CMD_ID)

    def mst(self):
        return self.send_recv(cmds.CMD_MST)

    def dn(self):
        return self.send_recv(cmds.CMD_DN)

    def px(self):
        r = self.send_recv(cmds.CMD_PX)
        return int(r) if r is not None else None

    def ps(self):
        r = self.send_recv(cmds.CMD_PS)
        return int(r) if r is not None else None

    def hspd(self):
        r = self.send_recv(cmds.CMD_HSPD)
        return int(r) if r is not None else None

    def lspd(self):
        r = self.send_recv(cmds.CMD_LSPD)
        return int(r) if r is not None else None

    def acc(self):
        r = self.send_recv(cmds.CMD_ACC)
        return int(r) if r is not None else None

    def dec(self):
        r = self.send_recv(cmds.CMD_DEC)
        return int(r) if r is not None else None

    @property
    def eo(self):
        r = self.send_recv(cmds.CMD_EO)
        if r is None or r.startswith("?"):
            return None
        return r == "1"

    @eo.setter
    def eo(self, value):
        self.send_recv(cmds.CMD_EO_SET.format(1 if value else 0))

    def px_set(self, value):
        self.send_recv(cmds.CMD_PX_SET.format(value))

    def hspd_set(self, value):
        self.send_recv(cmds.CMD_HSPD_SET.format(value))

    def lspd_set(self, value):
        self.send_recv(cmds.CMD_LSPD_SET.format(value))

    def acc_set(self, value):
        self.send_recv(cmds.CMD_ACC_SET.format(value))

    def abs(self):
        self.send_recv(cmds.CMD_ABS)

    def inc(self):
        self.send_recv(cmds.CMD_INC)

    def x(self, position):
        self.send_recv(cmds.CMD_X.format(position))

    def stop(self, ramp=True):
        self.send_recv(cmds.CMD_STOP if ramp else cmds.CMD_ABORT)

    def jog_pos(self):
        self.send_recv(cmds.CMD_J_POS)

    def jog_neg(self):
        self.send_recv(cmds.CMD_J_NEG)

    def wait_idle(self, timeout=MOTION_TIMEOUT_S):
        """Bloquea hasta que MST indique motor detenido."""
        inicio = time.monotonic()
        while time.monotonic() - inicio < timeout:
            try:
                mst = self.mst()
            except usb.core.USBError:
                time.sleep(MOTION_POLL_S)
                continue
            if mst == "0":
                return True
            time.sleep(MOTION_POLL_S)
        return False


__all__ = ["NSC_A1", "NSC_A1Error"]
