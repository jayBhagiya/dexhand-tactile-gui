"""
Main application window.

Layout
------
┌──────────────┬────────────────────────────────────────────┐
│              │  Tab: Live View  │  Tab: Record/Playback   │
│ ControlPanel │────────────────────────────────────────────│
│              │         LivePanel / RecordPlaybackPanel     │
└──────────────┴────────────────────────────────────────────┘
│                        StatusWidget                        │
└────────────────────────────────────────────────────────────┘

A single QTimer drives all GUI refresh at GUI_UPDATE_HZ.
"""

import sys
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QSplitter, QTabWidget,
    QStatusBar,
)
from PySide6.QtCore import Qt, QTimer

from ..config import GUI_UPDATE_HZ, SENSOR_SNS
from ..core import SharedDataStore, HandController, Tac3DReceiver, DataRecorder
from .panels import ControlPanel, LivePanel, RecordPlaybackPanel
from .widgets import StatusWidget


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("DexHand Tactile GUI")
        self.resize(1400, 900)

        # ------------------------------------------------------------------
        # Core objects
        # ------------------------------------------------------------------
        self._store      = SharedDataStore()
        self._tac_recv   = Tac3DReceiver(self._store)
        self._hand_ctrl  = HandController(self._store)
        self._recorder   = DataRecorder(self._store)

        # ------------------------------------------------------------------
        # Build UI
        # ------------------------------------------------------------------
        self._build_ui()
        self._apply_dark_theme()

        # ------------------------------------------------------------------
        # Central refresh timer
        # ------------------------------------------------------------------
        self._timer = QTimer(self)
        self._timer.setInterval(int(1000 / GUI_UPDATE_HZ))
        self._timer.timeout.connect(self._refresh)
        self._timer.start()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(4, 4, 4, 4)
        root_layout.setSpacing(0)

        splitter = QSplitter(Qt.Horizontal)

        # Left panel – controls
        self._ctrl_panel = ControlPanel(
            store=self._store,
            hand_ctrl=self._hand_ctrl,
            tac_receiver=self._tac_recv,
            parent=self,
        )
        self._ctrl_panel.server_started.connect(self._on_server_started)
        self._ctrl_panel.server_stopped.connect(self._on_server_stopped)
        splitter.addWidget(self._ctrl_panel)

        # Right – tabbed views
        right_tabs = QTabWidget()
        right_tabs.setDocumentMode(True)

        self._live_panel = LivePanel(store=self._store, parent=self)
        right_tabs.addTab(self._live_panel, "Live View")

        self._rec_panel = RecordPlaybackPanel(
            store=self._store, recorder=self._recorder, parent=self
        )
        right_tabs.addTab(self._rec_panel, "Record / Playback")

        splitter.addWidget(right_tabs)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([290, 1110])

        root_layout.addWidget(splitter)

        # Status bar
        self._status_widget = StatusWidget(parent=self)
        status_bar = QStatusBar()
        status_bar.addPermanentWidget(self._status_widget, stretch=1)
        self.setStatusBar(status_bar)

    # ------------------------------------------------------------------
    # Theme
    # ------------------------------------------------------------------

    def _apply_dark_theme(self):
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #12121f;
                color: #e0e0e0;
            }
            QGroupBox {
                border: 1px solid #333;
                border-radius: 4px;
                margin-top: 8px;
                padding-top: 4px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 8px;
                color: #90caf9;
            }
            QPushButton {
                background: #1e1e3a;
                color: #e0e0e0;
                border: 1px solid #444;
                border-radius: 4px;
                padding: 4px 10px;
            }
            QPushButton:hover  { background: #2a2a50; }
            QPushButton:pressed{ background: #111128; }
            QTabWidget::pane   { border: 1px solid #333; }
            QTabBar::tab {
                background: #1e1e3a;
                color: #aaa;
                padding: 6px 16px;
                border: 1px solid #333;
            }
            QTabBar::tab:selected { background: #2a2a50; color: #fff; }
            QSlider::groove:horizontal {
                height: 6px; background: #2a2a50; border-radius: 3px;
            }
            QSlider::handle:horizontal {
                width: 14px; height: 14px; margin: -4px 0;
                background: #90caf9; border-radius: 7px;
            }
            QListWidget {
                background: #1a1a30;
                color: #ccc;
                border: 1px solid #333;
            }
            QListWidget::item:selected { background: #2a3a6e; }
            QDoubleSpinBox, QSpinBox {
                background: #1a1a30;
                color: #e0e0e0;
                border: 1px solid #444;
                border-radius: 3px;
                padding: 2px 4px;
            }
        """)

    # ------------------------------------------------------------------
    # Timer callback
    # ------------------------------------------------------------------

    def _refresh(self):
        # Status bar
        self._status_widget.set_server(self._store.server_running)
        self._status_widget.set_hand(
            self._store.hand_acquired,
            error=self._store.get_hand_snapshot().error_flag,
        )
        for sn in SENSOR_SNS:
            # If the server is not running, sensors cannot be connected
            connected = (
                self._store.server_running
                and self._store.sensors_connected.get(sn, False)
            )
            self._status_widget.set_sensor(sn, connected)
        hand = self._store.get_hand_snapshot()
        self._status_widget.set_task(hand.now_task)

        # Control panel buttons
        self._ctrl_panel.update_from_store()

        # Live panel (only if it's visible)
        self._live_panel.refresh()

    # ------------------------------------------------------------------
    # Signals from control panel
    # ------------------------------------------------------------------

    def _on_server_started(self):
        self.statusBar().showMessage("Server started.", 3000)

    def _on_server_stopped(self):
        self.statusBar().showMessage("Server stopped.", 3000)

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def closeEvent(self, event):
        self._timer.stop()
        if self._recorder.is_recording:
            self._recorder.stop()
        event.accept()
