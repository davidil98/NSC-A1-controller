# BAMS Controller — NSC-A1 driver

## Contexto

Driver en Python (`pyusb`) para el controlador de motores stepper **Newmark Systems NSC-A1** (rebautizado de ARCUS Performax). El proyecto es para un laboratorio de investigación (BAMS).

- **Dispositivo**: NSC-A1 Single Axis Stepper Motor Controller + Micro-step Driver
- **VID/PID USB**: `0x1589:0xA101` (ARCUS)
- **Serial por defecto**: `SDE01` (mismo que el "device name" RS-485)
- **Interfaz USB**: vendor-specific (class 255), 2 endpoints bulk (EP 2 OUT, EP 2 IN, 64 B max)
- **Documentación**: `docs/NSC-A1_Manual_Rev_1.3.0.pdf`
- **Firmware detectado**: `V241BL`

## Estado: funcional

El driver envía y recibe comandos correctamente. **El motor se mueve físicamente.** Confirmado por observación auditiva del operador y por transición de MST a estados `3` → `5` → `0` durante un movimiento de +100 pasos (duración ~0.25s).

### Limitaciones del firmware V241BL

- El comando `PX` (leer posición) responde `?PX` (no implementado / no habilitado en esta versión).
- El comando `EO` (read enable state) responde `?EO` (idem).
- Otros reads (`POL`, `HSPD`, `LSPD`, `ACC`, `DEC`, `DN`) también responden `?` con el eco del comando.
- Las **writes** (`LSPD=`, `HSPD=`, `POL=`, `ACC=`, `EO=`, `INC`, `X`, `STOP`) funcionan siempre.
- Los **reads básicos** (`ID`, `MST`, `PS`, `RT`, `VER`) funcionan; VER a veces requiere que el firmware reciba primero un write.
- El comando `VER` (versión) requiere haber enviado al menos un write antes, en algunas sesiones.

## Estructura del proyecto

```
bams_controller/
├── bams/                    # Paquete reusable
│   ├── __init__.py          # exporta NSC_A1, NSC_A1Error
│   ├── driver.py            # clase NSC_A1 + wrappers de comandos
│   └── commands.py          # constantes y códigos de control
├── bams_drivers.py          # CLI: smoke_test + motion_smoke_test
├── capture_usbmon.py        # Wrapper que graba tráfico USB con tshark
├── AGENTS.md                # Este archivo
├── docs/
│   └── NSC-A1_Manual_Rev_1.3.0.pdf
└── exe_files/
    ├── NSC-A1.STEP
    ├── Performax USB Setup 4.01.3.exe
    ├── QuickMotion_NSC-A1_Setup_1.0.2.exe
    └── Sample-Source-Code/
        └── Sample Code/Performax_Linux_Driver_104/ArcusPerformaxDriver.c
```

Regla udev (instalada en `/etc/udev/rules.d/99-arcus-nsc.rules`):
```
SUBSYSTEM=="usb", ATTR{idVendor}=="1589", ATTR{idProduct}=="a101", MODE="0666"
```

Entornos soportados: conda `bams_cnt` (`environment.yml`) o uv (`pyproject.toml` →
`.venv`). Con uv: `uv sync --extra gui` y `uv run ...`.

## Cómo se hizo funcionar — el handshake clave

El bug raíz fue un **control transfer vendor-specific** que `PerformaxCom.dll` envía internamente pero que el manual no documenta. La pista vino del código fuente del driver Linux de ARCUS (`exe_files/Sample-Source-Code/.../ArcusPerformaxDriver.c`).

Secuencia correcta de open/close:

```
1. dev = usb.core.find(...)
2. detach_kernel_driver(0)    # si está activo
3. dev.set_configuration()
4. usb.util.claim_interface(dev, 0)
5. ★ dev.ctrl_transfer(0x40, 0x02, 0x02, 0, 0, 5000)   # OPEN handshake
6.   (opcional) dev.ctrl_transfer(0x40, 0x02, 0x01, 0, 0, 5000)  # FLUSH
   ... comandos bulk ...
N.   dev.ctrl_transfer(0x40, 0x02, 0x04, 0, 0, 5000)   # CLOSE handshake
N+1. usb.util.release_interface(dev, 0)
N+2. usb.util.dispose_resources(dev)
```

Códigos del control transfer (`bRequest=0x02` fijo, `wIndex=0`, `bmRequestType=0x40`):

| `wValue` | Función | Equivalente DLL |
|---|---|---|
| `0x01` | Flush buffers | `fnPerformaxComFlush` |
| `0x02` | Open / handshake | `fnPerformaxComOpen` |
| `0x04` | Close | `fnPerformaxComClose` |

## API reusable (paquete `bams/`)

```python
from bams import NSC_A1

with NSC_A1() as ctrl:
    # Reads básicas (siempre funcionan)
    print(ctrl.ver())         # "V241BL"
    print(ctrl.id())          # "Ace-Series-SDE"
    print(ctrl.mst())         # "0"
    print(ctrl.ps())          # 0 (pulse speed)
    print(ctrl.rt())          # 0 (response type)

    # Writes (siempre devuelven "OK")
    ctrl.lspd_set(200)
    ctrl.hspd_set(2000)
    ctrl.pol_set(16)
    ctrl.acc_set(300)
    ctrl.eo = True            # habilitar motor

    # Movimiento
    ctrl.inc()                # modo incremental
    ctrl.x(100)               # mover +100 pasos
    if ctrl.wait_idle(timeout=30):
        print("Movimiento completo")

    ctrl.x(-100)              # volver
    ctrl.wait_idle()

    ctrl.eo = False           # deshabilitar motor
```

