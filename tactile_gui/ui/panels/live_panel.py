"""
Live data panel: side-by-side 3-D tactile views + 2-D force/position plots.

Updated by a QTimer at GUI_UPDATE_HZ.  All data comes from SharedDataStore.
"""

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QGroupBox, QLabel,
    QSizePolicy,
)
from PySide6.QtCore import Qt

from ...config import SENSOR_SNS, SENSOR_LABELS
from ...core import SharedDataStore
from ..widgets.tactile_3d_widget import Tactile3DWidget
from ..widgets.force_plot_widget import ForcePlotWidget


class LivePanel(QWidget):
    """
    Shows:
      - Two 3-D GLViewWidgets side by side (one per sensor)
      - A force/position time-series plot below them
    """

    def __init__(self, store: SharedDataStore, parent=None):
        super().__init__(parent)
        self._store = store
        self._build_ui()

    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        splitter = QSplitter(Qt.Vertical)
        splitter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # ---- 3-D views (top) -----------------------------------------
        top_widget = QWidget()
        top_layout = QHBoxLayout(top_widget)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(6)

        self._tac_widgets: dict[str, Tactile3DWidget] = {}
        for sn in SENSOR_SNS:
            label = SENSOR_LABELS.get(sn, sn)
            w = Tactile3DWidget(title=label, parent=self)
            self._tac_widgets[sn] = w
            top_layout.addWidget(w)

        splitter.addWidget(top_widget)

        # ---- Force / position plots (bottom) -------------------------
        self._force_plot = ForcePlotWidget(parent=self)
        splitter.addWidget(self._force_plot)

        # 60/40 split
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        root.addWidget(splitter)

    # ------------------------------------------------------------------
    # Called by main window's QTimer
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        """Pull latest data from the store and update all sub-widgets."""
        # Update 3-D views
        for sn, w in self._tac_widgets.items():
            snap = self._store.get_tactile_snapshot(sn)
            if snap and snap.index >= 0:
                w.update_frame(snap)

        # Push to force plot buffers
        tac_snaps = {
            sn: self._store.get_tactile_snapshot(sn)
            for sn in SENSOR_SNS
        }
        # Only push if we have at least one valid tactile snapshot
        valid_tac = {sn: s for sn, s in tac_snaps.items() if s is not None}
        if valid_tac:
            self._force_plot.push(valid_tac)

        self._force_plot.refresh()
