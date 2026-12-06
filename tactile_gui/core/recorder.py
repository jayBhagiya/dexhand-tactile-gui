"""
Data recorder and playback loader.

Recording:  buffers TactileFrame snapshots + HandState snapshots in memory
            while is_recording is True, then saves to .npy files on disk.

Playback:   loads a session folder and iterates frames for the GUI to replay.
"""

import os
import time
import datetime
import threading
import numpy as np
from typing import Dict, List, Optional, Tuple
from .data_manager import SharedDataStore, TactileFrame, HandState
from ..config import SENSOR_SNS, DEFAULT_RECORD_DIR


class SensorBuffer:
    """Accumulates tactile frames for one sensor during a recording session."""

    def __init__(self, sn: str):
        self.sn = sn
        self._index: List[int] = []
        self._send_ts: List[float] = []
        self._recv_ts: List[float] = []
        self._host_ts: List[float] = []
        self._positions: List[np.ndarray] = []
        self._displacements: List[np.ndarray] = []
        self._forces: List[np.ndarray] = []
        self._res_force: List[np.ndarray] = []
        self._res_moment: List[np.ndarray] = []

    def append(self, frame: TactileFrame) -> None:
        self._index.append(frame.index)
        self._send_ts.append(frame.send_timestamp)
        self._recv_ts.append(frame.recv_timestamp)
        self._host_ts.append(frame.received_at)
        self._positions.append(frame.positions.copy())
        self._displacements.append(frame.displacements.copy())
        self._forces.append(frame.forces.copy())
        self._res_force.append(frame.resultant_force.copy())
        self._res_moment.append(frame.resultant_moment.copy())

    def __len__(self) -> int:
        return len(self._index)

    def save(self, folder: str) -> None:
        """Save all buffered data to *folder* as .npy files."""
        if not self._index:
            print(f"[Recorder] No data for {self.sn}")
            return
        os.makedirs(folder, exist_ok=True)
        np.save(os.path.join(folder, "index.npy"), np.array(self._index))
        np.save(os.path.join(folder, "sendTimestamp.npy"), np.array(self._send_ts))
        np.save(os.path.join(folder, "recvTimestamp.npy"), np.array(self._recv_ts))
        # time.monotonic() on the recording PC. Camera timestamps use the same
        # clock, which permits direct cross-modal synchronization.
        np.save(os.path.join(folder, "hostTimestamp.npy"), np.array(self._host_ts))
        np.save(os.path.join(folder, "3D_Positions.npy"), np.stack(self._positions))
        np.save(os.path.join(folder, "3D_Displacements.npy"), np.stack(self._displacements))
        np.save(os.path.join(folder, "3D_Forces.npy"), np.stack(self._forces))
        np.save(os.path.join(folder, "3D_ResultantForce.npy"), np.stack(self._res_force))
        np.save(os.path.join(folder, "3D_ResultantMoment.npy"), np.stack(self._res_moment))
        print(f"[Recorder] Saved {len(self._index)} frames for {self.sn} -> {folder}")

    def clear(self) -> None:
        self.__init__(self.sn)


class HandBuffer:
    """Accumulates hand state samples during recording."""

    def __init__(self):
        self._time: List[float] = []
        self._pos: List[float] = []
        self._force: List[List[float]] = []
        self._avg_force: List[float] = []
        self._task: List[str] = []

    def append(self, state: HandState) -> None:
        self._time.append(state.received_at)
        self._pos.append(state.now_pos)
        self._force.append(list(state.now_force))
        self._avg_force.append(state.avg_force)
        self._task.append(state.now_task)

    def __len__(self) -> int:
        return len(self._time)

    def save(self, folder: str) -> None:
        if not self._time:
            return
        os.makedirs(folder, exist_ok=True)
        np.save(os.path.join(folder, "time.npy"), np.array(self._time))
        np.save(os.path.join(folder, "position.npy"), np.array(self._pos))
        np.save(os.path.join(folder, "force.npy"), np.array(self._force))
        np.save(os.path.join(folder, "avg_force.npy"), np.array(self._avg_force))

    def clear(self) -> None:
        self.__init__()


# ---------------------------------------------------------------------------


