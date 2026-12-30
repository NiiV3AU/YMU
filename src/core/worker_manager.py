# worker_manager.py - Runs background tasks on a QThreadPool.
# Tasks run asynchronously on pooled worker threads so the UI never stalls behind
# slow I/O or process scans. Tasks with identical keys are deduplicated via run_exclusive().
import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import (
    QObject,
    QRunnable,
    Qt,
    QThread,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)
from shiboken6 import Shiboken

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

    def __init__(
        self,
        exclusive_key: str | None = None,
        owner_token: int | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.exclusive_key = exclusive_key
        self.owner_token = owner_token
        # Held while a result is emitted: Qt posts one event per connection and
        # drops the ones still missing when the GUI thread deletes the sender.
        self.emitting = threading.Lock()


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
        signals_parent: QObject | None = None
        if manager is not None and QThread.currentThread() == manager.thread():
            signals_parent = manager
        self.signals = WorkerSignals(
            exclusive_key=exclusive_key,
            owner_token=owner_token,
            parent=signals_parent,
        )
        if manager is not None and signals_parent is None:
            self.signals.moveToThread(manager.thread())
        self.setAutoDelete(True)

    def _wrap_with_context(self, err: Exception) -> Exception:
        if self.context is None:
            return err
        if isinstance(err, ContextualError):
            mode_key = (
                err.mode_key if err.mode_key is not None else self.context.mode_key
            )
            seq = err.seq if err.seq is not None else self.context.seq
            if mode_key != err.mode_key or seq != err.seq:
                return ContextualError(err.cause, mode_key=mode_key, seq=seq)
            return err
        if getattr(err, "mode_key", None) is None:
            return ContextualError(
                err, mode_key=self.context.mode_key, seq=self.context.seq
            )
        return err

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
                with self.signals.emitting:
                    self.signals.finished.emit(result)
            except RuntimeError:
                pass
        except Exception as e:
            target_name = getattr(self.target, "__name__", repr(self.target))
            logger.exception(f"Exception in worker thread for target {target_name}")
            err_to_emit = self._wrap_with_context(e)
            try:
                with self.signals.emitting:
                    self.signals.error.emit(err_to_emit)
            except RuntimeError:
                pass
        except BaseException as e:
            target_name = getattr(self.target, "__name__", repr(self.target))
            logger.critical(
                f"BaseException in worker thread for target {target_name}: {e}"
            )
            critical_err = RuntimeError(
                f"Worker critical error: {type(e).__name__}: {e}"
            )
            err_to_emit = self._wrap_with_context(critical_err)
            try:
                with self.signals.emitting:
                    self.signals.error.emit(err_to_emit)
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

    # Up to four network tasks can hang at once: a check or a download per edition,
    # the YMU update check and the translation refresh. Local tasks need the rest.
    def __init__(self, parent: QObject | None = None, max_threads: int = 8):
        super().__init__(parent)
        self._pool = QThreadPool(self)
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
        self._state_lock = threading.RLock()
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
        refused = False
        with self._state_lock:
            if self._is_shutting_down:
                refused = True
            else:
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
                signals.finished.connect(self._on_worker_finished, conn)
                signals.error.connect(self._on_worker_error, conn)

                if on_finished:
                    signals.finished.connect(on_finished, conn)
                if on_error:
                    signals.error.connect(on_error, conn)
                if on_progress:
                    signals.progress.connect(on_progress, conn)

                try:
                    self._pool.start(worker)
                    return True
                except Exception:
                    with self._signals_lock:
                        self._active_signals.discard(signals)
                    self._retire_signal_object(signals)
                    if exclusive_key is not None:
                        self._release_exclusive_key(
                            exclusive_key, owner_token=owner_token
                        )
                    if cleanup_callback:
                        try:
                            cleanup_callback()
                        except Exception as cb_err:
                            logger.debug(
                                f"Error in failed start cleanup_callback: {cb_err}"
                            )
                    raise

        if refused:
            logger.warning("WorkerManager is shutting down; refusing new task.")
            if exclusive_key is not None:
                self._release_exclusive_key(exclusive_key, owner_token=owner_token)
            if cleanup_callback:
                try:
                    cleanup_callback()
                except Exception as e:
                    logger.debug(f"Error in refused task cleanup_callback: {e}")
        return False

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
        with self._state_lock:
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

    def _retire_signal_object(self, signals: WorkerSignals) -> None:
        if not (isinstance(signals, QObject) and Shiboken.isValid(signals)):
            return
        if (
            signals.parent() is None
            and signals.thread() == self.thread()
            and QThread.currentThread() == self.thread()
        ):
            signals.setParent(self)
        signals.deleteLater()

    def _release_signals(self, signals: WorkerSignals) -> None:
        # Parented WorkerSignals stay C++-owned by WorkerManager until Qt's
        # DeferredDelete runs at the matching event loop level, so clearing
        # _retired_signals inside nested modal loops never prematurely frees
        # the C++ QObject while QMetaCallEvent/QMetaSenderSwitcher is active.
        with signals.emitting:
            pass
        if signals.exclusive_key is not None:
            # The worker releases its key only after emitting. If its thread is slow,
            # the receiver of the result could not start the same task again.
            self._release_exclusive_key(
                signals.exclusive_key, owner_token=signals.owner_token
            )
        with self._signals_lock:
            self._active_signals.discard(signals)
            if signals not in self._retired_signals:
                self._retired_signals.append(signals)
        self._retire_signal_object(signals)
        QTimer.singleShot(0, self, self._flush_retired_signals)

    @Slot()
    def _flush_retired_signals(self) -> None:
        with self._signals_lock:
            self._retired_signals.clear()

    def _clear_tracking_state(self) -> None:
        with self._keys_lock:
            self._active_keys.clear()
            self._key_owners.clear()
        with self._signals_lock:
            signals_to_retire = list(self._active_signals) + list(self._retired_signals)
            self._active_signals.clear()
            self._retired_signals.clear()
        seen_ids: set[int] = set()
        for sig in signals_to_retire:
            sig_id = id(sig)
            if sig_id in seen_ids:
                continue
            seen_ids.add(sig_id)
            self._retire_signal_object(sig)

    def cleanup(self, timeout_ms: int = 5000) -> bool:
        """Waits for running tasks to finish when the application exits."""
        self._shutdown_event.set()
        with self._state_lock:
            already_shutting_down = self._is_shutting_down
            if not already_shutting_down:
                self._is_shutting_down = True
                self._shutdown_budget_ms = timeout_ms
            budget_ms = self._shutdown_budget_ms

        if already_shutting_down:
            if self._pool.activeThreadCount() == 0:
                self._clear_tracking_state()
                return True
            wait_time = max(timeout_ms, budget_ms)
            done = self._pool.waitForDone(wait_time)
            if done:
                self._clear_tracking_state()
            else:
                logger.warning(
                    f"Background tasks did not finish within {wait_time}ms during final shutdown. "
                    f"Abandoned {self._pool.activeThreadCount()} task(s)."
                )
            return done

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
