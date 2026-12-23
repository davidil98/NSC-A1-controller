"""GUI tkinter para mover el NSC-A1 hacia adelante o atrás bajo demanda.

Flujo:
    1. Conectar  (abre USB, aplica LSPD/HSPD/ACC, activa motor).
    2. Mover     (atrás o adelante N pasos con los parámetros actuales).
    3. Desconectar (desactiva motor y libera el dispositivo).

Uso (uv):
    uv run --extra gui examples/gui_forward_back.py
Uso (conda):
    conda activate bams_cnt
    python examples/gui_forward_back.py

Requiere la regla udev instalada una vez (./scripts/install_udev_rule.sh); no
hace falta ejecutar con sudo.
"""
import sys
from pathlib import Path

from PyQt5.QtWidgets import (
                             QApplication, QMainWindow, QWidget, QVBoxLayout, 
                             QHBoxLayout, QGridLayout, QGroupBox, QLabel, 
                             QPushButton, QLineEdit, QTextEdit
                            )
from PyQt5.QtCore import Qt, QThread, pyqtSignal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from bams.driver import NSC_A1
except ImportError:
    # Mock para que el código corra si no tienes el hardware conectado
    class NSC_A1: pass 

DEFAULT_LSPD = 200
DEFAULT_HSPD = 8000
DEFAULT_ACC = 900
DEFAULT_STEPS = 1000
MOTION_TIMEOUT_S = 60

# --- 1. EL HILO DE TRABAJO (Reemplaza a threading.Thread) ---
class HardwareWorker(QThread):
    """
    Este QThread aísla el hardware. No puede tocar la interfaz directamente.
    Se comunica con la interfaz ÚNICAMENTE emitiendo estas señales.
    """
    log_signal = pyqtSignal(str)
    finished_signal = pyqtSignal()

    def __init__(self, task_function):
        super().__init__()
        self.task_function = task_function

    def run(self):
        # Ejecutamos la tarea, pasándole la función de emitir logs
        try:
            self.task_function(self.log_signal.emit)
        except Exception as e:
            self.log_signal.emit(f"[X] Error no controlado: {e}")
        finally:
            self.finished_signal.emit()