class DataRecorder:
    """
    Records live sensor and hand data to disk.

    Usage
    -----
    recorder = DataRecorder(store)
    recorder.start()
    ... wait ...
    folder = recorder.stop()   # returns the folder where data was saved
    """

    def __init__(self, store: SharedDataStore, base_dir: str = DEFAULT_RECORD_DIR):
        self._store = store
        self._base_dir = base_dir
        self._sensor_bufs: Dict[str, SensorBuffer] = {
            sn: SensorBuffer(sn) for sn in SENSOR_SNS
        }
        self._hand_buf = HandBuffer()
        self._is_recording = False
        self._timer_thread: Optional[threading.Thread] = None
        self._start_time: float = 0.0
        self._session_folder: str = ""

    # ------------------------------------------------------------------

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._start_time if self._is_recording else 0.0

    @property
    def frame_counts(self) -> Dict[str, int]:
        return {sn: len(buf) for sn, buf in self._sensor_bufs.items()}

    # ------------------------------------------------------------------

    def start(self, session_folder: str | None = None) -> str:
        """Begin recording.  Returns the session folder path."""
        if self._is_recording:
            return self._session_folder

        # clear old buffers
        for buf in self._sensor_bufs.values():
            buf.clear()
        self._hand_buf.clear()

        if session_folder is None:
            ts = datetime.datetime.now().strftime("%m%d-%H%M%S")
            self._session_folder = os.path.join(self._base_dir, ts)
        else:
            self._session_folder = os.fspath(session_folder)
        self._start_time = time.monotonic()
        self._is_recording = True

        self._timer_thread = threading.Thread(
            target=self._sample_loop, daemon=True
        )
        self._timer_thread.start()
        print(f"[Recorder] Recording started -> {self._session_folder}")
        return self._session_folder

    def stop(self) -> str:
        """Stop recording and save all data to disk."""
        if not self._is_recording:
            return self._session_folder
        self._is_recording = False
        if self._timer_thread:
            self._timer_thread.join(timeout=2.0)
        self._save()
        return self._session_folder

    # ------------------------------------------------------------------

    def _sample_loop(self) -> None:
        """Runs in a background thread, sampling at ~30 Hz."""
        interval = 0.033
        last_indices: Dict[str, int] = {sn: -1 for sn in SENSOR_SNS}
        last_hand_time: float = 0.0

        while self._is_recording:
            t0 = time.monotonic()

            for sn, buf in self._sensor_bufs.items():
                snap = self._store.get_tactile_snapshot(sn)
                if (
                    snap
                    and snap.received_at >= self._start_time
                    and snap.index != last_indices[sn]
                ):
                    buf.append(snap)
                    last_indices[sn] = snap.index

            hand = self._store.get_hand_snapshot()
            if hand.received_at >= self._start_time and hand.received_at != last_hand_time:
                self._hand_buf.append(hand)
                last_hand_time = hand.received_at

            elapsed = time.monotonic() - t0
            sleep_time = interval - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    def _save(self) -> None:
        os.makedirs(self._session_folder, exist_ok=True)

        # Preserve the established layout: configured finger 1 goes to the
        # -1 sibling and configured finger 2 goes to the -2 sibling. Do not
        # derive folder names from the hardware serial suffix (e.g. 0057/0058).
        for finger_number, sn in enumerate(SENSOR_SNS, start=1):
            buf = self._sensor_bufs[sn]
            sensor_folder = f"{self._session_folder}-{finger_number}"
            buf.save(sensor_folder)

        # Save hand data in the root session folder
        self._hand_buf.save(self._session_folder)
        print(f"[Recorder] All data saved to {self._session_folder}")


# ---------------------------------------------------------------------------


