"""Mueve la plataforma hacia adelante y atrás N ciclos.

Uso (uv):
    uv run examples/back_forth.py
Uso (conda):
    conda activate bams_cnt
    python examples/back_forth.py

Requiere la regla udev instalada una vez (./scripts/install_udev_rule.sh); no
hace falta ejecutar con sudo. Editar las constantes de abajo para ajustar
recorrido, velocidad y número de ciclos.
"""
import sys
from pathlib import Path
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bams.driver import NSC_A1


LSPD = 200      # steps/s en aproximación (~0.72 mm/s con 277.78 steps/mm)
HSPD = 8000     # steps/s en trayectoria (~7.2 mm/s)
ACC = 900       # ms de aceleración
STEPS = 20000     # pasos por movimiento (~72.0 mm con 277.78 steps/mm)
CYCLES = 3      # número de idas-y-vueltas
PAUSE_S = 1.0   # pausa entre ciclos (s)


def main():
    with NSC_A1() as ctrl:
        ctrl.lspd_set(LSPD)
        ctrl.hspd_set(HSPD)
        ctrl.acc_set(ACC)
        ctrl.eo = True
        ctrl.inc()

        print(f"Config: LSPD={LSPD} HSPD={HSPD} ACC={ACC}")
        print(f"Movimiento: {STEPS} pasos (~{STEPS / 277.78:.2f} mm) x {CYCLES} ciclos")

        try:
            for i in range(1, CYCLES + 1):
                print(f"\n--- ciclo {i}/{CYCLES} ---")

                mst = ctrl.mst()
                if mst != "0":
                    print(f"  [!] MST={mst} (no listo). Saltando.")
                    continue

                print(f"  +{STEPS} pasos")
                ctrl.x(STEPS)
                if not ctrl.wait_idle(timeout=30):
                    print("  [!] Timeout. STOP.")
                    ctrl.stop()
                    continue

                print(f"  -{STEPS} pasos")
                ctrl.x(-STEPS)
                if not ctrl.wait_idle(timeout=30):
                    print("  [!] Timeout. STOP.")
                    ctrl.stop()
                    continue

                print(f"  OK. Pausa {PAUSE_S}s.")
                time.sleep(PAUSE_S)

            print("\n[OK] Ciclos completados.")

        except KeyboardInterrupt:
            print("\n[!] Ctrl+C: STOP.")
            ctrl.stop()


if __name__ == "__main__":
    main()
