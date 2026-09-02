"""GUI tkinter para mover el NSC-A1 hacia adelante o atrás bajo demanda.

Flujo:
    1. Conectar  (abre USB, aplica LSPD/HSPD/ACC, activa motor).
    2. Mover     (atrás o adelante N pasos con los parámetros actuales).
    3. Desconectar (desactiva motor y libera el dispositivo).

Uso:
    sudo /home/david/miniconda3/envs/bams_cnt/bin/python examples/gui_forward_back.py
"""
import sys
import threading
import queue
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from bams.driver import NSC_A1


DEFAULT_LSPD = 200
DEFAULT_HSPD = 8000
DEFAULT_ACC = 900
DEFAULT_STEPS = 1000
MOTION_TIMEOUT_S = 60


class ControllerGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("NSC-A1 Controller")
        self.root.geometry("580x680")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.ctrl = None
        self.busy = False
        self.log_queue = queue.Queue()

        self._build_ui()
        self.root.after(100, self._poll_log_queue)

    def _build_ui(self):
        frame = ttk.Frame(self.root, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)

        status_row = ttk.Frame(frame)
        status_row.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(status_row, text="Estado:", font=("", 10, "bold")).pack(side=tk.LEFT)
        self.status_var = tk.StringVar(value="Desconectado")
        self.status_label = ttk.Label(status_row, textvariable=self.status_var, foreground="red")
        self.status_label.pack(side=tk.LEFT, padx=(5, 0))

        conn = ttk.LabelFrame(frame, text="1. Conexión", padding=10)
        conn.pack(fill=tk.X, pady=(0, 10))
        self.btn_connect = ttk.Button(conn, text="Conectar", command=self._on_connect, width=15)
        self.btn_connect.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_disconnect = ttk.Button(
            conn, text="Desconectar", command=self._on_disconnect, state=tk.DISABLED, width=15
        )
        self.btn_disconnect.pack(side=tk.LEFT)

        params = ttk.LabelFrame(frame, text="2. Parámetros", padding=10)
        params.pack(fill=tk.X, pady=(0, 10))
        self.lspd_var = tk.StringVar(value=str(DEFAULT_LSPD))
        self.hspd_var = tk.StringVar(value=str(DEFAULT_HSPD))
        self.acc_var = tk.StringVar(value=str(DEFAULT_ACC))
        self.steps_var = tk.StringVar(value=str(DEFAULT_STEPS))
        for r, (label, var) in enumerate([
            ("LSPD (steps/s low):", self.lspd_var),
            ("HSPD (steps/s high):", self.hspd_var),
            ("ACC (ms):", self.acc_var),
            ("Pasos por movimiento:", self.steps_var),
        ]):
            ttk.Label(params, text=label).grid(row=r, column=0, sticky=tk.W, pady=2)
            ttk.Entry(params, textvariable=var, width=18).grid(
                row=r, column=1, sticky=tk.W, padx=(10, 0), pady=2
            )
        self.btn_apply = ttk.Button(
            params, text="Aplicar parámetros", command=self._on_apply, state=tk.DISABLED
        )
        self.btn_apply.grid(row=4, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))

        move = ttk.LabelFrame(frame, text="3. Movimiento", padding=10)
        move.pack(fill=tk.X, pady=(0, 10))
        self.btn_back = ttk.Button(
            move, text="\u25c0  Atrás", command=lambda: self._on_move(-1), state=tk.DISABLED, width=18
        )
        self.btn_back.pack(side=tk.LEFT, padx=(0, 10))
        self.btn_fwd = ttk.Button(
            move, text="Adelante  \u25b6", command=lambda: self._on_move(+1), state=tk.DISABLED, width=18
        )
        self.btn_fwd.pack(side=tk.LEFT)
        self.btn_stop = ttk.Button(
            move, text="STOP", command=self._on_stop, state=tk.DISABLED, width=10
        )
        self.btn_stop.pack(side=tk.LEFT, padx=(10, 0))

        log_frame = ttk.LabelFrame(frame, text="Log", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True)
        self.log_text = ScrolledText(log_frame, height=12, state=tk.DISABLED, wrap=tk.WORD)
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _set_status(self, text, color="black"):
        self.status_var.set(text)
        self.status_label.configure(foreground=color)

    def _log(self, msg):
        self.log_queue.put(msg)

    def _poll_log_queue(self):
        if not self.root.winfo_exists():
            return
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text.configure(state=tk.NORMAL)
                self.log_text.insert(tk.END, msg + "\n")
                self.log_text.see(tk.END)
                self.log_text.configure(state=tk.DISABLED)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_log_queue)

    def _set_busy(self, busy):
        self.busy = busy
        connected = self.ctrl is not None
        if busy:
            for btn in (
                self.btn_connect,
                self.btn_disconnect,
                self.btn_fwd,
                self.btn_back,
                self.btn_apply,
                self.btn_stop,
            ):
                btn.configure(state=tk.DISABLED)
        else:
            self.btn_connect.configure(state=tk.DISABLED if connected else tk.NORMAL)
            self.btn_disconnect.configure(state=tk.NORMAL if connected else tk.DISABLED)
            self.btn_fwd.configure(state=tk.NORMAL if connected else tk.DISABLED)
            self.btn_back.configure(state=tk.NORMAL if connected else tk.DISABLED)
            self.btn_apply.configure(state=tk.NORMAL if connected else tk.DISABLED)
            self.btn_stop.configure(state=tk.DISABLED)

    def _parse_int(self, var, name):
        try:
            value = int(var.get())
            if value < 0:
                raise ValueError
            return value
        except ValueError:
            raise ValueError(f"{name} debe ser un entero >= 0")

    def _apply_params(self):
        lspd = self._parse_int(self.lspd_var, "LSPD")
        hspd = self._parse_int(self.hspd_var, "HSPD")
        acc = self._parse_int(self.acc_var, "ACC")
        self.ctrl.lspd_set(lspd)
        self.ctrl.hspd_set(hspd)
        self.ctrl.acc_set(acc)
        self.ctrl.eo = True
        self._log(f"[OK] LSPD={lspd} HSPD={hspd} ACC={acc} EO=1")

    def _spawn(self, target):
        threading.Thread(target=target, daemon=True).start()

    def _on_connect(self):
        def worker():
            self._set_busy(True)
            self._log("[run] Conectando...")
            try:
                self.ctrl = NSC_A1()
                self.ctrl.connect()
                self.ctrl.inc()
                self._apply_params()
                self._set_status("Conectado", "green")
                self._log("[OK] Conectado e incremental")
            except Exception as e:
                self._log(f"[X] {e}")
                self._set_status("Error de conexión", "red")
                if self.ctrl is not None:
                    try:
                        self.ctrl.disconnect()
                    except Exception:
                        pass
                    self.ctrl = None
            finally:
                self._set_busy(False)
        self._spawn(worker)

    def _on_disconnect(self):
        def worker():
            self._set_busy(True)
            self._log("[run] Desconectando...")
            try:
                if self.ctrl is not None:
                    try:
                        self.ctrl.eo = False
                    except Exception:
                        pass
                    self.ctrl.disconnect()
                self.ctrl = None
                self._set_status("Desconectado", "red")
                self._log("[OK] Desconectado")
            except Exception as e:
                self._log(f"[X] {e}")
            finally:
                self._set_busy(False)
        self._spawn(worker)

    def _on_apply(self):
        def worker():
            self._set_busy(True)
            try:
                self._apply_params()
            except Exception as e:
                self._log(f"[X] {e}")
            finally:
                self._set_busy(False)
        self._spawn(worker)

    def _on_move(self, sign):
        try:
            steps = self._parse_int(self.steps_var, "Pasos")
        except ValueError as e:
            self._log(f"[!] {e}")
            return
        if self.ctrl is None:
            self._log("[!] No conectado")
            return

        def worker():
            self._set_busy(True)
            try:
                self._apply_params()
                mst = self.ctrl.mst()
                if mst != "0":
                    self._log(f"[!] MST={mst} (no listo)")
                    self.ctrl.stop()
                    return
                target = sign * steps
                self._log(f"[run] Moviendo {target:+d} pasos")
                self.ctrl.x(target)
                if not self.ctrl.wait_idle(timeout=MOTION_TIMEOUT_S):
                    self._log("[!] Timeout. STOP.")
                    self.ctrl.stop()
                    return
                self._log("[OK] Movimiento completo")
            except Exception as e:
                self._log(f"[X] {e}")
            finally:
                self._set_busy(False)
        self._spawn(worker)

    def _on_stop(self):
        if self.ctrl is None:
            return
        def worker():
            try:
                self.ctrl.stop()
                self._log("[!] STOP enviado")
            except Exception as e:
                self._log(f"[X] {e}")
        self._spawn(worker)

    def _on_close(self):
        if self.ctrl is not None:
            try:
                self.ctrl.eo = False
            except Exception:
                pass
            try:
                self.ctrl.disconnect()
            except Exception:
                pass
        self.root.destroy()


def main():
    root = tk.Tk()
    ControllerGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()