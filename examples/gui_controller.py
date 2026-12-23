"""GUI PyQt5 del NSC-A1 con pestañas para deposición de tintas.

Dos pestañas:
    * Configuración  — asignación de teclas, parámetros de desplazamiento y
                       test de conexión.
    * Movimiento     — botón conmutable Conectar/Desconectar, estado y
                       movimiento discreto adelante/atrás + STOP.

Las teclas físicas mueven un número fijo de pasos por pulsación (solo en la
pestaña Movimiento y estado y con la ventana enfocada). Teclas y parámetros se
guardan en ~/.config/bams_controller/config.json (o en XDG_CONFIG_HOME).

Uso (uv):
    uv run --extra gui examples/gui_controller.py
Uso (conda):
    conda activate bams_cnt
    python examples/gui_controller.py

Requiere instalar la regla udev una vez:
    ./scripts/install_udev_rule.sh
No es necesario ejecutar la GUI con sudo.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QShortcut,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from bams import NSC_A1
except Exception as _import_error:
    NSC_A1 = None
    IMPORT_ERROR = _import_error
else:
    IMPORT_ERROR = None


def _config_dir():
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_config) if xdg_config else Path.home() / ".config"
    return base / "bams_controller"


CONFIG_DIR = _config_dir()
CONFIG_FILE = CONFIG_DIR / "config.json"

STEPS_PER_MM = 277.78
MOTION_TIMEOUT_S = 60.0
MOTION_POLL_S = 0.1
GRACE_S = 0.5

DEFAULT_CONFIG = {
    "key_fwd": "Right",
    "key_back": "Left",
    "lspd": 200,
    "hspd": 8000,
    "acc": 900,
    "steps": 1000,
}


class HardwareWorker(QThread):
    """QThread que aísla el hardware y solo habla con la GUI vía señales."""

    log = pyqtSignal(str)
    connected = pyqtSignal(bool)
    mst = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, task, parent=None):
        super().__init__(parent)
        self.task = task

    def run(self):
        try:
            self.task(self.log.emit, self.connected.emit, self.mst.emit)
        except Exception as exc:
            self.log.emit(f"[X] Error no controlado: {exc}")
        finally:
            self.finished.emit()


class ControllerGUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("NSC-A1 Controller")
        self.resize(620, 720)

        self.ctrl = None
        self.worker = None
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._connected = False
        self._busy = False
        self._moving = False
        self._loading = False
        self._shortcuts = []

        self._build_ui()
        self._load_config()
        self._refresh_buttons()

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.tabs.addTab(self._build_config_tab(), "Configuración")
        self.motion_tab = self._build_motion_tab()
        self.tabs.addTab(self.motion_tab, "Movimiento y estado")
        self.tabs.currentChanged.connect(self._refresh_shortcuts)

        group_log = QGroupBox("Log")
        log_layout = QVBoxLayout(group_log)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        log_layout.addWidget(self.log_text)
        root.addWidget(group_log)

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self._append_log(
                "[!] Ejecutando como root/sudo: la configuración se guardará en el HOME "
                "de root. Instala la regla udev y ejecuta la GUI sin sudo."
            )
        if IMPORT_ERROR is not None:
            self._append_log(f"[!] Driver no disponible: {IMPORT_ERROR}")

    def _build_config_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        group_keys = QGroupBox("Asignación de teclas")
        grid_keys = QGridLayout(group_keys)
        grid_keys.addWidget(QLabel("Adelante:"), 0, 0)
        self.key_fwd_edit = QKeySequenceEdit()
        grid_keys.addWidget(self.key_fwd_edit, 0, 1)
        grid_keys.addWidget(QLabel("Atrás:"), 1, 0)
        self.key_back_edit = QKeySequenceEdit()
        grid_keys.addWidget(self.key_back_edit, 1, 1)
        self.key_fwd_edit.keySequenceChanged.connect(self._on_keys_changed)
        self.key_back_edit.keySequenceChanged.connect(self._on_keys_changed)
        layout.addWidget(group_keys)

        group_params = QGroupBox("Parámetros de desplazamiento")
        grid_params = QGridLayout(group_params)

        self.spin_lspd = QSpinBox()
        self.spin_lspd.setRange(0, 10_000_000)
        self.spin_hspd = QSpinBox()
        self.spin_hspd.setRange(0, 10_000_000)
        self.spin_acc = QSpinBox()
        self.spin_acc.setRange(0, 10_000_000)
        self.spin_steps = QSpinBox()
        self.spin_steps.setRange(1, 2_000_000_000)

        grid_params.addWidget(QLabel("LSPD (steps/s):"), 0, 0)
        grid_params.addWidget(self.spin_lspd, 0, 1)
        grid_params.addWidget(QLabel("HSPD (steps/s):"), 1, 0)
        grid_params.addWidget(self.spin_hspd, 1, 1)
        grid_params.addWidget(QLabel("ACC (ms):"), 2, 0)
        grid_params.addWidget(self.spin_acc, 2, 1)
        grid_params.addWidget(QLabel("Pasos por movimiento:"), 3, 0)
        grid_params.addWidget(self.spin_steps, 3, 1)
        self.lbl_steps_mm = QLabel("")
        grid_params.addWidget(self.lbl_steps_mm, 3, 2)
        self.spin_steps.valueChanged.connect(self._on_steps_changed)

        self.btn_apply = QPushButton("Aplicar parámetros")
        self.btn_apply.clicked.connect(self._on_apply)
        grid_params.addWidget(self.btn_apply, 4, 0, 1, 3)
        layout.addWidget(group_params)

        group_diag = QGroupBox("Diagnóstico")
        diag_layout = QHBoxLayout(group_diag)
        self.btn_test = QPushButton("Probar conexión")
        self.btn_test.clicked.connect(self._on_test)
        diag_layout.addWidget(self.btn_test)
        diag_layout.addWidget(QLabel("Lee VER / ID / MST"))
        diag_layout.addStretch()
        layout.addWidget(group_diag)

        layout.addStretch()
        return tab

    def _build_motion_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        group_status = QGroupBox("Estado")
        status_layout = QHBoxLayout(group_status)
        status_layout.addWidget(QLabel("Estado:"))
        self.status_label = QLabel("Desconectado")
        status_layout.addWidget(self.status_label)
        status_layout.addSpacing(20)
        status_layout.addWidget(QLabel("MST:"))
        self.mst_label = QLabel("-")
        status_layout.addWidget(self.mst_label)
        status_layout.addStretch()
        layout.addWidget(group_status)

        self.btn_toggle = QPushButton("Conectar")
        self.btn_toggle.clicked.connect(self._on_toggle_connect)
        layout.addWidget(self.btn_toggle)

        group_move = QGroupBox("Movimiento")
        move_layout = QHBoxLayout(group_move)
        self.btn_back = QPushButton("◀ Atrás")
        self.btn_fwd = QPushButton("Adelante ▶")
        self.btn_stop = QPushButton("STOP")
        self.btn_back.clicked.connect(lambda: self._on_move(-1))
        self.btn_fwd.clicked.connect(lambda: self._on_move(+1))
        self.btn_stop.clicked.connect(self._on_stop)
        move_layout.addWidget(self.btn_back)
        move_layout.addWidget(self.btn_fwd)
        move_layout.addWidget(self.btn_stop)
        layout.addWidget(group_move)

        self.hint_label = QLabel()
        layout.addWidget(self.hint_label)
        layout.addStretch()
        return tab

    # ------------------------------------------------------- configuración
    @staticmethod
    def _sequence_text(sequence):
        return sequence.toString(QKeySequence.PortableText)

    def _key_text(self, edit):
        return self._sequence_text(edit.keySequence())

    @staticmethod
    def _set_spin_value(spin, value, default):
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = default
        spin.setValue(max(spin.minimum(), min(spin.maximum(), number)))

    def _load_config(self):
        cfg = dict(DEFAULT_CONFIG)
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("el archivo no contiene un objeto JSON")
        except FileNotFoundError:
            data = {}
        except Exception as exc:
            self._append_log(f"[!] No se pudo leer la configuración: {exc}")
            data = {}
        cfg.update({k: data[k] for k in DEFAULT_CONFIG if k in data})

        def load_key(value, default):
            sequence = QKeySequence(str(value))
            if sequence.isEmpty() or sequence.count() != 1:
                self._append_log(
                    f"[!] Tecla inválida en configuración: {value!r}; usando [{default}]."
                )
                sequence = QKeySequence(default)
            return sequence

        fwd = load_key(cfg["key_fwd"], DEFAULT_CONFIG["key_fwd"])
        back = load_key(cfg["key_back"], DEFAULT_CONFIG["key_back"])
        if self._sequence_text(fwd) == self._sequence_text(back):
            self._append_log(
                "[!] Teclas duplicadas en la configuración; usando valores por defecto."
            )
            fwd = QKeySequence(DEFAULT_CONFIG["key_fwd"])
            back = QKeySequence(DEFAULT_CONFIG["key_back"])

        self._loading = True
        try:
            self.key_fwd_edit.setKeySequence(fwd)
            self.key_back_edit.setKeySequence(back)
            self._set_spin_value(self.spin_lspd, cfg["lspd"], DEFAULT_CONFIG["lspd"])
            self._set_spin_value(self.spin_hspd, cfg["hspd"], DEFAULT_CONFIG["hspd"])
            self._set_spin_value(self.spin_acc, cfg["acc"], DEFAULT_CONFIG["acc"])
            self._set_spin_value(self.spin_steps, cfg["steps"], DEFAULT_CONFIG["steps"])
        finally:
            self._loading = False
        self._on_steps_changed()
        self._rebuild_shortcuts()
        self._update_hint()

    def _save_config(self):
        cfg = {
            "key_fwd": self._key_text(self.key_fwd_edit),
            "key_back": self._key_text(self.key_back_edit),
            "lspd": self.spin_lspd.value(),
            "hspd": self.spin_hspd.value(),
            "acc": self.spin_acc.value(),
            "steps": self.spin_steps.value(),
        }
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        except Exception as exc:
            self._append_log(f"[!] No se pudo guardar la configuración: {exc}")

    # ------------------------------------------------------------ slots UI
    def _append_log(self, msg):
        self.log_text.append(msg)

    def _set_connected(self, connected):
        self._connected = connected
        if connected:
            self.status_label.setText("Conectado")
            self.status_label.setStyleSheet("color: green; font-weight: bold;")
        else:
            self.status_label.setText("Desconectado")
            self.status_label.setStyleSheet("color: red; font-weight: bold;")
        self._refresh_buttons()

    def _on_mst(self, mst):
        self.mst_label.setText(mst)

    def _on_task_finished(self):
        self._busy = False
        self._moving = False
        self._refresh_buttons()

    def _refresh_buttons(self):
        connected = self._connected
        busy = self._busy

        self.btn_toggle.setEnabled(not busy)
        self.btn_toggle.setText("Desconectar" if connected else "Conectar")
        self.btn_apply.setEnabled(connected and not busy)
        self.btn_test.setEnabled(not busy)

        can_move = connected and not busy and NSC_A1 is not None
        self.btn_fwd.setEnabled(can_move)
        self.btn_back.setEnabled(can_move)
        self.btn_stop.setEnabled(connected)

        self._refresh_shortcuts()
        self._update_hint()

    def _update_hint(self):
        kf = self._key_text(self.key_fwd_edit)
        kb = self._key_text(self.key_back_edit)
        self.hint_label.setText(
            f"Teclas: [{kf}] adelante · [{kb}] atrás "
            "(solo en esta pestaña y con la ventana enfocada)"
        )

    def _rebuild_shortcuts(self):
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts = []

        bindings = (
            (self.key_fwd_edit.keySequence(), +1),
            (self.key_back_edit.keySequence(), -1),
        )
        seen = set()
        for sequence, sign in bindings:
            text = self._sequence_text(sequence)
            if sequence.isEmpty() or sequence.count() != 1 or text in seen:
                continue
            seen.add(text)
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda s=sign: self._on_shortcut_move(s))
            self._shortcuts.append(shortcut)
        self._refresh_shortcuts()

    def _refresh_shortcuts(self, *_args):
        tabs = getattr(self, "tabs", None)
        motion_tab = getattr(self, "motion_tab", None)
        active = (
            self._connected
            and not self._busy
            and NSC_A1 is not None
            and tabs is not None
            and motion_tab is not None
            and tabs.currentWidget() is motion_tab
        )
        for shortcut in self._shortcuts:
            shortcut.setEnabled(active)

    def _on_shortcut_move(self, sign):
        if not self.isActiveWindow():
            return
        widget = QApplication.focusWidget()
        while widget is not None:
            if isinstance(widget, (QKeySequenceEdit, QAbstractSpinBox, QLineEdit)):
                return
            widget = widget.parentWidget()
        self._on_move(sign)

    def _on_keys_changed(self, *_args):
        if self._loading:
            self._update_hint()
            return
        sender = self.sender()
        self._loading = True
        try:
            for edit, default in (
                (self.key_fwd_edit, DEFAULT_CONFIG["key_fwd"]),
                (self.key_back_edit, DEFAULT_CONFIG["key_back"]),
            ):
                sequence = edit.keySequence()
                if sequence.isEmpty() or sequence.count() != 1:
                    edit.setKeySequence(QKeySequence(default))
                    label = "adelante" if edit is self.key_fwd_edit else "atrás"
                    self._append_log(
                        f"[!] Tecla no válida para {label}; restaurada a [{default}]."
                    )
            if self._key_text(self.key_fwd_edit) == self._key_text(self.key_back_edit):
                if sender is self.key_back_edit:
                    edit = self.key_back_edit
                    other_text = self._key_text(self.key_fwd_edit)
                    candidates = (DEFAULT_CONFIG["key_back"], DEFAULT_CONFIG["key_fwd"])
                    label = "atrás"
                else:
                    edit = self.key_fwd_edit
                    other_text = self._key_text(self.key_back_edit)
                    candidates = (DEFAULT_CONFIG["key_fwd"], DEFAULT_CONFIG["key_back"])
                    label = "adelante"
                for candidate in candidates:
                    if candidate != other_text:
                        edit.setKeySequence(QKeySequence(candidate))
                        self._append_log(
                            f"[!] Las teclas no pueden coincidir; {label} restaurada a [{candidate}]."
                        )
                        break
        finally:
            self._loading = False
        self._rebuild_shortcuts()
        self._save_config()
        self._update_hint()

    def _on_steps_changed(self):
        steps = self.spin_steps.value()
        self.lbl_steps_mm.setText(f"≈ {steps / STEPS_PER_MM:.2f} mm")

    def _get_ctrl(self):
        with self._lock:
            return self.ctrl

    def _set_ctrl(self, ctrl):
        with self._lock:
            self.ctrl = ctrl

    def _run_task(self, task, moving=False):
        if self._busy or NSC_A1 is None:
            if NSC_A1 is None:
                self._append_log("[!] Driver no disponible; no se puede operar.")
            return
        self._busy = True
        self._moving = moving
        if moving:
            self._cancel = threading.Event()
        self._refresh_buttons()

        self.worker = HardwareWorker(task)
        self.worker.log.connect(self._append_log)
        self.worker.connected.connect(self._set_connected)
        self.worker.mst.connect(self._on_mst)
        self.worker.finished.connect(self._on_task_finished)
        self.worker.start()

    # ------------------------------------------------------------- tareas
    def _on_toggle_connect(self):
        if self._busy:
            return
        if self._connected:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        lspd = self.spin_lspd.value()
        hspd = self.spin_hspd.value()
        acc = self.spin_acc.value()

        def task(emit_log, emit_connected, emit_mst):
            emit_log("[run] Conectando...")
            ctrl = None
            try:
                ctrl = NSC_A1()
                ctrl.connect()
                ctrl.lspd_set(lspd)
                ctrl.hspd_set(hspd)
                ctrl.acc_set(acc)
                ctrl.eo = True
                ctrl.inc()
                self._set_ctrl(ctrl)
                mst = ctrl.mst()
                emit_log(
                    f"[OK] Conectado. Parámetros aplicados (LSPD={lspd}, "
                    f"HSPD={hspd}, ACC={acc}). Motor habilitado (EO=1). MST={mst!r}"
                )
                if mst is not None:
                    emit_mst(mst)
                emit_connected(True)
            except Exception as exc:
                emit_log(f"[X] No se pudo conectar: {exc}")
                if ctrl is not None:
                    try:
                        ctrl.disconnect()
                    except Exception:
                        pass
                self._set_ctrl(None)
                emit_connected(False)

        self._run_task(task)

    def _disconnect(self):
        def task(emit_log, emit_connected, emit_mst):
            emit_log("[run] Desconectando...")
            ctrl = self._get_ctrl()
            try:
                if ctrl is not None:
                    ctrl.eo = False
                    ctrl.disconnect()
            except Exception as exc:
                emit_log(f"[X] Error al desconectar: {exc}")
            finally:
                self._set_ctrl(None)
                emit_log("[OK] Desconectado")
                emit_connected(False)

        self._run_task(task)

    def _on_apply(self):
        if self._busy:
            return
        lspd = self.spin_lspd.value()
        hspd = self.spin_hspd.value()
        acc = self.spin_acc.value()

        def task(emit_log, emit_connected, emit_mst):
            ctrl = self._get_ctrl()
            if ctrl is None:
                emit_log("[!] No conectado.")
                return
            try:
                ctrl.lspd_set(lspd)
                ctrl.hspd_set(hspd)
                ctrl.acc_set(acc)
                emit_log(f"[OK] Parámetros aplicados: LSPD={lspd}, HSPD={hspd}, ACC={acc}")
            except Exception as exc:
                emit_log(f"[X] {exc}")

        self._run_task(task)
        self._save_config()

    def _on_test(self):
        if self._busy:
            return
        lspd = self.spin_lspd.value()

        def task(emit_log, emit_connected, emit_mst):
            ctrl = self._get_ctrl()
            opened_here = ctrl is None
            try:
                if opened_here:
                    emit_log("[run] Abriendo sesión temporal para el test...")
                    ctrl = NSC_A1()
                    ctrl.connect()
                    ctrl.lspd_set(lspd)
                ver = ctrl.ver()
                ident = ctrl.id()
                mst = ctrl.mst()
                emit_log(f"[OK] VER={ver!r}  ID={ident!r}  MST={mst!r}")
                if mst is not None:
                    emit_mst(mst)
            except Exception as exc:
                emit_log(f"[X] Test de conexión falló: {exc}")
            finally:
                if opened_here and ctrl is not None:
                    try:
                        ctrl.disconnect()
                    except Exception:
                        pass
                    self._set_ctrl(None)
                    emit_connected(False)

        self._run_task(task)

    def _on_move(self, sign):
        if self._busy or not self._connected:
            return
        steps = self.spin_steps.value()

        def task(emit_log, emit_connected, emit_mst):
            ctrl = self._get_ctrl()
            if ctrl is None:
                emit_log("[!] No conectado.")
                return
            target = sign * steps
            emit_log(f"[run] Moviendo {target:+d} pasos ({abs(target) / STEPS_PER_MM:.2f} mm)...")
            try:
                ctrl.x(target)
                if self._wait_idle(ctrl):
                    emit_log("[OK] Movimiento completo")
                    mst = ctrl.mst()
                    if mst is not None:
                        emit_mst(mst)
                else:
                    ctrl.stop()
                    emit_log("[!] Movimiento detenido (STOP o timeout)")
            except Exception as exc:
                emit_log(f"[X] {exc}")

        self._run_task(task, moving=True)

    def _on_stop(self):
        if not self._connected:
            return
        if self._moving:
            self._cancel.set()
            self._append_log("[!] STOP solicitado...")
            return

        def task(emit_log, emit_connected, emit_mst):
            ctrl = self._get_ctrl()
            try:
                if ctrl is not None:
                    ctrl.stop()
                    emit_log("[OK] STOP enviado")
            except Exception as exc:
                emit_log(f"[X] {exc}")

        self._run_task(task)

    def _wait_idle(self, ctrl, timeout=MOTION_TIMEOUT_S):
        """Espera a MST==0; retorna True si terminó, False si cancelado/timeout."""
        inicio = time.monotonic()
        saw_motion = False
        time.sleep(0.15)
        while True:
            if self._cancel.is_set():
                return False
            if time.monotonic() - inicio >= timeout:
                return False
            try:
                mst = ctrl.mst()
            except Exception:
                mst = None
            if mst is not None and mst != "0":
                saw_motion = True
            if mst == "0" and (saw_motion or time.monotonic() - inicio >= GRACE_S):
                return True
            time.sleep(MOTION_POLL_S)

    def closeEvent(self, event):
        self._cancel.set()
        ctrl = self._get_ctrl()
        if ctrl is not None:
            try:
                ctrl.eo = False
                ctrl.disconnect()
            except Exception:
                pass
        self._save_config()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = ControllerGUI()
    window.show()
    sys.exit(app.exec_())
