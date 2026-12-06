"""
Recording & Playback panel.

Recording tab:
  - Start / Stop recording buttons with elapsed timer
  - Frame count per sensor
  - Save directory display

Playback tab:
  - Session browser (list of saved folders)
  - Frame scrubber slider
  - Play / Pause / Step controls
  - Side-by-side 3-D views with force plots (reuses the same widget classes)
"""

import os
import time
import threading
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QPushButton, QLabel,
    QTabWidget, QListWidget, QListWidgetItem, QSplitter, QSlider,
    QFileDialog, QSizePolicy, QMessageBox,
)
from PySide6.QtCore import Qt, QTimer, Signal, Slot

from ...config import SENSOR_SNS, SENSOR_LABELS, DEFAULT_RECORD_DIR
from ...core import SharedDataStore, DataRecorder, PlaybackSession
from ..widgets.tactile_3d_widget import Tactile3DWidget
from ..widgets.force_plot_widget import ForcePlotWidget


class RecordingPanel(QWidget):
    """
    Recording tab: start/stop, show live counts.
    """

    def __init__(self, store: SharedDataStore, recorder: DataRecorder, parent=None):
        super().__init__(parent)
        self._store = store
        self._recorder = recorder
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(500)
        self._elapsed_timer.timeout.connect(self._update_elapsed)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # --- Save-dir ---
        dir_box = QGroupBox("Save Location")
        dir_layout = QHBoxLayout(dir_box)
        self._lbl_dir = QLabel(os.path.abspath(DEFAULT_RECORD_DIR))
        self._lbl_dir.setWordWrap(True)
        self._lbl_dir.setStyleSheet("color:#aaa; font-size:9pt;")
        dir_layout.addWidget(self._lbl_dir)
        btn_browse = QPushButton("Browse…")
        btn_browse.setFixedWidth(80)
        btn_browse.clicked.connect(self._browse)
        dir_layout.addWidget(btn_browse)
        layout.addWidget(dir_box)

        # --- Record controls ---
        rec_box = QGroupBox("Recording")
        rec_layout = QVBoxLayout(rec_box)

        row1 = QHBoxLayout()
        self._btn_record = QPushButton("● Start Recording")
        self._btn_record.setStyleSheet(
            "QPushButton { background:#b71c1c; color:white; font-size:12pt; padding:6px; }"
            "QPushButton:disabled { background:#424242; }"
        )
        self._btn_record.clicked.connect(self._toggle_record)
        row1.addWidget(self._btn_record)
        rec_layout.addLayout(row1)

        self._lbl_elapsed = QLabel("Elapsed: 0.0 s")
        self._lbl_elapsed.setStyleSheet("font-size:11pt; color:#80cbc4;")
        rec_layout.addWidget(self._lbl_elapsed)

        # Frame counts
        self._frame_labels: dict[str, QLabel] = {}
        for sn in SENSOR_SNS:
            lbl = QLabel(f"{SENSOR_LABELS.get(sn, sn)}: 0 frames")
            lbl.setStyleSheet("color:#ccc; font-size:10pt;")
            self._frame_labels[sn] = lbl
            rec_layout.addWidget(lbl)

        layout.addWidget(rec_box)
        layout.addStretch()

    # ------------------------------------------------------------------

    @Slot()
    def _toggle_record(self):
        if not self._recorder.is_recording:
            self._recorder.start()
            self._elapsed_timer.start()
            self._btn_record.setText("■ Stop Recording")
            self._btn_record.setStyleSheet(
                "QPushButton { background:#1b5e20; color:white; font-size:12pt; padding:6px; }"
            )
        else:
            folder = self._recorder.stop()
            self._elapsed_timer.stop()
            self._btn_record.setText("● Start Recording")
            self._btn_record.setStyleSheet(
                "QPushButton { background:#b71c1c; color:white; font-size:12pt; padding:6px; }"
            )
            QMessageBox.information(
                self, "Recording saved",
                f"Data saved to:\n{folder}"
            )

    @Slot()
    def _update_elapsed(self):
        self._lbl_elapsed.setText(f"Elapsed: {self._recorder.elapsed:.1f} s")
        counts = self._recorder.frame_counts
        for sn, lbl in self._frame_labels.items():
            c = counts.get(sn, 0)
            lbl.setText(f"{SENSOR_LABELS.get(sn, sn)}: {c} frames")

    @Slot()
    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Select save folder",
                                                  DEFAULT_RECORD_DIR)
        if folder:
            self._recorder._base_dir = folder
            self._lbl_dir.setText(folder)