Métodos disponibles en `NSC_A1`:
- **Conexión**: `connect()`, `disconnect()`, context manager (`with`)
- **Reads**: `ver()`, `id()`, `mst()`, `dn()`, `px()`, `ps()`, `hspd()`, `lspd()`, `acc()`, `dec()`, `eo` (property), `rt()`
- **Writes**: `eo` setter, `px_set()`, `hspd_set()`, `lspd_set()`, `acc_set()`, `dec_set()`, `rt_set()`
- **Movimiento**: `abs()`, `inc()`, `x(pos)`, `stop()`, `abort()`, `jog_pos()`, `jog_neg()`, `home_pos()`, `home_neg()`, `wait_idle(timeout)`
- **Bajo nivel**: `send_recv(cmd)`, `vendor_control(wvalue)`

## Formato de tramas

Comandos (host → device): ASCII en mayúsculas, terminados por `\r`, padded a 64 bytes con `\x00`:

```
56 45 52 0D 00 00 ...   = "VER\r\0\0..." (64 bytes)
```

Respuestas (device → host): 64 bytes con padding `\x00` después del contenido útil. **Sin `\r` final**. El dispositivo reusa el mismo buffer USB, así que respuestas posteriores pueden contener basura residual.

Tipos de respuesta:
- `"OK\0..."` — write exitosa (e.g., `LSPD=1000`)
- `"0\0..."`, `"1\0..."` — read de valor numérico (e.g., `MST`)
- `"Ace-Series-SDE\0..."` — read de string (e.g., `ID`)
- `"?CMD\r\0..."` — comando rechazado por el firmware (e.g., `?PX`)
- 0 bytes / timeout — firmware no respondió (degradación, requiere power cycle)

### Quirks confirmados

1. **ZLP + data**: el firmware envía un Zero-Length Packet antes de la respuesta real para muchos comandos. `send_recv()` reintenta hasta 3 veces para absorber este patrón.
2. **Degradación por open/close**: tras múltiples ciclos open/close sin power cycle, el firmware deja de responder a varios reads (especialmente VER, PX, EO, HSPD, LSPD, ACC, POL, DEC, DN). **Power cycle de +24 VDC lo recupera.**
3. **VER requiere write previo** en algunas sesiones tras power cycle. El patrón de `test.c` (writes primero, reads después) es la forma robusta.
4. **`PX` no implementado en V241BL**: a pesar de estar en el manual, el firmware devuelve `?PX`. No es bug del driver.

## Procedimiento de uso

### Sesión nueva (recomendado)

1. **Power cycle** del +24 VDC del NSC-A1 (espera 5-10s entre apagado y encendido).
2. **Conectar** USB.
3. **Ejecutar** el script (con la regla udev instalada una vez con `./scripts/install_udev_rule.sh`, sin `sudo`):
   ```bash
   uv run bams_drivers.py          # uv
   # o con conda activado:
   conda activate bams_cnt
   python bams_drivers.py
   ```
4. El driver hace:
   - Smoke test: VER, ID, MST
   - Setup: LSPD=, HSPD=, POL=, ACC=, EO=1
   - Move: INC + X+100, espera MST, X-100, espera MST
   - Cleanup: EO=0

### Sesión larga

Si vas a hacer muchas operaciones, mantén el motor deshabilitado (EO=0) cuando no muevas, y haz **power cycle** cada hora o si empiezas a ver respuestas `?CMD` inesperadas.

## Procedimiento de captura USB (debug)

Si necesitas investigar comportamiento extraño:

```bash
# Setup (una vez)
sudo modprobe usbmon
sudo chmod 666 /dev/usbmon*

# Capturar (25s) + ejecutar driver
./capture_usbmon.py -t 25 -o /tmp/nsc.pcap

# Solo capturar (sin driver)
uv run capture_usbmon.py --no-driver -o /tmp/nsc.pcap   # uv
# o con conda activado:
python capture_usbmon.py --no-driver -o /tmp/nsc.pcap

# Inspeccionar
tshark -r /tmp/nsc.pcap -Y 'usb.src contains "1.X." || usb.dst contains "1.X."' -V | less
wireshark /tmp/nsc.pcap &
```

Sustituye `1.X` por el bus del dispositivo (típicamente `1.2` o `1.4`).

## Hipótesis (estado)

| # | Hipótesis | Estado |
|---|---|---|
| H1 | Cable solo de carga | Pendiente (recomendado probar cable de datos) |
| H2 | Dispositivo sin alimentar | Pendiente (verificar LED) |
| H3 | Firmware < V231BL | **Descartado** (VER → `V241BL` con cable correcto) |
| H4 | Falta handshake de init | **Resuelto** (control transfer 0x40/0x02/0x02) |
| H5 | Conflicto con otro driver | Descartado (no se observaron conflictos) |
| H6 | Framing binario (no ASCII) | **Descartado** (ASCII confirmado) |

## Convenciones del proyecto

- Sin comentarios inline en código.
- Funciones cortas, una responsabilidad, `docstring` cuando ayude.
- Constantes en `UPPER_SNAKE_CASE` en `bams/commands.py`.
- Prints con prefijo `[OK]`, `[X]`, `[!]`, `[i]`, `[run]`.
- Manejo de errores con `NSC_A1Error`; recuperación con USBError try/except.

## Cómo iterar

Si el firmware se degrada y `VER`/`PX` empiezan a fallar:
1. **Power cycle** del +24 VDC (espera 5-10s).
2. Si el problema persiste, probar **otro cable USB** (H1).
3. Si sigue fallando, capturar con `capture_usbmon.py` y comparar contra la captura conocida.

Si descubres un comando nuevo que funciona (e.g., un reemplazo de `PX`), agregarlo a `bams/driver.py` siguiendo el patrón de los demás.
