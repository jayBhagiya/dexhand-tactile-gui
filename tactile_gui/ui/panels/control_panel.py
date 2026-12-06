"""
Control panel: server lifecycle, sensor calibration, and gripper commands.

All blocking SDK calls are routed through HandController's background
dispatcher so the panel/GUI thread never blocks.
"""

import threading
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QPushButton,
    QLabel, QDoubleSpinBox, QTextEdit, QSizePolicy, QSplitter,
    QScrollArea,
)
from PySide6.QtCore import Qt, Signal, QObject, Slot
from PySide6.QtGui import QTextCursor

from ...config import DEXHAND_IP, DEXHAND_PORT, TAC3D_PORT, SENSOR_SNS
from ...core import HandController, Tac3DReceiver, SharedDataStore


class _SignalBridge(QObject):
    """Bridge so background threads can safely post log messages to the GUI."""
    log_msg = Signal(str)
    busy_changed = Signal(bool)


class ControlPanel(QWidget):
    """
    Left-side control panel.

    Signals
    -------
    server_started : emitted after the server is successfully started
    server_stopped : emitted after the server is stopped
    """

    server_started = Signal()
    server_stopped = Signal()

    def __init__(
        self,
        store: SharedDataStore,
        hand_ctrl: HandController,
        tac_receiver: Tac3DReceiver,
        parent=None,
    ):
        super().__init__(parent)
        self._store = store
        self._hand_ctrl = hand_ctrl
        self._tac_receiver = tac_receiver
        self._bridge = _SignalBridge()
        self._bridge.log_msg.connect(self._append_log)
        self._bridge.busy_changed.connect(self._on_busy_changed)

        # Patch log callback into hand controller
        self._hand_ctrl._log = self._log

        self._build_ui()
        self.setMinimumWidth(280)
        self.setMaximumWidth(320)

    # ------------------------------------------------------------------
    # Build UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        # Wrap in a scroll area so all groups are reachable on small screens
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        # ── Connection info ─────────────────────────────────────────────
        info_box = QGroupBox("Connection")
        info_layout = QVBoxLayout(info_box)
        info_layout.addWidget(QLabel(f"DexHand IP:  {DEXHAND_IP}"))
        info_layout.addWidget(QLabel(f"DexHand Port:  {DEXHAND_PORT}"))
        info_layout.addWidget(QLabel(f"Tac3D Port:  {TAC3D_PORT}"))
        layout.addWidget(info_box)

        # ── Server ──────────────────────────────────────────────────────
        svr_box = QGroupBox("Server")
        svr_layout = QHBoxLayout(svr_box)
        self._btn_start = QPushButton("Start Server")
        self._btn_start.setStyleSheet("QPushButton { background:#1b5e20; color:white; }"
                                      "QPushButton:hover { background:#2e7d32; }"
                                      "QPushButton:disabled { background:#424242; }")
        self._btn_stop = QPushButton("Stop Server")
        self._btn_stop.setStyleSheet("QPushButton { background:#b71c1c; color:white; }"
                                     "QPushButton:hover { background:#c62828; }"
                                     "QPushButton:disabled { background:#424242; }")
        self._btn_stop.setEnabled(False)
        svr_layout.addWidget(self._btn_start)
        svr_layout.addWidget(self._btn_stop)
        self._btn_start.clicked.connect(self._start_server)
        self._btn_stop.clicked.connect(self._stop_server)
        layout.addWidget(svr_box)

        # ── Hand Initialisation ─────────────────────────────────────────
        init_box = QGroupBox("Hand Initialisation")
        init_layout = QVBoxLayout(init_box)

        self._btn_acquire = QPushButton("Acquire Hand Control")
        self._btn_acquire.setEnabled(False)
        self._btn_acquire.clicked.connect(self._acquire)
        init_layout.addWidget(self._btn_acquire)

        self._btn_release = QPushButton("Release Hand")
        self._btn_release.setEnabled(False)
        self._btn_release.setStyleSheet("QPushButton { background:#e65100; color:white; }"
                                        "QPushButton:disabled { background:#424242; }")
        self._btn_release.clicked.connect(self._release)
        init_layout.addWidget(self._btn_release)

        self._btn_clear_error = QPushButton("Clear Hand Error")
        self._btn_clear_error.setEnabled(False)
        self._btn_clear_error.setToolTip("Call when hand reports 'DexHand is in error' — clears the error state so commands are accepted again.")
        self._btn_clear_error.setStyleSheet("QPushButton { background:#4a148c; color:white; }"
                                            "QPushButton:hover { background:#6a1b9a; }"
                                            "QPushButton:disabled { background:#424242; }")
        self._btn_clear_error.clicked.connect(self._clear_hand_error)
        init_layout.addWidget(self._btn_clear_error)

        layout.addWidget(init_box)

        # ── Calibration ─────────────────────────────────────────────────
        cal_box = QGroupBox("Calibration")
        cal_layout = QVBoxLayout(cal_box)

        self._btn_set_home = QPushButton("Set Home Position")
        self._btn_set_home.setEnabled(False)
        self._btn_set_home.setToolTip("Find gripper zero point (0 mm = fully open)")
        self._btn_set_home.clicked.connect(self._set_home)
        cal_layout.addWidget(self._btn_set_home)

        self._btn_cal_force = QPushButton("Calibrate Hand Force Zero")
        self._btn_cal_force.setEnabled(False)
        self._btn_cal_force.clicked.connect(self._calibrate_hand_force)
        cal_layout.addWidget(self._btn_cal_force)

        self._btn_cal_tac = QPushButton("Calibrate Tactile Sensors")
        self._btn_cal_tac.setEnabled(False)
        self._btn_cal_tac.setToolTip("Zero tactile sensors – ensure no contact first!")
        self._btn_cal_tac.clicked.connect(self._calibrate_tac)
        cal_layout.addWidget(self._btn_cal_tac)

        layout.addWidget(cal_box)

        # ── Gripper Position ────────────────────────────────────────────
        pos_box = QGroupBox("Gripper Position  (0mm = open · 50mm = closed)")
        pos_layout = QVBoxLayout(pos_box)

        # Live readout
        pos_read_row = QHBoxLayout()
        pos_read_row.addWidget(QLabel("Current:"))
        self._lbl_pos = QLabel("— mm")
        self._lbl_pos.setStyleSheet("color:#80cbc4; font-size:13pt; font-weight:bold;")
        pos_read_row.addWidget(self._lbl_pos)
        pos_read_row.addStretch()
        pos_layout.addLayout(pos_read_row)

        # Goto row: −5 / spinbox / +5 / Move  (no spinbox up/down arrows needed)
        goto_row = QHBoxLayout()
        goto_row.addWidget(QLabel("Go to:"))
        self._spin_pos = QDoubleSpinBox()
        self._spin_pos.setRange(0.0, 50.0)
        self._spin_pos.setValue(0.0)
        self._spin_pos.setSuffix(" mm")
        self._spin_pos.setSingleStep(5.0)
        self._spin_pos.setButtonSymbols(QDoubleSpinBox.NoButtons)
        goto_row.addWidget(self._spin_pos)
        btn_pos_dec = QPushButton("-")
        btn_pos_dec.setFixedWidth(32)
        btn_pos_dec.clicked.connect(
            lambda: self._spin_pos.setValue(
                max(0.0, self._spin_pos.value() - 5.0))
        )
        btn_pos_inc = QPushButton("+")
        btn_pos_inc.setFixedWidth(32)
        btn_pos_inc.clicked.connect(
            lambda: self._spin_pos.setValue(
                min(50.0, self._spin_pos.value() + 5.0))
        )
        goto_row.addWidget(btn_pos_dec)
        goto_row.addWidget(btn_pos_inc)
        self._btn_goto = QPushButton("Move")
        self._btn_goto.setEnabled(False)
        self._btn_goto.clicked.connect(self._goto_pos)
        goto_row.addWidget(self._btn_goto)
        pos_layout.addLayout(goto_row)

        # Quick-open and Force-Stop row
        open_stop_row = QHBoxLayout()
        self._btn_open = QPushButton("Open  (0 mm)")
        self._btn_open.setEnabled(False)
        self._btn_open.clicked.connect(self._open)
        open_stop_row.addWidget(self._btn_open)

        self._btn_stop_motion = QPushButton("STOP")
        self._btn_stop_motion.setEnabled(False)
        self._btn_stop_motion.setStyleSheet(
            "QPushButton { background:#b71c1c; color:white; font-weight:bold; }"
            "QPushButton:disabled { background:#424242; }"
        )
        self._btn_stop_motion.clicked.connect(self._stop_motion)
        open_stop_row.addWidget(self._btn_stop_motion)
        pos_layout.addLayout(open_stop_row)

        layout.addWidget(pos_box)

        # ── Grasp Control ───────────────────────────────────────────────
        grasp_box = QGroupBox("Grasp Control")
        grasp_layout = QVBoxLayout(grasp_box)

        self._btn_contact = QPushButton("Contact Object")
        self._btn_contact.setEnabled(False)
        self._btn_contact.clicked.connect(self._contact)
        grasp_layout.addWidget(self._btn_contact)

        # Force row: label + spinbox (no built-in arrows) + explicit − / + buttons
        force_row = QHBoxLayout()
        force_row.addWidget(QLabel("Force:"))
        self._spin_force = QDoubleSpinBox()
        self._spin_force.setRange(0.5, 20.0)
        self._spin_force.setValue(5.0)
        self._spin_force.setSuffix(" N")
        self._spin_force.setSingleStep(0.5)
        self._spin_force.setButtonSymbols(QDoubleSpinBox.NoButtons)
        force_row.addWidget(self._spin_force)

        btn_fdec = QPushButton("-")
        btn_fdec.setFixedWidth(28)
        btn_fdec.clicked.connect(
            lambda: self._spin_force.setValue(
                max(self._spin_force.minimum(),
                    self._spin_force.value() - self._spin_force.singleStep())
            )
        )
        btn_finc = QPushButton("+")
        btn_finc.setFixedWidth(28)
        btn_finc.clicked.connect(
            lambda: self._spin_force.setValue(
                min(self._spin_force.maximum(),
                    self._spin_force.value() + self._spin_force.singleStep())
            )
        )
        force_row.addWidget(btn_fdec)
        force_row.addWidget(btn_finc)
        grasp_layout.addLayout(force_row)

        self._btn_grasp = QPushButton("Grasp")
        self._btn_grasp.setEnabled(False)
        self._btn_grasp.clicked.connect(self._grasp)
        grasp_layout.addWidget(self._btn_grasp)

        layout.addWidget(grasp_box)

        # ── Log console ─────────────────────────────────────────────────
        log_box = QGroupBox("Log")
        log_layout = QVBoxLayout(log_box)
        self._log_view = QTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMinimumHeight(100)
        self._log_view.setMaximumHeight(200)
        self._log_view.setStyleSheet("background:#0d0d1a; color:#c8e6c9; font-family:Consolas; font-size:9pt;")
        log_layout.addWidget(self._log_view)
        layout.addWidget(log_box)

        layout.addStretch()
        scroll.setWidget(inner)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

    # ------------------------------------------------------------------
    # Slot implementations
    # ------------------------------------------------------------------

    @Slot()
    def _start_server(self):
        self._hand_ctrl.init_client()
        self._tac_receiver.start()
        self._hand_ctrl.start_server(done_callback=self._on_server_started)
        self._set_busy(True)

    @Slot()
    def _stop_server(self):
        self._hand_ctrl.stop_server(done_callback=self._on_server_stopped)
        self._set_busy(True)

    @Slot()
    def _acquire(self):
        self._hand_ctrl.acquire_and_calibrate(done_callback=self._on_hand_ready)
        self._set_busy(True)

    @Slot()
    def _set_home(self):
        self._hand_ctrl.do_set_home(done_callback=lambda: self._set_busy(False))
        self._set_busy(True)

    @Slot()
    def _calibrate_hand_force(self):
        self._hand_ctrl.do_calibrate_force_zero(done_callback=lambda: self._set_busy(False))
        self._set_busy(True)

    @Slot()
    def _calibrate_tac(self):
        self._tac_receiver.calibrate_all()
        self._log("Tactile sensors calibrated (zero set).")

    @Slot()
    def _contact(self):
        self._hand_ctrl.contact(done_callback=lambda: self._set_busy(False))
        self._set_busy(True)

    @Slot()
    def _grasp(self):
        force = self._spin_force.value()
        self._hand_ctrl.grasp(force=force, done_callback=lambda: self._set_busy(False))
        self._set_busy(True)

    @Slot()
    def _open(self):
        # 0 mm = fully open (convention: 0 = open, 50 = closed)
        self._hand_ctrl.open_hand(pos=0.0, done_callback=lambda: self._set_busy(False))
        self._set_busy(True)

    @Slot()
    def _goto_pos(self):
        pos = self._spin_pos.value()
        self._hand_ctrl.open_hand(pos=pos, done_callback=lambda: self._set_busy(False))
        self._set_busy(True)

    @Slot()
    def _stop_motion(self):
        """Immediately stop any ongoing gripper motion."""
        self._hand_ctrl.stop_motion()
        self._log("Motion stopped.")

    @Slot()
    def _clear_hand_error(self):
        """Clear DexHand error state so further commands are accepted."""
        self._hand_ctrl.clear_hand_error(done_callback=lambda: self._set_busy(False))
        self._set_busy(True)

    @Slot()
    def _release(self):
        self._hand_ctrl.release_hand(done_callback=self._on_hand_released)
        self._set_busy(True)

    # ------------------------------------------------------------------
    # Done callbacks (run on background thread → use signal)
    # ------------------------------------------------------------------

    def _on_server_started(self):
        self._bridge.busy_changed.emit(False)
        self.server_started.emit()

    def _on_server_stopped(self):
        self._bridge.busy_changed.emit(False)
        self.server_stopped.emit()

    def _on_hand_ready(self):
        self._bridge.busy_changed.emit(False)

    def _on_hand_released(self):
        self._bridge.busy_changed.emit(False)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _log(self, msg: str) -> None:
        self._bridge.log_msg.emit(msg)

    @Slot(str)
    def _append_log(self, msg: str) -> None:
        self._log_view.append(msg)
        self._log_view.moveCursor(QTextCursor.End)

    def _set_busy(self, busy: bool) -> None:
        # Can be called from any thread
        self._bridge.busy_changed.emit(busy)

    @Slot(bool)
    def _on_busy_changed(self, busy: bool) -> None:
        """Update button states on the GUI thread."""
        self._update_button_states()

    def update_from_store(self) -> None:
        """Called by the main window's QTimer to refresh button states and position."""
        self._update_button_states()
        # Update live position readout
        hand = self._store.get_hand_snapshot()
        if hand.now_pos is not None and hand.received_at > 0:
            self._lbl_pos.setText(f"{hand.now_pos:.1f} mm")

    def _update_button_states(self) -> None:
        server_up  = self._store.server_running
        hand_ready = self._store.hand_acquired
        busy       = self._hand_ctrl.is_busy

        self._btn_start.setEnabled(not server_up and not busy)
        self._btn_stop.setEnabled(server_up and not busy)
        self._btn_acquire.setEnabled(server_up and not hand_ready and not busy)
        self._btn_release.setEnabled(hand_ready and not busy)

        self._btn_set_home.setEnabled(hand_ready and not busy)
        self._btn_cal_force.setEnabled(hand_ready and not busy)
        self._btn_cal_tac.setEnabled(server_up and not busy)

        self._btn_contact.setEnabled(hand_ready and not busy)
        self._btn_grasp.setEnabled(hand_ready and not busy)
        self._btn_open.setEnabled(hand_ready and not busy)
        self._btn_goto.setEnabled(hand_ready and not busy)
        # STOP is always available when hand is acquired (works during motion)
        self._btn_stop_motion.setEnabled(hand_ready)
        # Clear error is available whenever the server is up, even while busy
        self._btn_clear_error.setEnabled(server_up)
