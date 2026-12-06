"""
DexHand controller.

Wraps DexHandClient.  All blocking SDK calls (start_server, acquire_hand,
grasp, …) are dispatched to a background worker thread so the GUI never
blocks.  Results and errors are emitted through a Qt signal (passed in at
construction time) for thread-safe GUI updates.
"""

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional
try:
    from dexhand_client import DexHandClient, TASKRET
except ImportError:  # SDK not installed: tactile view still works, hand actions log an error
    DexHandClient = TASKRET = None
from .data_manager import SharedDataStore
from ..config import DEXHAND_IP, DEXHAND_PORT


@dataclass(frozen=True)
class HandActionResult:
    name: str
    succeeded: bool
    status: str
    error: str | None = None


class HandController:
    """
    Thin, thread-aware wrapper around DexHandClient.

    Parameters
    ----------
    store : SharedDataStore
        Shared data store; hand callbacks will write into it.
    log_callback : callable(str)  [optional]
        Called from any thread with a plain log message string.
    """

    def __init__(
        self,
        store: SharedDataStore,
        log_callback: Optional[Callable[[str], None]] = None,
    ):
        self._store = store
        self._log = log_callback or (lambda msg: None)
        self._client: Optional[DexHandClient] = None
        self._worker: Optional[threading.Thread] = None
        self._busy = threading.Event()
        self._action_done = threading.Event()
        self._result_lock = threading.Lock()
        self._dispatch_lock = threading.Lock()
        self._last_result: HandActionResult | None = None
        self._io_quarantined = threading.Event()
        self._stop_latched = threading.Event()
        self._stop_epoch = 0
        self._stops_in_progress = 0

    # ------------------------------------------------------------------
    # Public properties
    # ------------------------------------------------------------------

    @property
    def client(self) -> Optional[DexHandClient]:
        return self._client

    @property
    def is_busy(self) -> bool:
        return self._busy.is_set()

    @property
    def last_result(self) -> HandActionResult | None:
        with self._result_lock:
            return self._last_result

    @property
    def io_quarantined(self) -> bool:
        """True after an unconfirmed halt or a worker that failed to terminate."""

        return self._io_quarantined.is_set()

    def wait_for_action(
        self,
        timeout_s: float,
        *,
        abort_check: Optional[Callable[[], str | None]] = None,
        poll_s: float = 0.02,
    ) -> HandActionResult:
        """Wait while polling an optional experiment-level safety guard."""
        if (
            not math.isfinite(float(timeout_s))
            or timeout_s <= 0
            or not math.isfinite(float(poll_s))
            or poll_s <= 0
        ):
            raise ValueError("timeout_s and poll_s must be positive and finite")

        def halt_and_wait() -> tuple[bool, bool]:
            halt_confirmed = self.stop_motion()
            worker = self._worker
            if worker is not None:
                worker.join(timeout=2.0)
            worker_stuck = bool(worker is not None and worker.is_alive())
            if worker_stuck:
                self._io_quarantined.set()
            return worker_stuck, halt_confirmed

        deadline = time.monotonic() + timeout_s
        while not self._action_done.wait(
            min(poll_s, max(0.0, deadline - time.monotonic()))
        ):
            if abort_check is not None:
                try:
                    reason = abort_check()
                except Exception as exc:
                    reason = f"safety_guard_error:{type(exc).__name__}"
                if reason:
                    stuck, halt_confirmed = halt_and_wait()
                    suffix = "; worker did not terminate" if stuck else ""
                    if not halt_confirmed:
                        suffix += "; halt_unconfirmed"
                    raise RuntimeError(
                        f"DexHand action aborted by safety guard: {reason}{suffix}"
                    )
            if time.monotonic() >= deadline:
                stuck, halt_confirmed = halt_and_wait()
                suffix = "; worker did not terminate" if stuck else ""
                if not halt_confirmed:
                    suffix += "; halt_unconfirmed"
                raise TimeoutError(f"DexHand action timed out and was halted{suffix}")
        result = self.last_result
        if result is None:
            raise RuntimeError("DexHand action completed without a result")
        if not result.succeeded:
            detail = f": {result.error}" if result.error else ""
            raise RuntimeError(f"DexHand action '{result.name}' failed ({result.status}){detail}")
        return result

    # ------------------------------------------------------------------
    # Lifecycle helpers (all run on the GUI thread – they just dispatch)
    # ------------------------------------------------------------------

    def init_client(self) -> None:
        """Create the DexHandClient instance (non-blocking)."""
        if self._client is not None:
            return
        if DexHandClient is None:
            self._log("dexhand_client not installed: hand control disabled, tactile view only.")
            return
        self._client = DexHandClient(
            ip=DEXHAND_IP,
            port=DEXHAND_PORT,
            recvCallback_hand=self._hand_callback,
        )
        self._store.server_running = False

    def start_server(self, done_callback: Optional[Callable[[], None]] = None) -> None:
        self._dispatch(self._do_start_server, done_callback, action_name="start_server")

    def stop_server(self, done_callback: Optional[Callable[[], None]] = None) -> None:
        # force=True: stop server must always work even if a task is stuck
        self._dispatch(self._do_stop_server, done_callback, force=True, action_name="stop_server")

    def acquire_and_calibrate(
        self, done_callback: Optional[Callable[[], None]] = None
    ) -> None:
        """acquire_hand → set_home → calibrate_force_zero in one shot."""
        self._dispatch(self._do_acquire_calibrate, done_callback, action_name="acquire_and_calibrate")

    def acquire_hand_only(
        self, done_callback: Optional[Callable[[], None]] = None
    ) -> None:
        """Acquire hand control only, without calibration."""
        self._dispatch(self._do_acquire_only, done_callback, action_name="acquire_hand")

    def do_set_home(
        self, done_callback: Optional[Callable[[], None]] = None
    ) -> None:
        """Set gripper home position (zero point)."""
        self._dispatch(self._do_set_home, done_callback, action_name="set_home")

    def do_calibrate_force_zero(
        self, done_callback: Optional[Callable[[], None]] = None
    ) -> None:
        """Calibrate gripper force zero."""
        self._dispatch(self._do_calibrate_force_zero, done_callback, action_name="calibrate_force_zero")

    def release_hand(self, done_callback: Optional[Callable[[], None]] = None) -> None:
        # force=True: bypass busy check – release must always work even if a task hangs
        self._dispatch(self._do_release, done_callback, force=True, action_name="release_hand")

    def contact(
        self,
        speed: float = 8.0,
        preload: float = 2.0,
        done_callback: Optional[Callable[[], None]] = None,
    ) -> None:
        self._dispatch(lambda: self._do_contact(speed, preload), done_callback, action_name="contact")

    def grasp(
        self,
        force: float = 5.0,
        load_time: float = 2.0,
        done_callback: Optional[Callable[[], None]] = None,
    ) -> None:
        self._dispatch(lambda: self._do_grasp(force, load_time), done_callback, action_name="grasp")

    def open_hand(
        self,
        pos: float = 0.0,
        max_force_n: float = 10.0,
        max_speed_mm_s: float = 8.0,
        done_callback: Optional[Callable[[], None]] = None,
    ) -> None:
        """Move gripper to pos mm (0 = fully open, 50 = fully closed)."""
        self._dispatch(
            lambda: self._do_open(pos, max_force_n, max_speed_mm_s),
            done_callback,
            action_name="open_hand",
        )

    def stop_motion(self, halt_timeout_s: float = 0.25) -> bool:
        """
        Emergency stop: physically halt the gripper and unblock any stuck task.

        halt() sends a real "Halt" command to the firmware, which interrupts all
        hand movement (it is undecorated and "can be sent by ANY client", so it is
        never gated by the busy/error checks). cancel_all_tasks() then forces every
        pending listen_in_task() call in the background worker to return
        TASKRET.failed and unblocks the worker thread. The terminal stop latch
        rejects every later command on this controller instance; supervised
        recovery requires a new process and hardware preflight.
        """
        if not math.isfinite(float(halt_timeout_s)) or halt_timeout_s <= 0:
            raise ValueError("halt_timeout_s must be positive and finite")
        # A safety stop is terminal for this controller instance. Recovery
        # requires a fresh controller and the normal hardware preflight.
        self._stop_latched.set()
        # Invalidate an action admitted by _dispatch but whose worker has not
        # started yet. The worker checks this token before entering SDK code.
        with self._dispatch_lock:
            self._stop_epoch += 1
            self._stops_in_progress += 1
        try:
            if not self._client:
                return False
            if self.io_quarantined:
                return False
            acknowledged: list[bool] = []
            completed = threading.Event()

            def issue_halt() -> None:
                try:
                    acknowledged.append(self._client.halt() == TASKRET.succeeded)
                except Exception as exc:
                    self._log(f"[HandController] halt error: {exc}")
                    acknowledged.append(False)
                finally:
                    completed.set()

            halt_worker = threading.Thread(target=issue_halt, daemon=True)
            halt_worker.start()
            completed.wait(halt_timeout_s)
            # Local cancellation must run even if the SDK halt listener hangs.
            # It unblocks both the original action worker and, normally, halt().
            try:
                self._client.task_manager.cancel_all_tasks()
            except Exception as exc:
                self._log(f"[HandController] task cancellation error: {exc}")
            halt_worker.join(timeout=halt_timeout_s)
            confirmed = bool(
                acknowledged and acknowledged[-1] and not halt_worker.is_alive()
            )
            if not confirmed:
                self._io_quarantined.set()
                self._log(
                    "[HandController] halt was not acknowledged; use the verified operator stop"
                )
            return confirmed
        finally:
            with self._dispatch_lock:
                self._stops_in_progress -= 1

    def clear_hand_error(
        self, done_callback: Optional[Callable[[], None]] = None
    ) -> None:
        """Clear DexHand error state (SDK: clear_hand_error)."""
        self._dispatch(self._do_clear_hand_error, done_callback, action_name="clear_hand_error")

    def set_force(self, force: float) -> bool:
        """Issue a force-servo update and report whether the SDK accepted it."""
        if (
            not self._client
            or not self._store.hand_acquired
            or self.io_quarantined
            or self._stop_latched.is_set()
        ):
            return False
        try:
            ret = self._client.force_servo(force)
            return ret == TASKRET.succeeded
        except Exception as exc:
            self._log(f"[HandController] force_servo error: {exc}")
            return False

    # ------------------------------------------------------------------
    # Private worker implementations
    # ------------------------------------------------------------------

    @staticmethod
    def _require_success(ret, operation: str) -> None:
        if ret != TASKRET.succeeded:
            status = getattr(ret, "name", repr(ret))
            raise RuntimeError(f"{operation} returned {status}")

    def _do_start_server(self) -> None:
        self._log("Starting DexHand server…")
        self._require_success(
            self._client.start_server(server_process_tac3d=False), "start_server"
        )
        self._store.server_running = True
        self._log("Server started.")

    def _do_stop_server(self) -> None:
        self._log("Stopping DexHand server…")
        self._require_success(self._client.stop_server(), "stop_server")
        self._store.server_running = False
        self._store.hand_acquired = False
        self._log("Server stopped.")

    def _do_acquire_calibrate(self) -> None:
        self._log("Acquiring hand control…")
        self._require_success(self._client.acquire_hand(), "acquire_hand")
        acquired = True
        self._log("Setting home position…")
        try:
            self._require_success(self._client.set_home(), "set_home")
        except Exception:
            try:
                self._client.release_hand()
            finally:
                self._store.hand_acquired = False
            raise
        self._log("Calibrating force zero…")
        try:
            self._require_success(self._client.calibrate_force_zero(), "calibrate_force_zero")
        except Exception:
            if acquired:
                try:
                    self._client.release_hand()
                finally:
                    self._store.hand_acquired = False
            raise
        self._store.hand_acquired = True
        self._log("Hand ready.")

    def _do_acquire_only(self) -> None:
        self._log("Acquiring hand control…")
        self._require_success(self._client.acquire_hand(), "acquire_hand")
        self._store.hand_acquired = True
        self._log("Hand acquired.")

    def _do_set_home(self) -> None:
        self._log("Setting home position…")
        self._require_success(self._client.set_home(), "set_home")
        self._log("Home position set.")

    def _do_calibrate_force_zero(self) -> None:
        self._log("Calibrating force zero…")
        self._require_success(self._client.calibrate_force_zero(), "calibrate_force_zero")
        self._log("Force zero calibrated.")

    def _do_release(self) -> None:
        self._log("Releasing hand…")
        self._require_success(self._client.release_hand(), "release_hand")
        self._store.hand_acquired = False
        self._log("Hand released.")

    def _do_clear_hand_error(self) -> None:
        self._log("Clearing hand error…")
        self._require_success(self._client.clear_hand_error(), "clear_hand_error")
        self._log("Hand error cleared.")

    def _do_contact(self, speed: float, preload: float) -> None:
        try:
            self._log(f"Contacting object (speed={speed}, preload={preload}N)…")
            ret = self._client.contact(contact_speed=speed, preload_force=preload)
            self._require_success(ret, "contact")
            self._log("Contact established.")
        except Exception:
            self._log("Contact failed; retaining hardware fault state for diagnosis.")
            raise

    def _do_grasp(self, force: float, load_time: float) -> None:
        try:
            self._log(f"Grasping at {force}N over {load_time}s…")
            ret = self._client.grasp(goal_force=force, load_time=load_time)
            self._require_success(ret, "grasp")
            self._log("Grasp complete.")
        except Exception:
            self._log("Grasp failed; retaining hardware fault state for diagnosis.")
            raise

    def _do_open(
        self, pos: float, max_force_n: float, max_speed_mm_s: float
    ) -> None:
        if not all(
            math.isfinite(float(value)) and value > 0
            for value in (max_force_n, max_speed_mm_s)
        ):
            raise ValueError("open-hand force and speed limits must be positive and finite")
        self._log(f"Opening hand to {pos}mm…")
        self._require_success(
            self._client.pos_goto(
                pos,
                max_speed=float(max_speed_mm_s),
                max_f=float(max_force_n),
            ),
            "pos_goto",
        )
        self._log("Hand opened.")

    # ------------------------------------------------------------------
    # Dispatcher
    # ------------------------------------------------------------------

    def _dispatch(
        self,
        fn: Callable,
        done_cb: Optional[Callable[[], None]] = None,
        force: bool = False,
        action_name: str = "action",
    ) -> None:
        with self._dispatch_lock:
            if self._stops_in_progress:
                raise RuntimeError(
                    f"DexHand stop is in progress; refused action '{action_name}'"
                )
            if self.io_quarantined:
                raise RuntimeError(
                    f"DexHand I/O is quarantined; refused action '{action_name}'"
                )
            if self._stop_latched.is_set():
                raise RuntimeError(
                    f"DexHand stop is latched; refused action '{action_name}'"
                )
            if self._busy.is_set():
                # Concurrent SDK calls can corrupt task/result ownership. Even
                # lifecycle calls must wait until cancellation has completed.
                if force and self._client:
                    try:
                        self._client.task_manager.cancel_all_tasks()
                    except Exception:
                        pass
                raise RuntimeError(
                    f"DexHand is busy; refused concurrent action '{action_name}'"
                )
            self._action_done.clear()
            with self._result_lock:
                self._last_result = None
            self._busy.set()
            action_epoch = self._stop_epoch

        def _run():
            result = HandActionResult(
                action_name, False, "interrupted", "worker did not complete"
            )
            with self._dispatch_lock:
                stopped_before_start = (
                    action_epoch != self._stop_epoch or self._stop_latched.is_set()
                )
            if stopped_before_start:
                result = HandActionResult(
                    action_name,
                    False,
                    "stopped_before_start",
                    "stop requested before action worker started",
                )
            else:
                try:
                    if self._client is None:
                        raise RuntimeError("no DexHand client (dexhand_client missing or server not started)")
                    fn()
                except Exception as exc:
                    self._log(f"[ERROR] {action_name}: {exc}")
                    result = HandActionResult(
                        action_name, False, type(exc).__name__, str(exc)
                    )
                else:
                    with self._dispatch_lock:
                        stopped_during_action = (
                            action_epoch != self._stop_epoch
                            or self._stop_latched.is_set()
                        )
                    if stopped_during_action:
                        result = HandActionResult(
                            action_name,
                            False,
                            "stopped_during_action",
                            "stop requested while action was running",
                        )
                    else:
                        result = HandActionResult(action_name, True, "succeeded")
            with self._dispatch_lock:
                with self._result_lock:
                    self._last_result = result
                self._busy.clear()
                self._action_done.set()
            if done_cb and not result.status.startswith("stopped_"):
                done_cb()

        self._worker = threading.Thread(target=_run, daemon=True)
        self._worker.start()

    # ------------------------------------------------------------------
    # Hand data callback (runs on the DexHand UDP keep-alive thread)
    # ------------------------------------------------------------------

    def _hand_callback(self, client: DexHandClient) -> None:
        self._store.update_hand(client)
