"""
Real-time 2-D tactile force & moment plot widget.

Two plots:
  Top    : Resultant Force  – Fx, Fy, Fz  for each sensor finger
  Bottom : Resultant Moment – Mx, My, Mz  for each sensor finger

Each component+finger combo is a separate curve.  Checkboxes below each
plot let the user show/hide individual components and/or fingers.

The x-axis is a fixed rolling window of FORCE_HISTORY_S seconds.
The grid stays visually still – curves scroll left as new data arrives.
"""

import collections
import time
import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QCheckBox, QLabel, QGroupBox,
    QSizePolicy,
)
from PySide6.QtCore import Qt

from ...config import FORCE_HISTORY_S, SENSOR_SNS


pg.setConfigOption("background", "#1a1a2e")
pg.setConfigOption("foreground", "w")

_MAX_PTS = int(FORCE_HISTORY_S * 200)   # 200 Hz headroom

# Per-component colours (consistent across both plots)
# index: 0=x, 1=y, 2=z
_COMP_COLORS = ["#ef5350", "#66bb6a", "#42a5f5"]  # red, green, blue
# Per-finger line styles: solid / dashed
_FINGER_STYLES = [Qt.SolidLine, Qt.DashLine]
# Finger labels
_FINGER_LABELS = ["Finger-1", "Finger-2"]


