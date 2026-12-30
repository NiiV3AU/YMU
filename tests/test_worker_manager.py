"""Tests for Worker and WorkerManager concurrency, exclusive locking, emit guards, and shutdown lifecycle."""

import threading
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication

from core.worker_manager import Worker, WorkerManager


def test_worker_no_mandatory_progress_kwarg() -> None:
    """Targets without progress_signal or **kwargs must not fail with TypeError."""

    def simple_target(x: int, y: int) -> int:
        return x + y

    worker = Worker(simple_target, 2, 3)
    worker.run()


def test_run_exclusive_key_released_on_worker_exit(
    worker_manager: WorkerManager,
) -> None:
    """Exclusive keys must be released in Worker's finally block even when GUI loop does not pump."""
    key = "test_exclusive_key"

    def failing_target() -> None:
        raise RuntimeError("deliberate failure")

    started = worker_manager.run_exclusive(key, failing_target)
    assert started is True

    worker_manager._pool.waitForDone(2000)

    with worker_manager._keys_lock:
        assert key not in worker_manager._active_keys


def test_worker_manager_cleanup_and_shutdown_rejection() -> None:
    """WorkerManager.cleanup returns boolean from pool and rejects subsequent tasks."""
    wm = WorkerManager()
    assert wm._is_shutting_down is False

    done = wm.cleanup(1000)
    assert done is True
    assert wm._is_shutting_down is True

    target = MagicMock()
    wm.run_task(target)
    target.assert_not_called()

    started = wm.run_exclusive("test_key", target)
    assert started is False


def test_run_task_returns_bool_and_refuses_when_shutting_down() -> None:
    """run_task returns True while active and False once shutdown begins."""
    wm = WorkerManager()
    ran: list[bool] = []
    started = wm.run_task(lambda: ran.append(True))
    assert started is True
    assert wm.cleanup(timeout_ms=1000) is True
    assert len(ran) == 1

    started_after = wm.run_task(lambda: ran.append(False))
    assert started_after is False


def test_run_exclusive_propagates_refusal() -> None:
    """run_exclusive returns False once WorkerManager is shutting down."""
    wm = WorkerManager()
    wm.cleanup(timeout_ms=1000)
    started = wm.run_exclusive("test_key", lambda: None)
    assert started is False


def test_worker_emit_guard_catches_runtime_error() -> None:
    """If signals.finished.emit raises RuntimeError (deleted C++ receiver), run() does not crash."""
    mock_sig = MagicMock()
    mock_sig.finished.emit.side_effect = RuntimeError("Internal C++ object deleted")
    worker = Worker(lambda: "ok")
    worker.signals = mock_sig
    try:
        worker.run()
    except RuntimeError:
        pytest.fail("Worker.run() let RuntimeError escape from finished.emit")


def test_worker_cleanup_short_circuits_on_repeated_call() -> None:
    """WorkerManager.cleanup does not repeat a full 5000ms wait if already shutting down."""
    wm = WorkerManager()
    wm._is_shutting_down = True
    with patch.object(wm._pool, "waitForDone", return_value=True) as mock_wait:
        res = wm.cleanup(5000)
        assert res is True
        mock_wait.assert_not_called()


def test_run_exclusive_queued_signal_does_not_release_next_owner(
    app: QApplication,
    worker_manager: WorkerManager,
) -> None:
    """A delayed queued finished signal from Worker 1 must not release Worker 2's active exclusive key."""
    key = "shared_exclusive_key"
    w1_done = threading.Event()
    w2_started = threading.Event()
    w2_release = threading.Event()

    def task1() -> str:
        w1_done.set()
        return "done1"

    def task2() -> str:
        w2_started.set()
        w2_release.wait(2.0)
        return "done2"

    try:
        assert worker_manager.run_exclusive(key, task1) is True
        assert w1_done.wait(2.0) is True
        # Wait for Worker 1's finally block to release the key before pumping Qt events,
        # leaving its queued finished signal pending on the GUI thread.
        worker_manager._pool.waitForDone(2000)

        assert worker_manager.run_exclusive(key, task2) is True
        assert w2_started.wait(2.0) is True

        # Pumping events now delivers Worker 1's queued finished signal while Worker 2 is running.
        app.processEvents()

        with worker_manager._keys_lock:
            assert key in worker_manager._active_keys
        assert worker_manager.run_exclusive(key, lambda: None) is False
    finally:
        w2_release.set()
        worker_manager._pool.waitForDone(2000)
        app.processEvents()


