"""
Tactile sensor receiver.

Wraps PyTac3D.Sensor and routes incoming frames into SharedDataStore.
"""

import PyTac3D
from .data_manager import SharedDataStore
from ..config import TAC3D_PORT, SENSOR_SNS


class Tac3DReceiver:
    """
    Owns the PyTac3D.Sensor instance.
    After start(), every incoming frame is written into *store*.
    """

    def __init__(self, store: SharedDataStore):
        self._store = store
        self._sensor: PyTac3D.Sensor | None = None

    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._sensor is not None:
            return
        self._sensor = PyTac3D.Sensor(
            recvCallback=self._on_frame,
            port=TAC3D_PORT,
            maxQSize=5,
            callbackParam=self._store,
        )

    def stop(self) -> None:
        # PyTac3D has no explicit stop; set sensor ref to None to drop
        self._sensor = None

    def calibrate(self, sn: str) -> None:
        if self._sensor is not None:
            self._sensor.calibrate(sn)

    def calibrate_all(self) -> None:
        if self._sensor is not None:
            for sn in SENSOR_SNS:
                self._sensor.calibrate(sn)

    def is_connected(self, sn: str) -> bool:
        return self._store.sensors_connected.get(sn, False)

    # ------------------------------------------------------------------
    # Internal callback (runs on the UDP receiver thread)
    # ------------------------------------------------------------------
    @staticmethod
    def _on_frame(frame: dict, store: SharedDataStore) -> None:
        store.update_tactile(frame)
