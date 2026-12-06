"""
Thread-safe shared data store.

All hardware callbacks write here; the GUI reads here via QTimer.
A single RLock protects every field so partial-frame reads are avoided.
"""

import threading
import time
import numpy as np
from typing import Optional, Dict
from ..config import SENSOR_SNS, N_MARKERS


class TactileFrame:
    """One complete tactile data frame for a single sensor."""

    __slots__ = (
        "sn", "index", "send_timestamp", "recv_timestamp",
        "positions",        # (400, 3) float64
        "displacements",    # (400, 3) float64
        "forces",           # (400, 3) float64
        "resultant_force",  # (1, 3)  float64
        "resultant_moment", # (1, 3)  float64
        "received_at",      # wall-clock float
    )

    def __init__(self, sn: str):
        self.sn = sn
        self.index = -1
        self.send_timestamp = 0.0
        self.recv_timestamp = 0.0
        self.positions = np.zeros((N_MARKERS, 3), dtype=np.float64)
        self.displacements = np.zeros((N_MARKERS, 3), dtype=np.float64)
        self.forces = np.zeros((N_MARKERS, 3), dtype=np.float64)
        self.resultant_force = np.zeros((1, 3), dtype=np.float64)
        self.resultant_moment = np.zeros((1, 3), dtype=np.float64)
        self.received_at = 0.0

    def copy_from_sdk_frame(self, frame: dict) -> None:
        """Validate a complete SDK frame, then commit it atomically."""

        index = int(frame["index"])
        send_timestamp = float(frame["sendTimestamp"])
        recv_timestamp = float(frame.get("recvTimestamp", 0.0))
        positions = np.asarray(frame["3D_Positions"], dtype=np.float64)
        displacements = np.asarray(frame["3D_Displacements"], dtype=np.float64)
        forces = np.asarray(frame["3D_Forces"], dtype=np.float64)
        resultant_force = np.asarray(frame["3D_ResultantForce"], dtype=np.float64).reshape(-1)
        resultant_moment = np.asarray(
            frame.get("3D_ResultantMoment", np.zeros(3)), dtype=np.float64
        ).reshape(-1)
        arrays = (positions, displacements, forces)
        if any(array.shape != (N_MARKERS, 3) for array in arrays):
            raise ValueError("Tac3D marker arrays have an unexpected shape")
        if resultant_force.shape != (3,) or resultant_moment.shape != (3,):
            raise ValueError("Tac3D resultant arrays must contain three values")
        if not all(
            np.all(np.isfinite(array))
            for array in (*arrays, resultant_force, resultant_moment)
        ) or not np.isfinite([send_timestamp, recv_timestamp]).all():
            raise ValueError("Tac3D frame contains non-finite values")

        self.index = index
        self.send_timestamp = send_timestamp
        self.recv_timestamp = recv_timestamp
        self.positions[:] = positions
        self.displacements[:] = displacements
        self.forces[:] = forces
        self.resultant_force[:] = resultant_force
        self.resultant_moment[:] = resultant_moment
        self.received_at = time.monotonic()


class HandState:
    """Latest decoded hand state from the DexHand SDK."""

    __slots__ = (
        "now_pos", "goal_pos", "now_speed", "now_current",
        "now_force", "avg_force", "goal_force",
        "now_task", "recent_task", "recent_task_status",
        "error_flag", "is_contact", "received_at",
    )

    def __init__(self):
        self.now_pos = 0.0
        self.goal_pos = 0.0
        self.now_speed = 0.0
        self.now_current = 0.0
        self.now_force = [0.0, 0.0]
        self.avg_force = 0.0
        self.goal_force = 0.0
        self.now_task = "IDLE"
        self.recent_task = ""
        self.recent_task_status = ""
        self.error_flag = False
        self.is_contact = []
        self.received_at = 0.0