def test_cleanup_preserves_tracking_state_on_timeout_and_clears_on_done() -> None:
    """cleanup() preserves active tracking on waitForDone timeout and clears it when done=True."""
    from core.worker_manager import WorkerSignals

    wm = WorkerManager()
    sig = WorkerSignals()
    wm._active_keys.add("k1")
    wm._key_owners["k1"] = object()
    wm._active_signals.add(sig)
    wm._retired_signals.append(sig)

    with patch.object(wm._pool, "waitForDone", return_value=False):
        assert wm.cleanup(10) is False
    assert "k1" in wm._active_keys
    assert "k1" in wm._key_owners
    assert sig in wm._active_signals
    assert sig in wm._retired_signals

    with patch.object(wm._pool, "waitForDone", return_value=True):
        assert wm.cleanup(10) is True
    assert not wm._active_keys
    assert not wm._key_owners
    assert not wm._active_signals
    assert not wm._retired_signals


def test_worker_manager_parents_thread_pool_and_state_lock(app: QApplication) -> None:
    """WorkerManager parents itself to given parent and parents its internal QThreadPool to self."""
    from PySide6.QtCore import QObject

    parent = QObject()
    wm = WorkerManager(parent=parent, max_threads=2)
    assert wm.parent() is parent
    assert wm._pool.parent() is wm
    assert hasattr(wm, "_state_lock")
    wm.cleanup(timeout_ms=1000)


def test_worker_base_exception_preserves_context_mode_key() -> None:
    """Critical BaseException errors still attach mode_key and seq via ContextualError."""
    from core.models import ContextualError, TaskContext

    emitted: list[Exception] = []

    def fatal_target() -> None:
        raise SystemExit(2)

    ctx = TaskContext(mode_key="enhanced", seq=7)
    w = Worker(fatal_target, context=ctx)
    w.signals.error.connect(emitted.append)

    with pytest.raises(SystemExit):
        w.run()

    assert len(emitted) == 1
    assert isinstance(emitted[0], ContextualError)
    assert emitted[0].mode_key == "enhanced"
    assert emitted[0].seq == 7


def test_worker_incomplete_contextual_error_inherits_context() -> None:
    """An exception or ContextualError missing mode_key/seq inherits values from TaskContext."""
    from core.models import ContextualError, TaskContext

    emitted: list[Exception] = []

    def failing_target() -> None:
        raise ContextualError(ValueError("bad"), mode_key=None, seq=None)

    ctx = TaskContext(mode_key="legacy", seq=3)
    w = Worker(failing_target, context=ctx)
    w.signals.error.connect(emitted.append)
    w.run()

    assert len(emitted) == 1
    assert isinstance(emitted[0], ContextualError)
    assert emitted[0].mode_key == "legacy"
    assert emitted[0].seq == 3


def test_cleanup_preserves_queued_metacall_signals_until_event_loop_delivers(
    app: QApplication,
) -> None:
    """Clearing tracking state in cleanup(1000) must not destroy WorkerSignals before queued slots fire."""
    from PySide6.QtCore import QEventLoop, QTimer

    wm = WorkerManager()
    delivered: list[str] = []

    wm.run_task(lambda: "payload", on_finished=lambda res: delivered.append(str(res)))
    assert wm.cleanup(timeout_ms=1000) is True
    assert not wm._active_signals

    loop = QEventLoop()
    QTimer.singleShot(20, loop.quit)
    loop.exec()
    assert delivered == ["payload"]