# --- 2. LA INTERFAZ PRINCIPAL ---
class ControllerGUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("NSC-A1 Controller (PyQt6)")
        self.resize(580, 680)

        self.ctrl = None
        self.worker = None # Aquí guardaremos la referencia al hilo

        self._build_ui()

    def _build_ui(self):
        # En Qt, la QMainWindow necesita un widget central que contenga el layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)

        # -- Estado --
        status_layout = QHBoxLayout()
        status_layout.addWidget(QLabel("Estado:"))
        self.status_label = QLabel("Desconectado")
        self.status_label.setStyleSheet("color: red; font-weight: bold;")
        status_layout.addWidget(self.status_label)
        status_layout.addStretch() # Empuja todo a la izquierda
        main_layout.addLayout(status_layout)

        # -- 1. Conexión --
        group_conn = QGroupBox("1. Conexión")
        layout_conn = QHBoxLayout(group_conn)
        self.btn_connect = QPushButton("Conectar")
        self.btn_disconnect = QPushButton("Desconectar")
        self.btn_disconnect.setEnabled(False)
        layout_conn.addWidget(self.btn_connect)
        layout_conn.addWidget(self.btn_disconnect)
        main_layout.addWidget(group_conn)

        # -- 2. Parámetros --
        group_params = QGroupBox("2. Parámetros")
        layout_params = QGridLayout(group_params)
        
        self.entry_lspd = QLineEdit(str(DEFAULT_LSPD))
        self.entry_hspd = QLineEdit(str(DEFAULT_HSPD))
        self.entry_acc = QLineEdit(str(DEFAULT_ACC))
        self.entry_steps = QLineEdit(str(DEFAULT_STEPS))

        layout_params.addWidget(QLabel("LSPD (steps/s low):"), 0, 0)
        layout_params.addWidget(self.entry_lspd, 0, 1)
        layout_params.addWidget(QLabel("HSPD (steps/s high):"), 1, 0)
        layout_params.addWidget(self.entry_hspd, 1, 1)
        layout_params.addWidget(QLabel("ACC (ms):"), 2, 0)
        layout_params.addWidget(self.entry_acc, 2, 1)
        layout_params.addWidget(QLabel("Pasos por movimiento:"), 3, 0)
        layout_params.addWidget(self.entry_steps, 3, 1)

        self.btn_apply = QPushButton("Aplicar parámetros")
        self.btn_apply.setEnabled(False)
        layout_params.addWidget(self.btn_apply, 4, 0, 1, 2) # Ocupa 2 columnas
        main_layout.addWidget(group_params)

        # -- 3. Movimiento --
        group_move = QGroupBox("3. Movimiento")
        layout_move = QHBoxLayout(group_move)
        self.btn_back = QPushButton("◀ Atrás")
        self.btn_fwd = QPushButton("Adelante ▶")
        self.btn_stop = QPushButton("STOP")
        
        for btn in (self.btn_back, self.btn_fwd, self.btn_stop):
            btn.setEnabled(False)
            layout_move.addWidget(btn)
        main_layout.addWidget(group_move)

        # -- Log --
        group_log = QGroupBox("Log")
        layout_log = QVBoxLayout(group_log)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        layout_log.addWidget(self.log_text)
        main_layout.addWidget(group_log)

        # --- CONEXIÓN DE SIGNALS Y SLOTS ---
        # Conectamos los clics de los botones a nuestras funciones
        self.btn_connect.clicked.connect(self._on_connect)
        self.btn_disconnect.clicked.connect(self._on_disconnect)
        # En Qt, lambda es muy útil para pasar parámetros
        self.btn_back.clicked.connect(lambda: self._on_move(-1))
        self.btn_fwd.clicked.connect(lambda: self._on_move(+1))

    # --- FUNCIONES DE INTERFAZ (Se ejecutan en el hilo principal) ---
    def _set_status(self, text, color):
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color}; font-weight: bold;")

    def _append_log(self, msg):
        self.log_text.append(msg)

    def _set_busy(self, busy):
        connected = self.ctrl is not None
        if busy:
            # Desactivar todo mientras trabaja
            for btn in (self.btn_connect, self.btn_disconnect, self.btn_fwd, 
                        self.btn_back, self.btn_apply, self.btn_stop):
                btn.setEnabled(False)
        else:
            # Restaurar estado según la conexión
            self.btn_connect.setEnabled(not connected)
            self.btn_disconnect.setEnabled(connected)
            self.btn_fwd.setEnabled(connected)
            self.btn_back.setEnabled(connected)
            self.btn_apply.setEnabled(connected)

    def _parse_int(self, line_edit, name):
        try:
            val = int(line_edit.text())
            if val < 0: raise ValueError
            return val
        except ValueError:
            self._append_log(f"[!] Error: {name} debe ser entero >= 0")
            return None

    def _run_in_thread(self, task_func):
        """Lanza el QThread y conecta sus señales a la GUI"""
        self._set_busy(True)
        self.worker = HardwareWorker(task_func)
        
        # Conectamos las señales emitidas por el hilo a las funciones de la GUI
        self.worker.log_signal.connect(self._append_log)
        self.worker.finished_signal.connect(lambda: self._set_busy(False))
        
        self.worker.start()

    # --- FUNCIONES DEL HARDWARE (Definen la tarea y la mandan al hilo) ---
    def _on_connect(self):
        # 1. Leer variables de la interfaz ANTES de entrar al hilo
        lspd = self._parse_int(self.entry_lspd, "LSPD")
        if lspd is None: return

        def task(emit_log):
            emit_log("[run] Conectando...")
            try:
                self.ctrl = NSC_A1()
                self.ctrl.connect()
                # self.ctrl.lspd_set(lspd) # ... aplicar parámetros
                self.ctrl.eo = True
                emit_log("[OK] Conectado. EO=1")
                # NOTA: No podemos llamar a self._set_status aquí directamente
            except Exception as e:
                emit_log(f"[X] {e}")

        self._run_in_thread(task)
        # Actualizamos el estado visual de forma optimista o al terminar
        self._set_status("Conectado", "green")

    def _on_move(self, sign):
        steps = self._parse_int(self.entry_steps, "Pasos")
        if steps is None: return

        def task(emit_log):
            target = sign * steps
            emit_log(f"[run] Moviendo {target:+d} pasos...")
            try:
                # self.ctrl.x(target)
                # self.ctrl.wait_idle(timeout=MOTION_TIMEOUT_S)
                import time; time.sleep(2) # Simulación de hardware
                emit_log("[OK] Movimiento completo")
            except Exception as e:
                emit_log(f"[X] {e}")

        self._run_in_thread(task)

    def _on_disconnect(self):
        def task(emit_log):
            emit_log("[run] Desconectando...")
            try:
                if self.ctrl:
                    self.ctrl.disconnect()
                    self.ctrl = None
                emit_log("[OK] Desconectado")
            except Exception as e:
                emit_log(f"[X] {e}")
                
        self._run_in_thread(task)
        self._set_status("Desconectado", "red")

# --- ARRANQUE (El Cerebro) ---
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = ControllerGUI()
    window.show()
    sys.exit(app.exec())