class PlaybackPanel(QWidget):
    """
    Playback tab: browse sessions, scrub through frames, play animation.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._session: PlaybackSession | None = None
        self._frame_idx = 0
        self._playing = False
        self._play_timer = QTimer(self)
        self._play_timer.setInterval(50)   # 20 FPS playback
        self._play_timer.timeout.connect(self._step_frame)
        self._build_ui()
        self._refresh_session_list()

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        # Left: session list
        left = QWidget()
        left.setFixedWidth(220)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("Saved Sessions:"))
        self._session_list = QListWidget()
        self._session_list.currentRowChanged.connect(self._on_session_selected)
        ll.addWidget(self._session_list)
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self._refresh_session_list)
        ll.addWidget(btn_refresh)
        btn_browse = QPushButton("Browse folder…")
        btn_browse.clicked.connect(self._browse_session)
        ll.addWidget(btn_browse)
        root.addWidget(left)

        # Right: viewer
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)

        # 3-D viewers (two side by side)
        top = QWidget()
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        self._pb_tac = {}
        for i, sn in enumerate(SENSOR_SNS):
            lbl = SENSOR_LABELS.get(sn, sn) + " (Playback)"
            w = Tactile3DWidget(title=lbl, parent=self)
            self._pb_tac[sn] = w
            top_layout.addWidget(w)

        # Force plot
        self._pb_force = ForcePlotWidget(parent=self)
        self._pb_force.setMaximumHeight(240)

        splitter = QSplitter(Qt.Vertical)
        splitter.addWidget(top)
        splitter.addWidget(self._pb_force)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        rl.addWidget(splitter)

        # Playback controls
        ctrl = QWidget()
        cl = QHBoxLayout(ctrl)
        cl.setContentsMargins(4, 4, 4, 4)

        self._slider = QSlider(Qt.Horizontal)
        self._slider.setMinimum(0)
        self._slider.setMaximum(0)
        self._slider.valueChanged.connect(self._on_scrub)
        cl.addWidget(self._slider, stretch=3)

        self._lbl_frame = QLabel("0 / 0")
        self._lbl_frame.setFixedWidth(80)
        cl.addWidget(self._lbl_frame)

        self._btn_play = QPushButton("▶ Play")
        self._btn_play.setCheckable(True)
        self._btn_play.toggled.connect(self._on_play_toggle)
        cl.addWidget(self._btn_play)

        btn_rewind = QPushButton("◀◀")
        btn_rewind.clicked.connect(self._rewind)
        cl.addWidget(btn_rewind)

        btn_step = QPushButton("▶|")
        btn_step.clicked.connect(self._step_frame)
        cl.addWidget(btn_step)

        rl.addWidget(ctrl)
        root.addWidget(right)

    # ------------------------------------------------------------------
    # Session list helpers
    # ------------------------------------------------------------------

    def _refresh_session_list(self):
        self._session_list.clear()
        sessions = PlaybackSession.list_sessions(DEFAULT_RECORD_DIR)
        for path in sessions:
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, path)
            self._session_list.addItem(item)

    @Slot()
    def _browse_session(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select session folder", DEFAULT_RECORD_DIR
        )
        if folder:
            self._load_session(folder)

    @Slot(int)
    def _on_session_selected(self, row: int):
        item = self._session_list.item(row)
        if item:
            self._load_session(item.data(Qt.UserRole))

    def _load_session(self, path: str):
        sess = PlaybackSession(path)
        if not sess.load():
            QMessageBox.warning(self, "Load failed",
                                f"Could not load session:\n{path}")
            return
        self._session = sess
        self._frame_idx = 0
        self._slider.setMaximum(max(0, sess.n_frames - 1))
        self._slider.setValue(0)
        self._pb_force.reset()
        self._render_frame(0)

    # ------------------------------------------------------------------
    # Playback helpers
    # ------------------------------------------------------------------

    @Slot(int)
    def _on_scrub(self, val: int):
        if not self._playing:
            self._frame_idx = val
            self._render_frame(val)

    @Slot(bool)
    def _on_play_toggle(self, checked: bool):
        self._playing = checked
        if checked:
            self._btn_play.setText("⏸ Pause")
            self._play_timer.start()
        else:
            self._btn_play.setText("▶ Play")
            self._play_timer.stop()

    @Slot()
    def _step_frame(self):
        if self._session is None:
            return
        self._frame_idx = (self._frame_idx + 1) % max(1, self._session.n_frames)
        self._slider.setValue(self._frame_idx)
        self._render_frame(self._frame_idx)

    @Slot()
    def _rewind(self):
        self._frame_idx = 0
        self._slider.setValue(0)
        self._pb_force.reset()
        if self._session:
            self._render_frame(0)

    def _render_frame(self, idx: int):
        if self._session is None:
            return
        sensor_frames, hand_info = self._session.get_frame(idx)
        self._lbl_frame.setText(f"{idx} / {self._session.n_frames - 1}")

        # Map suffix back to SN for display
        sn_order = list(SENSOR_SNS)
        for i, (suffix, frame) in enumerate(sensor_frames.items()):
            if i < len(sn_order):
                sn = sn_order[i]
                self._pb_tac[sn].update_frame(frame)

        # Dummy hand snap for force plot
        if hand_info is not None:
            valid_tac = {}
            for i, (suffix, frame) in enumerate(sensor_frames.items()):
                if i < len(sn_order):
                    valid_tac[sn_order[i]] = frame
            if valid_tac:
                self._pb_force.push(valid_tac)
                self._pb_force.refresh()


class RecordPlaybackPanel(QWidget):
    """
    Top-level panel that contains a QTabWidget with:
      - Tab 0: Recording
      - Tab 1: Playback
    """

    def __init__(self, store: SharedDataStore, recorder: DataRecorder, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        tabs = QTabWidget()
        self._recording = RecordingPanel(store, recorder, parent=self)
        self._playback  = PlaybackPanel(parent=self)
        tabs.addTab(self._recording, "Record")
        tabs.addTab(self._playback,  "Playback")
        layout.addWidget(tabs)

    @property
    def recording_tab(self) -> RecordingPanel:
        return self._recording

    @property
    def playback_tab(self) -> PlaybackPanel:
        return self._playback
