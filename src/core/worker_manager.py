# worker_manager.py - Runs background tasks on a QThreadPool.
# Tasks run asynchronously on pooled worker threads so the UI never stalls behind
# slow I/O or process scans. Tasks with identical keys are deduplicated via run_exclusive().
import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot

from core.models import ContextualError

if TYPE_CHECKING:
    from core.models import TaskContext

logger = logging.getLogger(__name__)


class WorkerSignals(QObject):
    """Signals for a Worker. QRunnable cannot own signals itself, so they live
    on a separate QObject that the manager keeps alive until completion."""

    finished = Signal(object)
    error = Signal(Exception)
    progress = Signal(int)

    def __init__(self, exclusive_key: str | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.exclusive_key = exclusive_key


class Worker(QRunnable):
    """A generic runnable that runs a target function in the thread pool."""

    def __init__(
        self,
        target: Callable,
        *args,
        context: "TaskContext | None" = None,
        pass_progress: bool = False,
        pass_cancel_event: bool = False,
        cancel_event: threading.Event | None = None,
        cleanup_callback: Callable[[], None] | None = None,
        exclusive_key: str | None = None,
        owner_token: int | None = None,
        manager: "WorkerManager | None" = None,
        **kwargs,
    ):
        super().__init__()
        self.target = target
        self.args = args
        self.kwargs = kwargs
        self.context = context
        self.pass_progress = pass_progress
        self.pass_cancel_event = pass_cancel_event
        self.cancel_event = cancel_event or (context.cancel_event if context else None)
        self.cleanup_callback = cleanup_callback
        self.exclusive_key = exclusive_key
        self.owner_token = owner_token
        self.manager = manager
        self.signals = WorkerSignals(exclusive_key=exclusive_key)
        self.setAutoDelete(True)

    @Slot()
    def run(self):
        """Executes the target function and emits signals on completion/error."""
        try:
            call_kwargs = dict(self.kwargs)
            if self.pass_progress:
                call_kwargs["progress_signal"] = self.signals.progress
            if self.pass_cancel_event:
                call_kwargs["cancel_event"] = self.cancel_event or (
                    self.manager.shutdown_event if self.manager else None
                )
            result = self.target(*self.args, **call_kwargs)
            try:
                self.signals.finished.emit(result)
            except RuntimeError:
                pass
        except Exception as e:
            target_name = getattr(self.target, "__name__", repr(self.target))
            logger.exception(f"Exception in worker thread for target {target_name}")
            err_to_emit: Exception = e
            if (
                self.context is not None
                and not isinstance(e, ContextualError)
                and getattr(e, "mode_key", None) is None
            ):
                err_to_emit = ContextualError(
                    e, mode_key=self.context.mode_key, seq=self.context.seq
                )
            try:
                self.signals.error.emit(err_to_emit)
            except RuntimeError:
                pass
        except BaseException as e:
            target_name = getattr(self.target, "__name__", repr(self.target))
            logger.critical(
                f"BaseException in worker thread for target {target_name}: {e}"
            )
            try:
                self.signals.error.emit(
                    RuntimeError(f"Worker critical error: {type(e).__name__}: {e}")
                )
            except RuntimeError:
                pass
            raise
        finally:
            if self.manager is not None and self.exclusive_key is not None:
                self.manager._release_exclusive_key(
                    self.exclusive_key, owner_token=self.owner_token
                )
            if self.cleanup_callback:
                try:
                    self.cleanup_callback()
                except Exception as e:
                    logger.error(f"Exception in worker cleanup callback: {e}")


class WorkerManager(QObject):
    """Manages a thread pool for all background tasks."""

    def __init__(self, parent: QObject | None = None, max_threads: int = 4):
        super().__init__(parent)
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(max_threads)
        self._shutdown_event = threading.Event()
        # Keep a strong reference to each WorkerSignals until its task ends,
        # otherwise autoDelete could collect it while a queued signal is in
        # flight.
        self._active_signals: set[WorkerSignals] = set()
        self._retired_signals: list[WorkerSignals] = []
        self._signals_lock = threading.Lock()
        # Guards run_exclusive keys so a duplicate task (e.g. a timer-driven
        # process scan) is skipped while one is already running.
        self._active_keys: set[str] = set()
        self._key_owners: dict[str, int] = {}
        self._next_key_token: int = 0
        self._keys_lock = threading.Lock()
        self._is_shutting_down = False
        self._shutdown_budget_ms = 5000
        logger.info(f"WorkerManager initialized with a pool of {max_threads} threads.")

    @property
    def shutdown_event(self) -> threading.Event:
        """Cooperative cancellation event set when cleanup/shutdown begins."""
        return self._shutdown_event

    def _release_exclusive_key(self, key: str, owner_token: int | None = None) -> None:
        with self._keys_lock:
            if owner_token is not None and self._key_owners.get(key) != owner_token:
                return
            self._active_keys.discard(key)
            self._key_owners.pop(key, None)

    def run_task(
        self,
        target: Callable,
        *args,
        context: "TaskContext | None" = None,
        pass_progress: bool = False,
        pass_cancel_event: bool = False,
        cancel_event: threading.Event | None = None,
        cleanup_callback: Callable[[], None] | None = None,
        exclusive_key: str | None = None,
        owner_token: int | None = None,
        on_finished: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_progress: Callable[[int], None] | None = None,
        **kwargs,
    ) -> bool:
        """Queues a task on the pool. Callbacks fire on the GUI thread.
        Returns True if started, False if refused."""
        if self._is_shutting_down:
            logger.warning("WorkerManager is shutting down; refusing new task.")
            if exclusive_key is not None:
                self._release_exclusive_key(exclusive_key, owner_token=owner_token)
            if cleanup_callback:
                try:
                    cleanup_callback()
                except Exception as e:
                    logger.debug(f"Error in refused task cleanup_callback: {e}")
            return False

        pass_prog = pass_progress or (on_progress is not None)
        worker = Worker(
            target,
            *args,
            context=context,
            pass_progress=pass_prog,
            pass_cancel_event=pass_cancel_event,
            cancel_event=cancel_event,
            cleanup_callback=cleanup_callback,
            exclusive_key=exclusive_key,
            owner_token=owner_token,
            manager=self,
            **kwargs,
        )
        signals = worker.signals

        with self._signals_lock:
            self._active_signals.add(signals)

        conn = Qt.ConnectionType.QueuedConnection
        if on_finished:
            signals.finished.connect(on_finished, conn)
        if on_error:
            signals.error.connect(on_error, conn)
        if on_progress:
            signals.progress.connect(on_progress, conn)

        signals.finished.connect(self._on_worker_finished, conn)
        signals.error.connect(self._on_worker_error, conn)

        try:
            self._pool.start(worker)
        except Exception:
            with self._signals_lock:
                self._active_signals.discard(signals)
            if exclusive_key is not None:
                self._release_exclusive_key(exclusive_key, owner_token=owner_token)
            raise
        return True

    def run_exclusive(
        self,
        key: str,
        target: Callable,
        *args,
        context: "TaskContext | None" = None,
        pass_progress: bool = False,
        pass_cancel_event: bool = False,
        cancel_event: threading.Event | None = None,
        on_finished: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_progress: Callable[[int], None] | None = None,
        **kwargs,
    ) -> bool:
        """Like run_task, but refuses to start if a task with the same key is
        still running. Returns True if started, False if skipped."""
        if self._is_shutting_down:
            logger.warning(
                f"WorkerManager is shutting down; refusing exclusive task '{key}'."
            )
            return False

        with self._keys_lock:
            if key in self._active_keys:
                logger.debug(f"Skipping exclusive task '{key}' — already running.")
                return False
            self._next_key_token += 1
            owner_token = self._next_key_token
            self._active_keys.add(key)
            self._key_owners[key] = owner_token

        return self.run_task(
            target,
            *args,
            context=context,
            pass_progress=pass_progress,
            pass_cancel_event=pass_cancel_event,
            cancel_event=cancel_event,
            exclusive_key=key,
            owner_token=owner_token,
            on_finished=on_finished,
            on_error=on_error,
            on_progress=on_progress,
            **kwargs,
        )

    @Slot(object)
    def _on_worker_finished(self, result: object) -> None:
        sender = self.sender()
        if isinstance(sender, WorkerSignals):
            self._release_signals(sender)

    @Slot(Exception)
    def _on_worker_error(self, error: Exception) -> None:
        sender = self.sender()
        if isinstance(sender, WorkerSignals):
            self._release_signals(sender)

    def _release_signals(self, signals: WorkerSignals):
        # Defer Python deallocation to the next event-loop tick so the C++
        # WorkerSignals QObject is never deleted while QMetaCallEvent::placeMetaCall
        # and QMetaSenderSwitcher are still on its C++ call stack.
        with self._signals_lock:
            self._active_signals.discard(signals)
            self._retired_signals.append(signals)
        signals.deleteLater()
        QTimer.singleShot(0, self._flush_retired_signals)

    @Slot()
    def _flush_retired_signals(self) -> None:
        with self._signals_lock:
            self._retired_signals.clear()

    def _clear_tracking_state(self) -> None:
        with self._keys_lock:
            self._active_keys.clear()
            self._key_owners.clear()
        with self._signals_lock:
            self._active_signals.clear()
            self._retired_signals.clear()

    def cleanup(self, timeout_ms: int = 5000) -> bool:
        """Waits for running tasks to finish when the application exits."""
        self._shutdown_event.set()
        if self._is_shutting_down:
            if self._pool.activeThreadCount() == 0:
                self._clear_tracking_state()
                return True
            wait_time = max(timeout_ms, self._shutdown_budget_ms)
            done = self._pool.waitForDone(wait_time)
            if done:
                self._clear_tracking_state()
            else:
                logger.warning(
                    f"Background tasks did not finish within {wait_time}ms during final shutdown. "
                    f"Abandoned {self._pool.activeThreadCount()} task(s)."
                )
            return done

        self._is_shutting_down = True
        self._shutdown_budget_ms = timeout_ms
        logger.info("--- YMU shutting down, waiting for background tasks... ---")
        self._pool.clear()
        done = self._pool.waitForDone(timeout_ms)
        if done:
            self._clear_tracking_state()
            logger.info("--- YMU shut down successfully---")
        else:
            remaining = self._pool.activeThreadCount()
            logger.warning(
                f"Background tasks did not finish within {timeout_ms}ms during shutdown. Abandoned {remaining} task(s)."
            )
        return done
