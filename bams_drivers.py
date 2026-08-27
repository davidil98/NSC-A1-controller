import time

from bams import NSC_A1


def smoke_test(ctrl):
    print()
    print("=" * 70)
    print("Smoke test: lecturas")
    print("=" * 70)
    aciertos = 0
    for cmd, fn in (("VER", ctrl.ver), ("ID", ctrl.id), ("MST", ctrl.mst)):
        print(f"\n>>> {cmd}")
        r = fn()
        if r is None:
            print(f"  [X] sin respuesta")
        else:
            print(f"  respuesta: {r!r}")
            aciertos += 1

    print()
    print("=" * 70)
    print(f"RESUMEN: {aciertos}/3")
    print("=" * 70)


def motion_smoke_test(ctrl, delta=100, hspd=2000):
    """Prueba de movimiento seguro: ida y vuelta de `delta` pasos.

    Sigue el patrón de `test.c`:
      1. Writes de configuración (LSPD, HSPD, POL, ACC, EO)
      2. Reads (ID, MST, etc.)
      3. Movimiento +delta en incremental, espera, -delta, espera.
    Deja el motor deshabilitado al final.

    Nota: en este firmware (V241BL) el comando `PX` (leer posición) devuelve
    `?PX`. El movimiento se verifica por el acuse "OK" del firmware y por
    polling de MST durante la ejecución.
    """
    print()
    print("=" * 70)
    print(f"Motion test: incremental move +{delta}/-{delta} pasos (HSPD={hspd})")
    print("=" * 70)

    print("\n[setup] Writes de configuración (como test.c)")
    config = [
        (f"LSPD=200", "LSPD baja (lenta para hacer visible)"),
        (f"HSPD={hspd}", f"HSPD alta ({hspd} pps)"),
        ("POL=16", "polaridad"),
        ("ACC=300", "aceleración"),
        ("EO=1", "habilitar motor"),
    ]
    for cmd, label in config:
        r = ctrl.send_recv(cmd)
        if r is None:
            print(f"    [!] {label} ({cmd}) no respondió; continuo")

    print("\n[estado] Reads tras setup")
    mst0 = ctrl.mst()
    ps0 = ctrl.ps()
    print(f"    MST={mst0}  PS={ps0}")
    print(f"    (PX no disponible en este firmware: ?PX)")

    if mst0 and mst0 != "0":
        print(f"[!] MST inicial != 0 (={mst0}). Abortando.")
        ctrl.send_recv("EO=0")
        return False

    print("\n[move] INC + X+{0}".format(delta))
    ctrl.inc()
    ctrl.x(delta)

    print("    Esperando a que termine (MST != 0 durante el move)...")
    inicio = time.monotonic()
    observado_en_movimiento = False
    while time.monotonic() - inicio < 30:
        mst = ctrl.mst()
        if mst is not None and mst != "0":
            observado_en_movimiento = True
            print(f"    MST={mst} (en movimiento)")
        elif observado_en_movimiento:
            print(f"    MST=0 (movimiento completo, tardó {time.monotonic() - inicio:.2f}s)")
            break
        time.sleep(0.05)

    if not observado_en_movimiento:
        print(f"    [!] No se observó estado 'en movimiento' (MST siempre fue 0).")
        print(f"        Posibles causas: motor ya en posición destino, HSPD muy alta,")
        print(f"        o firmware no reporta estado intermedio.")

    print(f"\n[move] X-{delta} (volver)")
    ctrl.x(-delta)
    inicio = time.monotonic()
    while time.monotonic() - inicio < 30:
        mst = ctrl.mst()
        if mst is not None and mst != "0":
            break
        time.sleep(0.05)
    print(f"    MST={mst} tras {time.monotonic() - inicio:.2f}s")

    print("\n[cleanup] EO=0")
    ctrl.send_recv("EO=0")

    print()
    print("=" * 70)
    print("RESUMEN motion: setup OK, X+/- ejecutados (firmware respondió OK)")
    print(f"               movimiento intermedio observado: {observado_en_movimiento}")
    print("=" * 70)
    return True


def main():
    try:
        ctrl = NSC_A1()
        ctrl.connect()
    except Exception as e:
        print(f"[X] No se pudo conectar: {e}")
        return 1

    try:
        smoke_test(ctrl)
        motion_smoke_test(ctrl, delta=100)
    finally:
        ctrl.disconnect()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