class PlaybackSession:
    """
    Loads a previously recorded session for replay in the GUI.

    A session folder contains sub-folders with sensor data (named with the
    sensor-suffix convention used by DataRecorder) plus hand data files.
    """

    def __init__(self, session_folder: str):
        """
        Parameters
        ----------
        session_folder : str
            Root folder returned by DataRecorder.stop().  Index is found
            by searching for the sensor suffix sub-folders adjacent to it.
        """
        self._folder = session_folder
        self._sensor_data: Dict[str, dict] = {}
        self._hand_data: dict = {}
        self._n_frames: int = 0
        self._loaded = False

    def load(self) -> bool:
        """Load all .npy files.  Returns True on success."""
        try:
            self._sensor_data = {}
            base = self._folder.rstrip("-0123456789")
            # Look for sensor-suffix sub-folders adjacent to base folder
            parent = os.path.dirname(self._folder)
            base_name = os.path.basename(self._folder)
            suffixes = ["1", "2"]
            loaded_any = False
            for suffix in suffixes:
                candidate = os.path.join(
                    parent, base_name + f"-{suffix}"
                )
                # Also try the folder itself for backward compat
                if not os.path.isdir(candidate):
                    candidate = os.path.join(self._folder, f"sensor_{suffix}")
                if os.path.isdir(candidate):
                    data = self._load_sensor_folder(candidate)
                    if data:
                        self._sensor_data[suffix] = data
                        loaded_any = True

            if not loaded_any:
                # Try loading directly from the session folder (single sensor)
                data = self._load_sensor_folder(self._folder)
                if data:
                    self._sensor_data["0"] = data
                    loaded_any = True

            if not loaded_any:
                return False

            # Hand data
            hand_time_path = os.path.join(self._folder, "time.npy")
            if os.path.exists(hand_time_path):
                self._hand_data = {
                    "time": np.load(hand_time_path),
                    "position": np.load(os.path.join(self._folder, "position.npy")),
                    "force": np.load(os.path.join(self._folder, "force.npy")),
                    "avg_force": np.load(os.path.join(self._folder, "avg_force.npy")),
                }

            # Frame count = smallest across loaded sensors
            counts = [
                len(d["index"]) for d in self._sensor_data.values()
            ]
            self._n_frames = min(counts) if counts else 0
            self._loaded = True
            return True
        except Exception as exc:
            print(f"[Playback] Load error: {exc}")
            return False

    @staticmethod
    def _load_sensor_folder(folder: str) -> Optional[dict]:
        required = ["index.npy", "3D_Positions.npy", "3D_Displacements.npy",
                    "3D_Forces.npy", "3D_ResultantForce.npy"]
        for fname in required:
            if not os.path.exists(os.path.join(folder, fname)):
                return None
        data = {
            "index": np.load(os.path.join(folder, "index.npy")),
            "sendTimestamp": np.load(os.path.join(folder, "sendTimestamp.npy")),
            "3D_Positions": np.load(os.path.join(folder, "3D_Positions.npy")),
            "3D_Displacements": np.load(os.path.join(folder, "3D_Displacements.npy")),
            "3D_Forces": np.load(os.path.join(folder, "3D_Forces.npy")),
            "3D_ResultantForce": np.load(os.path.join(folder, "3D_ResultantForce.npy")),
            "3D_ResultantMoment": np.load(os.path.join(folder, "3D_ResultantMoment.npy")),
        }
        for key, filename in (
            ("recvTimestamp", "recvTimestamp.npy"),
            ("hostTimestamp", "hostTimestamp.npy"),
        ):
            path = os.path.join(folder, filename)
            if os.path.exists(path):
                data[key] = np.load(path)
        return data

    # ------------------------------------------------------------------

    @property
    def n_frames(self) -> int:
        return self._n_frames

    @property
    def sensor_keys(self) -> List[str]:
        return list(self._sensor_data.keys())

    def get_frame(
        self, frame_idx: int
    ) -> Tuple[Dict[str, TactileFrame], Optional[dict]]:
        """
        Returns (sensor_frames_dict, hand_info_dict) for frame *frame_idx*.

        sensor_frames_dict maps suffix → TactileFrame.
        hand_info_dict contains position, force arrays indexed at the nearest
        hand sample.
        """
        if not self._loaded or frame_idx >= self._n_frames:
            return {}, None

        sensor_frames = {}
        for suffix, data in self._sensor_data.items():
            frame = TactileFrame(f"playback-{suffix}")
            frame.index = int(data["index"][frame_idx])
            frame.send_timestamp = float(data["sendTimestamp"][frame_idx])
            frame.positions = data["3D_Positions"][frame_idx]
            frame.displacements = data["3D_Displacements"][frame_idx]
            frame.forces = data["3D_Forces"][frame_idx]
            frame.resultant_force = data["3D_ResultantForce"][frame_idx]
            frame.resultant_moment = data["3D_ResultantMoment"][frame_idx]
            sensor_frames[suffix] = frame

        hand_info = None
        if self._hand_data:
            hand_info = {k: v[frame_idx] if frame_idx < len(v) else v[-1]
                         for k, v in self._hand_data.items()}

        return sensor_frames, hand_info

    @classmethod
    def list_sessions(cls, base_dir: str) -> List[str]:
        """Return a sorted list of session folders under *base_dir*."""
        if not os.path.isdir(base_dir):
            return []
        entries = []
        for name in sorted(os.listdir(base_dir)):
            full = os.path.join(base_dir, name)
            if os.path.isdir(full):
                entries.append(full)
        return entries
