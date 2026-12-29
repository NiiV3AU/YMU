"""Pytest and pytest-qt configuration and shared fixtures for the YMU test suite."""

import gc
import os
import sys
from collections.abc import Generator

# Ensure tests/ and src/ are on sys.path before importing the hermetic test harness.
_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.abspath(os.path.join(_TESTS_DIR, os.pardir, "src"))
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import _harness  # noqa: E402
import pytest  # noqa: E402
from _harness import DEFAULT_THEME, apply_default_theme, qt_app, themed_manager  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.worker_manager import WorkerManager  # noqa: E402
from ui.i18n.localization_manager import LocalizationManager  # noqa: E402
from ui.styles.theme_manager import ThemeManager  # noqa: E402

# Cyclic GC runs on whichever thread happens to trigger it. A MainWindow is garbage as
# soon as its test returns (qtbot only holds a weakref), so a WorkerManager thread could
# destroy its widgets off the GUI thread and corrupt the heap.
gc.disable()


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown() -> None:
    """Collect on the main thread, after all fixtures have stopped their workers."""
    gc.collect()


@pytest.fixture(scope="session")
def qapp_args() -> list[str]:
    """Provide offscreen platform args for pytest-qt's qapp fixture."""
    return ["-platform", "offscreen"]


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    """Override pytest-qt's session qapp fixture to ensure bundled Rubik fonts are registered."""
    return qt_app()


@pytest.fixture(scope="session")
def app(qapp: QApplication) -> QApplication:
    """Alias for the font-primed offscreen QApplication."""
    return qapp


@pytest.fixture
def dark_theme(qapp: QApplication) -> Generator[ThemeManager, None, None]:
    """Return a ThemeManager with the dark QSS applied to the application."""
    tm = themed_manager("dark", is_rtl=False)
    yield tm
    if tm.current_theme != DEFAULT_THEME or tm.is_rtl or not qapp.styleSheet():
        apply_default_theme(DEFAULT_THEME)


@pytest.fixture
def light_theme(qapp: QApplication) -> Generator[ThemeManager, None, None]:
    """Return a ThemeManager with the light QSS applied to the application."""
    tm = themed_manager("light", is_rtl=False)
    yield tm
    apply_default_theme(DEFAULT_THEME)


@pytest.fixture
def rtl_theme(qapp: QApplication) -> Generator[ThemeManager, None, None]:
    """Return a ThemeManager with dark QSS + RTL overrides applied to the application."""
    tm = themed_manager("dark", is_rtl=True)
    yield tm
    apply_default_theme(DEFAULT_THEME)


@pytest.fixture
def loc_manager() -> Generator[LocalizationManager, None, None]:
    """Return a LocalizationManager that resets back to en_US on teardown."""
    loc = LocalizationManager()
    yield loc
    loc.set_locale("en_US")


@pytest.fixture(autouse=True)
def reset_singletons() -> Generator[None, None, None]:
    """Reset process-wide singletons and caches around every test."""
    from core import config, http, paths, release_service, settings, update_checker
    from core.game import launcher
    from ui.app_bus import reset_app_bus

    def _reset() -> None:
        config._config = None
        if os.path.exists(paths.YMU_CONFIG_FILE_PATH):
            try:
                os.remove(paths.YMU_CONFIG_FILE_PATH)
            except OSError:
                pass
        reset_app_bus()
        release_service.clear_memory_cache()
        settings._cache.clear()
        update_checker._update_cache.clear()
        launcher.invalidate_gta_dir_cache()
        http.close_session()

    _reset()
    yield
    _reset()


@pytest.fixture
def worker_manager() -> Generator[WorkerManager, None, None]:
    """Return a WorkerManager and cleanly shut down its thread pool after the test."""
    wm = WorkerManager()
    yield wm
    wm.cleanup(timeout_ms=1000)


__all__ = ["_harness"]