def test_release_signals_defers_cpp_deletion_across_nested_modal_loop(
    app: QApplication,
) -> None:
    """Clearing _retired_signals inside a nested modal loop must not synchronously delete C++ WorkerSignals."""
    from PySide6.QtCore import QEventLoop, QTimer

    wm = WorkerManager()
    timeline: list[str] = []

    def on_finished(_res: object) -> None:
        loop = QEventLoop()
        QTimer.singleShot(20, loop.quit)
        loop.exec()
        timeline.append("after_on_finished")

    wm.run_task(lambda: "ok", on_finished=on_finished)
    wm._pool.waitForDone(2000)

    sigs = list(wm._active_signals)
    assert len(sigs) == 1
    sigs[0].destroyed.connect(lambda _obj=None: timeline.append("destroyed"))
    del sigs

    orig_flush = wm._flush_retired_signals

    def spy_flush() -> None:
        orig_flush()
        timeline.append("after_flush")

    with patch.object(wm, "_flush_retired_signals", side_effect=spy_flush):
        loop = QEventLoop()
        QTimer.singleShot(60, loop.quit)
        loop.exec()

    assert timeline == ["after_flush", "after_on_finished", "destroyed"]
    wm.cleanup(timeout_ms=1000)


@pytest.mark.parametrize("fails", [False, True])
def test_gui_thread_running_mid_emit_does_not_drop_the_result(
    app: QApplication, worker_manager: WorkerManager, fails: bool
) -> None:
    """The sender must outlive emit(): Qt drops events for connections it has not reached yet."""
    from PySide6.QtCore import QEventLoop, Qt, QTimer

    go, sender_gone = threading.Event(), threading.Event()
    received: list[object] = []

    def target() -> str:
        go.wait(2)
        if fails:
            raise ValueError("deliberate failure")
        return "payload"

    worker_manager.run_task(target)
    (signals,) = worker_manager._active_signals
    signal = signals.error if fails else signals.finished
    signals.destroyed.connect(sender_gone.set, Qt.ConnectionType.DirectConnection)
    # Holds the worker inside emit() until the GUI thread has destroyed the sender.
    signal.connect(lambda _: sender_gone.wait(0.1), Qt.ConnectionType.DirectConnection)
    signal.connect(received.append, Qt.ConnectionType.QueuedConnection)
    del signals, signal

    loop = QEventLoop()
    QTimer.singleShot(0, go.set)
    QTimer.singleShot(300, loop.quit)
    loop.exec()
    assert len(received) == 1


def test_hanging_network_tasks_leave_threads_for_local_work(
    app: QApplication, worker_manager: WorkerManager
) -> None:
    """All network tasks that can run at once must not hold up an injection."""
    release = threading.Event()
    local_done = threading.Event()
    try:
        for key in ("update_check_legacy", "download_enhanced", "ymu_update", "lang"):
            assert worker_manager.run_exclusive(key, release.wait, 10)
        worker_manager.run_task(local_done.set)
        assert local_done.wait(2)
    finally:
        release.set()


@pytest.mark.parametrize("fails", [False, True])
def test_exclusive_task_can_restart_as_soon_as_its_result_arrives(
    qtbot,
    worker_manager: WorkerManager,
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    """A worker thread that is slow after emitting must not block the next start."""
    restarted = threading.Event()
    release = worker_manager._release_exclusive_key

    def slow_in_worker(key: str, owner_token: int | None = None) -> None:
        if threading.current_thread() is not threading.main_thread():
            restarted.wait(2)
        release(key, owner_token=owner_token)

    monkeypatch.setattr(worker_manager, "_release_exclusive_key", slow_in_worker)
    starts: list[bool] = []

    def target() -> None:
        if fails:
            raise ValueError("deliberate failure")

    def restart(_result: object) -> None:
        starts.append(worker_manager.run_exclusive("key", lambda: None))
        restarted.set()

    worker_manager.run_exclusive("key", target, on_finished=restart, on_error=restart)
    qtbot.waitUntil(lambda: len(starts) == 1, timeout=1500)
    assert starts == [True]