class SharedDataStore:
    """
    Single global data store shared between hardware callbacks and the GUI.

    Usage
    -----
    With the lock held for the minimum time:
        with store.lock:
            frame = store.get_tactile_snapshot(sn)

    Alternatively use the convenience snapshot methods that acquire/release
    the lock internally and return copies.
    """

    def __init__(self):
        self.lock = threading.RLock()

        # Live tactile frames, one per sensor
        self._tactile: Dict[str, TactileFrame] = {
            sn: TactileFrame(sn) for sn in SENSOR_SNS
        }

        # Live hand state
        self._hand = HandState()

        # Connectivity flags (written by hardware threads)
        self.server_running: bool = False
        self.hand_acquired: bool = False
        self.sensors_connected: Dict[str, bool] = {sn: False for sn in SENSOR_SNS}

    # ------------------------------------------------------------------
    # Write helpers (called from background threads)
    # ------------------------------------------------------------------

    def update_tactile(self, frame: dict) -> bool:
        sn = frame.get("SN", "")
        with self.lock:
            if sn not in self._tactile:
                return False
            try:
                incoming_index = int(frame["index"])
                if incoming_index <= self._tactile[sn].index:
                    return False
                self._tactile[sn].copy_from_sdk_frame(frame)
            except (KeyError, TypeError, ValueError, OverflowError):
                return False
            self.sensors_connected[sn] = True
            return True

    def update_hand(self, client) -> None:
        info = client.hand_info
        try:
            now_pos = float(info.now_pos)
            goal_pos = float(info.goal_pos)
            now_speed = float(info.now_speed)
            now_current = float(info.now_current)
            now_force = [float(value) for value in info.now_force]
            avg_force = float(info.avg_force)
            goal_force = float(info.goal_force)
        except (TypeError, ValueError, AttributeError):
            return
        numeric = [
            now_pos,
            goal_pos,
            now_speed,
            now_current,
            *now_force,
            avg_force,
            goal_force,
        ]
        if len(now_force) != 2 or not np.isfinite(numeric).all():
            return
        with self.lock:
            h = self._hand
            h.now_pos = now_pos
            h.goal_pos = goal_pos
            h.now_speed = now_speed
            h.now_current = now_current
            h.now_force = now_force
            h.avg_force = avg_force
            h.goal_force = goal_force
            h.now_task = info.now_task or "IDLE"
            h.recent_task = info.recent_task or ""
            h.recent_task_status = info.recent_task_status or ""
            h.error_flag = bool(info.error_flag)
            h.is_contact = list(info.is_contact) if info.is_contact else []
            h.received_at = time.monotonic()

    # ------------------------------------------------------------------
    # Read helpers (return copies; safe to call without holding the lock)
    # ------------------------------------------------------------------

    def get_tactile_snapshot(self, sn: str) -> Optional[TactileFrame]:
        """Return a shallow-copied snapshot of the latest frame for *sn*."""
        with self.lock:
            src = self._tactile.get(sn)
            if src is None:
                return None
            snap = TactileFrame(sn)
            snap.index = src.index
            snap.send_timestamp = src.send_timestamp
            snap.recv_timestamp = src.recv_timestamp
            snap.received_at = src.received_at
            snap.positions = src.positions.copy()
            snap.displacements = src.displacements.copy()
            snap.forces = src.forces.copy()
            snap.resultant_force = src.resultant_force.copy()
            snap.resultant_moment = src.resultant_moment.copy()
            return snap

    def get_hand_snapshot(self) -> HandState:
        """Return a copy of the current HandState."""
        with self.lock:
            h = self._hand
            snap = HandState()
            snap.now_pos = h.now_pos
            snap.goal_pos = h.goal_pos
            snap.now_speed = h.now_speed
            snap.now_current = h.now_current
            snap.now_force = list(h.now_force)
            snap.avg_force = h.avg_force
            snap.goal_force = h.goal_force
            snap.now_task = h.now_task
            snap.recent_task = h.recent_task
            snap.recent_task_status = h.recent_task_status
            snap.error_flag = h.error_flag
            snap.is_contact = list(h.is_contact)
            snap.received_at = h.received_at
            return snap

    def tactile_status(self, max_age_s: float = 0.25) -> Dict[str, dict]:
        """Return freshness and frame indices for every configured sensor.

        ``sensors_connected`` means a frame arrived at least once. Motion code
        must use this age-based status because a disconnected sensor otherwise
        remains marked connected forever.
        """
        if max_age_s <= 0:
            raise ValueError("max_age_s must be positive")
        now = time.monotonic()
        with self.lock:
            return {
                sn: {
                    "fresh": frame.index >= 0 and now - frame.received_at <= max_age_s,
                    "index": frame.index,
                    "age_s": (now - frame.received_at) if frame.received_at else float("inf"),
                }
                for sn, frame in self._tactile.items()
            }

    def all_tactile_fresh(self, max_age_s: float = 0.25) -> bool:
        return all(item["fresh"] for item in self.tactile_status(max_age_s).values())

    def hand_is_fresh(self, max_age_s: float = 0.25) -> bool:
        if max_age_s <= 0:
            raise ValueError("max_age_s must be positive")
        with self.lock:
            received_at = self._hand.received_at
        return bool(received_at and time.monotonic() - received_at <= max_age_s)
