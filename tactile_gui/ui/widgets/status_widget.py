"""
Status bar widget: connection indicators for server, hand, and each sensor.
"""

from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel
from PySide6.QtCore import Qt

from ...config import SENSOR_SNS, SENSOR_LABELS


class _Indicator(QLabel):
    """A small LED-style coloured dot with a text label."""

    _ON_STYLE  = "background:#00e676; border-radius:7px; min-width:14px; min-height:14px;"
    _OFF_STYLE = "background:#424242; border-radius:7px; min-width:14px; min-height:14px;"
    _ERR_STYLE = "background:#ff5252; border-radius:7px; min-width:14px; min-height:14px;"

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self._label = label
        self.setFixedSize(14, 14)
        self.setToolTip(label)
        self.set_off()

    def set_on(self):   self.setStyleSheet(self._ON_STYLE)
    def set_off(self):  self.setStyleSheet(self._OFF_STYLE)
    def set_err(self):  self.setStyleSheet(self._ERR_STYLE)


class StatusWidget(QWidget):
    """
    Row of LED indicators + text labels for:
      Server | Hand | Sensor-1 | Sensor-2
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._build_ui()

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.setSpacing(8)

        self._ind_server = self._add_indicator("Server", layout)
        self._ind_hand   = self._add_indicator("Hand",   layout)
        self._ind_sensor = {}
        for sn in SENSOR_SNS:
            self._ind_sensor[sn] = self._add_indicator(
                SENSOR_LABELS.get(sn, sn), layout
            )

        self._task_label = QLabel("Task: —")
        self._task_label.setStyleSheet("color: #ccc; font-size: 9pt;")
        layout.addStretch()
        layout.addWidget(self._task_label)

    def _add_indicator(self, text: str, layout: QHBoxLayout) -> _Indicator:
        ind = _Indicator(text)
        lbl = QLabel(text)
        lbl.setStyleSheet("color: #ccc; font-size: 9pt;")
        layout.addWidget(ind)
        layout.addWidget(lbl)
        return ind

    # ------------------------------------------------------------------
    # Update helpers (call from GUI timer)
    # ------------------------------------------------------------------

    def set_server(self, running: bool):
        if running:
            self._ind_server.set_on()
        else:
            self._ind_server.set_off()

    def set_hand(self, acquired: bool, error: bool = False):
        if error:
            self._ind_hand.set_err()
        elif acquired:
            self._ind_hand.set_on()
        else:
            self._ind_hand.set_off()

    def set_sensor(self, sn: str, connected: bool):
        ind = self._ind_sensor.get(sn)
        if ind is None:
            return
        if connected:
            ind.set_on()
        else:
            ind.set_off()

    def set_task(self, task: str):
        self._task_label.setText(f"Task: {task}")
