"""A closed About dialog must be freed on the GUI thread, not by a later garbage collection."""

import weakref

import pytest
from _harness import qt_app, themed_manager
from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication, QDialog

from core.worker_manager import WorkerManager
from ui.i18n.localization_manager import LocalizationManager
from ui.main_window import MainWindow


@pytest.mark.parametrize("opener", ["footer_button", "settings"])
def test_closed_about_dialog_is_released_without_gc(qtbot, opener):
    qt_app()
    wm = WorkerManager()
    win = MainWindow(
        themed_manager("dark"),
        wm,
        LocalizationManager(worker_manager=wm),
        auto_check=False,
    )
    qtbot.addWidget(win)
    seen = []

    def close_dialog():
        dialog = QApplication.activeModalWidget()
        seen.append(weakref.ref(dialog))
        dialog.close()

    QTimer.singleShot(0, close_dialog)
    button = (
        win.footer_button if opener == "footer_button" else win.settings_page.btn_about
    )
    button.click()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    assert len(seen) == 1
    assert win.findChildren(QDialog) == []
    wm.cleanup(timeout_ms=1000)
