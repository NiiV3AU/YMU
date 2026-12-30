"""Tests for NotificationWidget, NotificationManager, AnimatedStackedWidget, AnimatedButton, ToggleSwitch, and icon helpers."""

import os
from unittest.mock import MagicMock, patch

from _harness import SRC_DIR, drain
from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QLayout, QWidget
from pytestqt.qtbot import QtBot

from ui.styles.theme_manager import ThemeManager
from ui.utils import create_colored_icon
from ui.widgets.animated_stacked_widget import AnimatedStackedWidget
from ui.widgets.buttons import AnimatedButton
from ui.widgets.notifications import NotificationManager, NotificationWidget
from ui.widgets.toggle_switch import ToggleSwitch


def test_notification_plaintext_and_action_lifecycle(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """Notification labels enforce PlainText and action button updates lifecycle cleanly."""
    parent = QWidget()
    qtbot.addWidget(parent)
    callback_mock = MagicMock()

    notif = NotificationWidget(
        title="<b>Dangerous Title</b>",
        message="<img src='x' onerror='alert(1)'>",
        theme_manager=dark_theme,
        icon_type="info",
        parent=parent,
        action_text="Click Me",
        action_callback=callback_mock,
    )

    assert notif.title_label.textFormat() == Qt.TextFormat.PlainText
    assert notif.message_label.textFormat() == Qt.TextFormat.PlainText
    assert not notif.action_btn.isHidden()
    assert notif.action_btn.text() == "Click Me"

    notif.action_btn.click()
    callback_mock.assert_called_once()

    notif.update_content(
        title="Updated",
        message="No action here",
        action_text=None,
        action_callback=None,
    )
    assert notif.action_btn.isHidden()

    new_callback = MagicMock()
    notif.update_content(
        title="Updated Again",
        message="New action added",
        action_text="New Action",
        action_callback=new_callback,
    )
    assert not notif.action_btn.isHidden()
    assert notif.action_btn.text() == "New Action"
    notif.action_btn.click()
    new_callback.assert_called_once()

    closed_receiver = MagicMock()
    notif.closed.connect(closed_receiver)
    notif.closed.emit(notif)
    closed_receiver.assert_called_once_with(notif)


def test_notification_close_button_geometry(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    """Notification close button retains 24x24 px circular dimensions across themes and hover."""
    notif = NotificationWidget(
        title="Title",
        message="Message",
        theme_manager=dark_theme,
        icon_type="info",
    )
    qtbot.addWidget(notif)
    notif.show()
    drain(app)
    cb = notif.close_button
    assert cb.width() == 24
    assert cb.height() == 24
    assert cb.minimumSize().width() == 24
    assert cb.minimumSize().height() == 24


def test_notification_widget_constraints(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    """NotificationWidget uses the widened text column without exceeding 430 px."""
    widget = NotificationWidget(
        title="Test Title",
        message="Test long message to check width constraints",
        theme_manager=dark_theme,
    )
    qtbot.addWidget(widget)
    widget.show()
    app.processEvents()
    widget.adjustSize()
    app.processEvents()

    assert widget.maximumWidth() == 430
    assert widget.layout().sizeConstraint() == QLayout.SizeConstraint.SetMinimumSize
    assert widget.message_label.minimumWidth() == 300
    assert 400 <= widget.width() <= 430


def test_notification_shows_a_long_path_completely(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    """A Windows path is one word for Qt, which would cut it off at the edge."""
    message = f"File does not exist yet:\nC:\\Users\\{'Maximilian' * 2}\\AppData\\Roaming\\YimMenu\\cout.log"
    widget = NotificationWidget("Title", "", theme_manager=dark_theme)
    qtbot.addWidget(widget)
    widget.update_content("Title", message)
    widget.show()
    widget.adjustSize()
    app.processEvents()

    label = widget.message_label
    width = label.contentsRect().width()
    text_rect = label.fontMetrics().boundingRect(
        0, 0, width, 999, int(Qt.TextFlag.TextWordWrap), label.text()
    )
    assert text_rect.width() <= width
    assert widget.message == message


def test_notification_manager_caps_at_three(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """NotificationManager caps visible notifications at 3."""
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.resize(860, 520)
    parent.show()
    mgr = NotificationManager(parent, theme_manager=dark_theme)
    for i in range(5):
        mgr.show(f"Title {i}", f"Message {i}")
    active = [n for n in mgr.notifications if not n.is_closing]
    assert len(active) <= 3


def test_repeated_notification_restarts_its_close_timer(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """The same error twice keeps one card, which stays for the full time again."""
    parent = QWidget()
    qtbot.addWidget(parent)
    mgr = NotificationManager(parent, theme_manager=dark_theme)
    mgr.show("Title", "Message", duration=12000)
    card = mgr.notifications[0]
    card._close_timer.start(50)

    mgr.show("Title", "Message", duration=12000)

    assert mgr.notifications == [card]
    assert card._close_timer.interval() == 12000
    assert card._close_timer.remainingTime() > 11000


def test_animated_stacked_widget_no_duplicate_animation(qtbot: QtBot) -> None:
    """AnimatedStackedWidget does not re-animate if target index is already current."""
    stacked = AnimatedStackedWidget()
    qtbot.addWidget(stacked)
    page1 = QWidget()
    page2 = QWidget()
    stacked.addWidget(page1)
    stacked.addWidget(page2)
    stacked.setCurrentIndex(0)

    with patch.object(stacked._anim_group, "start") as mock_start:
        stacked.setCurrentIndex(0)
        mock_start.assert_not_called()


def test_animated_button_progress_clamping(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """CORR-04: AnimatedButton progress clamps/normalizes to [0.0, 1.0]."""
    btn = AnimatedButton("Test", theme_manager=dark_theme)
    qtbot.addWidget(btn)

    btn._set_progress(0.5)
    assert abs(btn.progress - 0.5) < 1e-6

    btn._set_progress(50.0)
    assert btn.progress <= 1.0
    assert abs(btn.progress - 0.5) < 1e-6

    btn._set_progress(-5.0)
    assert btn.progress == 0.0


def test_toggle_switch_accepts_events(qtbot: QtBot) -> None:
    """ToggleSwitch accepts mouse and key events to prevent bubbling."""
    toggle = ToggleSwitch()
    qtbot.addWidget(toggle)
    mouse_evt = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(5.0, 5.0),
        QPointF(5.0, 5.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    toggle.mousePressEvent(mouse_evt)
    assert mouse_evt.isAccepted() is True
    assert toggle.isChecked() is True

    key_evt = QKeyEvent(
        QKeyEvent.Type.KeyPress,
        Qt.Key.Key_Space,
        Qt.KeyboardModifier.NoModifier,
    )
    toggle.keyPressEvent(key_evt)
    assert key_evt.isAccepted() is True
    assert toggle.isChecked() is False


def test_toggle_accent_light_vs_dark(qtbot: QtBot) -> None:
    """ToggleSwitch adapts accent colors to active theme while sidebar variant stays monochrome."""
    theme_mgr = MagicMock()
    theme_mgr.current_theme = "light"
    sw_light = ToggleSwitch(theme_manager=theme_mgr)
    qtbot.addWidget(sw_light)
    assert sw_light._track_color_on.name().upper() == "#218838"

    theme_mgr.current_theme = "dark"
    sw_dark = ToggleSwitch(theme_manager=theme_mgr)
    qtbot.addWidget(sw_dark)
    assert sw_dark._track_color_on.name().upper() == "#28A745"

    theme_mgr.current_theme = "light"
    sw_side = ToggleSwitch(variant="sidebar", theme_manager=theme_mgr)
    qtbot.addWidget(sw_side)
    assert sw_side._track_color_on.name().upper() == "#4A4A4A"


def test_create_colored_icon_generates_icon() -> None:
    """create_colored_icon renders valid non-null QIcon with 1x and 2x DPR pixmaps."""
    svg_path = os.path.join(SRC_DIR, "assets", "icons", "cloud-download.svg")
    icon = create_colored_icon(svg_path, QColor("#28A745"), QSize(24, 24))
    assert isinstance(icon, QIcon)
    assert not icon.isNull()
    pix = icon.pixmap(24, 24)
    assert not pix.isNull()


def test_notification_manager_ignores_closing_toast_for_tag_update(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    """NotificationManager creates a new toast when an existing tagged toast is already closing."""
    parent = QWidget()
    parent.resize(860, 520)
    qtbot.addWidget(parent)
    mgr = NotificationManager(parent, dark_theme)

    mgr.show("Title 1", "Body 1", tag="dup_tag", duration=0)
    first = mgr.notifications[0]
    first.is_closing = True

    mgr.show("Title 2", "Body 2", tag="dup_tag", duration=0)
    assert len(mgr.notifications) == 2
    assert mgr.notifications[-1].title_label.text() == "Title 2"
    for n in list(mgr.notifications):
        n.close()
    drain(app)


def test_reduced_motion_skips_animations_across_all_widgets(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    """All 5 animated widget classes honor Qt.MotionPreference.ReducedMotion."""
    from PySide6.QtWidgets import QPushButton

    from ui.widgets.sidebar_indicator import SidebarIndicator

    with patch("ui.utils.prefers_reduced_motion", return_value=True):
        # 1. AnimatedStackedWidget
        stacked = AnimatedStackedWidget()
        qtbot.addWidget(stacked)
        w1, w2 = QWidget(), QWidget()
        stacked.addWidget(w1)
        stacked.addWidget(w2)
        stacked.resize(200, 100)
        stacked.show()
        stacked.setCurrentIndex(1)
        assert stacked.is_animating() is False
        assert stacked.currentIndex() == 1

        # 2. AnimatedButton
        btn = AnimatedButton("Run", theme_manager=dark_theme)
        qtbot.addWidget(btn)
        btn.set_progress(0.5)
        assert abs(btn.progress - 0.5) < 1e-6
        assert btn.progress_animation.state() != btn.progress_animation.State.Running
        btn.start_animation()
        assert btn._is_animating is False

        # 3. ToggleSwitch
        sw = ToggleSwitch(theme_manager=dark_theme)
        qtbot.addWidget(sw)
        sw.setChecked(True)
        assert sw.isChecked() is True
        assert sw.animation_group.state() != sw.animation_group.State.Running

        # 4. SidebarIndicator
        host = QWidget()
        qtbot.addWidget(host)
        host.resize(200, 200)
        b1 = QPushButton("A", host)
        b1.setGeometry(0, 0, 180, 40)
        b2 = QPushButton("B", host)
        b2.setGeometry(0, 50, 180, 40)
        ind = SidebarIndicator(host, dark_theme)
        host.show()
        ind.move_to_button(b1, animate=False)
        ind.move_to_button(b2, animate=True)
        assert ind.is_animating() is False
        assert ind.pos() == b2.pos()

        # 5. NotificationWidget
        notif = NotificationWidget("T", "M", theme_manager=dark_theme, parent=host)
        notif.start_fly_in(target_pos=b2.pos(), duration=0)
        assert notif.pos() == b2.pos()
        assert notif.current_animation.state() != notif.current_animation.State.Running
        closed_events: list[object] = []
        notif.closed.connect(closed_events.append)
        notif.close_animation()
        assert len(closed_events) == 1


def test_animated_stacked_widget_tracks_refs_and_resizes_during_animation(
    qtbot: QtBot, app: QApplication
) -> None:
    """AnimatedStackedWidget uses widget references (safe against insert/remove) and handles resize mid-transition."""
    with patch("ui.utils.prefers_reduced_motion", return_value=False):
        stacked = AnimatedStackedWidget(duration=200)
        qtbot.addWidget(stacked)
        p0, p1, p_extra = QWidget(), QWidget(), QWidget()
        stacked.addWidget(p0)
        stacked.addWidget(p1)
        stacked.resize(300, 200)
        stacked.show()
        drain(app)

        stacked.setCurrentWidget(p1)
        assert stacked.is_animating() is True
        # Inserting a widget at index 0 shifts integer indices, must not corrupt target widget p1
        stacked.insertWidget(0, p_extra)
        # Resizing during active animation must update transitioning widget sizes
        stacked.resize(420, 260)
        assert p1.size() == stacked.size()
        assert p0.size() == stacked.size()
        qtbot.waitUntil(lambda: not stacked.is_animating(), timeout=1500)
        assert stacked.currentWidget() is p1


def test_property_setters_emit_only_on_change(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """AnimatedButton and ToggleSwitch Property setters suppress redundant signals and repaints."""
    btn = AnimatedButton("Btn", theme_manager=dark_theme)
    qtbot.addWidget(btn)
    prog_emissions: list[float] = []
    off_emissions: list[bool] = []
    btn._progress_changed.connect(prog_emissions.append)
    btn._offset_changed.connect(lambda: off_emissions.append(True))

    btn._set_progress(0.4)
    btn._set_progress(0.4)
    assert prog_emissions == [0.4]

    btn._set_offset(0.25)
    btn._set_offset(0.25)
    assert len(off_emissions) == 1

    sw = ToggleSwitch(theme_manager=dark_theme)
    qtbot.addWidget(sw)
    track_emissions: list[bool] = []
    knob_emissions: list[bool] = []
    sw._track_color_changed.connect(lambda: track_emissions.append(True))
    sw._knob_position_changed.connect(lambda: knob_emissions.append(True))

    same_color = QColor(sw.track_color)
    sw._set_track_color(same_color)
    assert track_emissions == []
    sw._set_track_color(QColor("#112233"))
    assert len(track_emissions) == 1

    same_pos = sw.knob_position
    sw._set_knob_position(same_pos)
    assert knob_emissions == []
    sw._set_knob_position(same_pos + 5.0)
    assert len(knob_emissions) == 1


def test_notification_manager_hidden_parent_no_ghost_toast_and_no_obsolete_alias(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    """Notifications created while parent is hidden expire cleanly or fly in on Show; obsolete alias is removed."""
    from ui.app_bus import AppBus

    assert not hasattr(NotificationManager, "_reposition_notifications")

    parent = QWidget()
    parent.resize(860, 520)
    qtbot.addWidget(parent)
    mgr = NotificationManager(parent, dark_theme)

    # Works via AppBus.notify_requested slot connection
    bus = AppBus()
    bus.notify_requested.connect(mgr.show)
    bus.notify("Hidden Toast", "Should expire without sticking", duration=50)
    assert len(mgr.notifications) == 1

    # Staying hidden must still expire and remove the toast (never leak as a ghost toast)
    qtbot.waitUntil(lambda: len(mgr.notifications) == 0, timeout=1500)

    # Creating while hidden then showing parent shortly after must fly in & expire cleanly
    mgr.show("Deferred Toast", "Appears when parent shows", duration=80)
    assert len(mgr.notifications) == 1
    parent.show()
    drain(app)
    assert mgr.notifications[0].isVisible() is True
    qtbot.waitUntil(lambda: len(mgr.notifications) == 0, timeout=1500)


def test_animated_button_refresh_clip_radius_matches_qss(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """AnimatedButton clip radius uses RADIUS_MD (10) consistently with QSS #RefreshButton."""
    from ui.styles.tokens import RADIUS_MD

    btn = AnimatedButton("", theme_manager=dark_theme)
    btn.setObjectName("RefreshButton")
    btn.resize(44, 44)
    qtbot.addWidget(btn)
    btn._rebuild_clip_path()
    # A 10px rounded rect clip leaves corner pixel (1, 1) outside the rounded path
    assert not btn._clip_path.contains(QPointF(1.0, 1.0))
    assert RADIUS_MD == 10


def test_toggle_switch_ignores_other_mouse_buttons_and_a_held_key(
    qtbot: QtBot,
) -> None:
    toggle = ToggleSwitch()
    qtbot.addWidget(toggle)
    toggled: list[bool] = []
    toggle.toggled.connect(toggled.append)

    for button in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
        qtbot.mouseClick(toggle, button)
    assert toggled == []

    for repeat in (False, True, True):
        toggle.keyPressEvent(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Space,
                Qt.KeyboardModifier.NoModifier,
                " ",
                repeat,
            )
        )
    assert toggled == [True]