class _ForceViewBox(pg.ViewBox):
    """
    ViewBox for the force/moment plots.

    The time (X) axis is locked. The force (Y) axis auto-follows the data by
    default, but the user can scroll (or drag) to take manual control — the
    wheel pans Y up/down rather than zooming. Double-click resumes auto-follow.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setMouseEnabled(x=False, y=True)

    def wheelEvent(self, ev, axis=None):
        (y_min, y_max) = self.viewRange()[1]
        span = y_max - y_min
        if span <= 0:
            ev.accept()
            return
        # One wheel notch is 120 units; positive delta pans up, negative down.
        # translateBy() disables Y auto-range, so the manual view sticks.
        step = 0.1 * span * (ev.delta() / 120.0)
        self.translateBy(y=step)
        ev.accept()

    def mouseDoubleClickEvent(self, ev):
        # Resume auto-follow of the force axis.
        self.enableAutoRange(y=True)
        ev.accept()


class _RollingBuffer:
    def __init__(self, maxlen: int):
        self._buf = collections.deque(maxlen=maxlen)

    def push(self, val: float) -> None:
        self._buf.append(val)

    def to_array(self) -> np.ndarray:
        return np.array(self._buf, dtype=np.float32)

    def __len__(self) -> int:
        return len(self._buf)

    def clear(self) -> None:
        self._buf.clear()


class ForcePlotWidget(QWidget):
    """
    Two-panel rolling force/moment display with per-component/finger toggles.

    Top plot    : Resultant Force  (Fx, Fy, Fz) for each finger
    Bottom plot : Resultant Moment (Mx, My, Mz) for each finger

    Call ``push(tac_snaps)`` each frame and ``refresh()`` to redraw.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._t0 = time.monotonic()

        # Buffers: t + {fx,fy,fz,mx,my,mz}_{0,1}
        self._bufs: dict[str, _RollingBuffer] = {"t": _RollingBuffer(_MAX_PTS)}
        for name in ("fx", "fy", "fz", "mx", "my", "mz"):
            for i in range(2):
                self._bufs[f"{name}_{i}"] = _RollingBuffer(_MAX_PTS)

        self._build_ui()

    # ------------------------------------------------------------------
    # Build UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)

        # ── Force plot ────────────────────────────────────────────────
        f_box = QGroupBox("Resultant Force")
        f_box.setStyleSheet("QGroupBox { font-weight:bold; }")
        f_vbox = QVBoxLayout(f_box)

        self._force_pw = pg.PlotWidget(viewBox=_ForceViewBox())
        self._force_pw.setLabel("left", "Force (N)")
        self._force_pw.showGrid(x=True, y=True, alpha=0.25)
        self._force_pw.setXRange(0.0, FORCE_HISTORY_S, padding=0)
        # Time axis is fixed; force axis auto-follows the data by default and can
        # be scrolled/dragged for manual inspection (double-click resumes auto).
        self._force_pw.enableAutoRange(y=True)
        self._force_pw.getAxis("bottom").setLabel("s")
        self._force_pw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._force_pw.setMinimumHeight(140)
        f_vbox.addWidget(self._force_pw)

        # 6 curves: Fx/Fy/Fz × Finger-1/Finger-2
        # self._f_curves[comp][finger]
        self._f_curves = []
        comp_names_f = ("Fx", "Fy", "Fz")
        for ci, cname in enumerate(comp_names_f):
            row = []
            for fi in range(2):
                c = self._force_pw.plot(
                    pen=pg.mkPen(_COMP_COLORS[ci], width=2,
                                 style=_FINGER_STYLES[fi]),
                    name=f"{cname} {_FINGER_LABELS[fi]}",
                )
                row.append(c)
            self._f_curves.append(row)

        # Toggles for force plot
        f_toggle = QHBoxLayout()
        self._f_comp_chks = []
        for ci, cname in enumerate(comp_names_f):
            chk = QCheckBox(cname)
            chk.setChecked(True)
            chk.setStyleSheet(f"color:{_COMP_COLORS[ci]};")
            chk.stateChanged.connect(
                lambda s, c=ci: [self._f_curves[c][f].setVisible(bool(s) and self._f_finger_chks[f].isChecked())
                                 for f in range(2)]
            )
            self._f_comp_chks.append(chk)
            f_toggle.addWidget(chk)

        f_toggle.addWidget(QLabel("  |  "))
        self._f_finger_chks = []
        for fi, flbl in enumerate(_FINGER_LABELS):
            chk = QCheckBox(flbl)
            chk.setChecked(True)
            chk.stateChanged.connect(
                lambda s, f=fi: [self._f_curves[c][f].setVisible(bool(s) and self._f_comp_chks[c].isChecked())
                                 for c in range(3)]
            )
            self._f_finger_chks.append(chk)
            f_toggle.addWidget(chk)

        f_toggle.addStretch()
        f_vbox.addLayout(f_toggle)
        root.addWidget(f_box, stretch=1)

        # ── Moment plot ───────────────────────────────────────────────
        m_box = QGroupBox("Resultant Moment")
        m_box.setStyleSheet("QGroupBox { font-weight:bold; }")
        m_vbox = QVBoxLayout(m_box)

        self._moment_pw = pg.PlotWidget(viewBox=_ForceViewBox())
        self._moment_pw.setLabel("left", "Moment (N m)")
        self._moment_pw.showGrid(x=True, y=True, alpha=0.25)
        self._moment_pw.setXRange(0.0, FORCE_HISTORY_S, padding=0)
        self._moment_pw.enableAutoRange(y=True)
        self._moment_pw.getAxis("bottom").setLabel("s")
        self._moment_pw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._moment_pw.setMinimumHeight(140)
        m_vbox.addWidget(self._moment_pw)

        # 6 curves: Mx/My/Mz × Finger-1/Finger-2
        self._m_curves = []
        comp_names_m = ("Mx", "My", "Mz")
        for ci, cname in enumerate(comp_names_m):
            row = []
            for fi in range(2):
                c = self._moment_pw.plot(
                    pen=pg.mkPen(_COMP_COLORS[ci], width=2,
                                 style=_FINGER_STYLES[fi]),
                    name=f"{cname} {_FINGER_LABELS[fi]}",
                )
                row.append(c)
            self._m_curves.append(row)

        # Toggles for moment plot
        m_toggle = QHBoxLayout()
        self._m_comp_chks = []
        for ci, cname in enumerate(comp_names_m):
            chk = QCheckBox(cname)
            chk.setChecked(True)
            chk.setStyleSheet(f"color:{_COMP_COLORS[ci]};")
            chk.stateChanged.connect(
                lambda s, c=ci: [self._m_curves[c][f].setVisible(bool(s) and self._m_finger_chks[f].isChecked())
                                 for f in range(2)]
            )
            self._m_comp_chks.append(chk)
            m_toggle.addWidget(chk)

        m_toggle.addWidget(QLabel("  |  "))
        self._m_finger_chks = []
        for fi, flbl in enumerate(_FINGER_LABELS):
            chk = QCheckBox(flbl)
            chk.setChecked(True)
            chk.stateChanged.connect(
                lambda s, f=fi: [self._m_curves[c][f].setVisible(bool(s) and self._m_comp_chks[c].isChecked())
                                 for c in range(3)]
            )
            self._m_finger_chks.append(chk)
            m_toggle.addWidget(chk)

        m_toggle.addStretch()
        m_vbox.addLayout(m_toggle)
        root.addWidget(m_box, stretch=1)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def push(self, tac_snaps: dict) -> None:
        """
        Push a new data point from tactile snapshot dict.

        Parameters
        ----------
        tac_snaps : dict  sn -> TactileFrame
        """
        t_rel = time.monotonic() - self._t0
        self._bufs["t"].push(t_rel)

        items = list(tac_snaps.values())

        def _get_rf(idx, comp):
            if idx < len(items) and items[idx] is not None:
                try:
                    return float(items[idx].resultant_force[0, comp])
                except Exception:
                    return 0.0
            return 0.0

        def _get_rm(idx, comp):
            if idx < len(items) and items[idx] is not None:
                try:
                    return float(items[idx].resultant_moment[0, comp])
                except Exception:
                    return 0.0
            return 0.0

        for i, name in enumerate(("fx", "fy", "fz")):
            self._bufs[f"{name}_0"].push(_get_rf(0, i))
            self._bufs[f"{name}_1"].push(_get_rf(1, i))

        for i, name in enumerate(("mx", "my", "mz")):
            self._bufs[f"{name}_0"].push(_get_rm(0, i))
            self._bufs[f"{name}_1"].push(_get_rm(1, i))

    def refresh(self) -> None:
        """Redraw all curves."""
        ta = self._bufs["t"].to_array()
        if len(ta) < 2:
            return

        t_now = ta[-1]
        t_min = t_now - FORCE_HISTORY_S
        mask = ta >= t_min
        t_raw = ta[mask]
        t_plot = t_raw - t_min   # [0 .. FORCE_HISTORY_S] window (grid stays fixed)

        buf_names_f = ("fx", "fy", "fz")
        for ci, name in enumerate(buf_names_f):
            for fi in range(2):
                d = self._bufs[f"{name}_{fi}"].to_array()[mask]
                self._f_curves[ci][fi].setData(t_plot, d)

        buf_names_m = ("mx", "my", "mz")
        for ci, name in enumerate(buf_names_m):
            for fi in range(2):
                d = self._bufs[f"{name}_{fi}"].to_array()[mask]
                self._m_curves[ci][fi].setData(t_plot, d)

    def reset(self) -> None:
        """Clear all history buffers."""
        self._t0 = time.monotonic()
        for buf in self._bufs.values():
            buf.clear()
        for row in self._f_curves + self._m_curves:
            for c in row:
                c.setData([], [])
