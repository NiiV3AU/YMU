"""Unit tests for reusable modal dialogs (InfoDialog, AboutDialog, LicenseViewerDialog) and Qt 6.12 theme icon sync."""

import os
from unittest.mock import MagicMock, patch

import pytest
from _harness import apply_default_theme, themed_manager
from PySide6.QtCore import QPoint, QRect, Qt, QUrl
from PySide6.QtGui import QPalette, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QTextBrowser,
    QWidget,
)
from pytestqt.qtbot import QtBot

from core.paths import resource_path
from ui.i18n.localization_manager import LocalizationManager
from ui.styles.theme_manager import ThemeManager
from ui.styles.tokens import get_theme_palette
from ui.widgets.buttons import StatefulButton
from ui.widgets.dialogs import (
    LICENSE_METADATA,
    AboutDialog,
    InfoDialog,
    LicenseViewerDialog,
    format_plain_license,
)


def test_info_dialog_structure(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    content = {
        "Tab 1": "1. Short step\n2. Press [Start]\n3. Done",
        "Tab 2": "1. Much longer step description for the second tab\n2. Wait for the game screen to finish loading\n3. Click on [Inject YimMenu]\n4. Wait for completion\n5. Done!",
    }
    dlg = InfoDialog("Test Title", content, theme_manager=dark_theme)
    qtbot.addWidget(dlg)
    dlg.show()
    app.processEvents()

    assert dlg.windowTitle() == "Test Title"
    assert dlg.tab_bar.count() == 2
    assert dlg.content_stack.count() == 2

    page0 = dlg.content_stack.widget(0)
    layout0 = page0.layout()
    assert layout0 is not None
    assert layout0.count() == 3
    assert layout0.itemAt(0).spacerItem() is not None
    lbl0 = layout0.itemAt(1).widget()
    assert lbl0 is not None
    assert layout0.itemAt(2).spacerItem() is not None

    left_margin = lbl0.x()
    right_margin = page0.width() - lbl0.x() - lbl0.width()
    assert abs(left_margin - right_margin) <= 2


def test_info_dialog_keeps_fixed_size_on_tab_change(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    """InfoDialog uses one fixed content-derived size for every tab."""
    content = {
        "Tab 1": "Short.",
        "Tab 2": "A much longer page that would otherwise request more space.\n" * 8,
    }
    dlg = InfoDialog("Fixed", content, theme_manager=dark_theme)
    qtbot.addWidget(dlg)
    dlg.show()
    app.processEvents()

    initial = dlg.size()
    assert dlg.minimumSize() == initial
    assert dlg.maximumSize() == initial

    for index in range(dlg.tab_bar.count()):
        dlg.tab_bar.setCurrentIndex(index)
        app.processEvents()
        assert dlg.size() == initial


def test_info_dialog_rtl_structure(
    qtbot: QtBot, app: QApplication, rtl_theme: ThemeManager
) -> None:
    content = {
        "Tab 1": "1. اختر المشغل\n2. اضغط بدء",
        "Tab 2": "1. انتظر حتى تظهر شاشة البداية / القائمة الرئيسية للعبة\n2. اضغط على [حقن YimMenu]\n3. انتظر حتى ينتهي التحميل\n4. انتهيت!",
    }
    dlg = InfoDialog("RTL Title", content, theme_manager=rtl_theme)
    qtbot.addWidget(dlg)
    dlg.show()
    app.processEvents()

    page0 = dlg.content_stack.widget(0)
    layout0 = page0.layout()
    assert layout0 is not None
    assert layout0.count() == 3
    assert layout0.itemAt(0).spacerItem() is not None
    lbl0 = layout0.itemAt(1).widget()
    assert lbl0 is not None
    assert layout0.itemAt(2).spacerItem() is not None

    left_margin = lbl0.x()
    right_margin = page0.width() - lbl0.x() - lbl0.width()
    assert abs(left_margin - right_margin) <= 2


def test_info_dialog_escapes_html(qtbot: QtBot, dark_theme: ThemeManager) -> None:
    """InfoDialog escapes HTML entities in message lines to prevent injection."""
    parent = QWidget()
    qtbot.addWidget(parent)
    malicious_message = (
        "Line 1: <script>alert(1)</script>\nLine 2: <img src='x' onerror='evil()'>"
    )
    dialog = InfoDialog(
        "Security Notice",
        {"Details": malicious_message},
        theme_manager=dark_theme,
        parent=parent,
    )
    qtbot.addWidget(dialog)
    labels = dialog.findChildren(QLabel)
    content_label = next(
        (lbl for lbl in labels if "Security Notice" not in lbl.text()), None
    )
    assert content_label is not None
    html_text = content_label.text()
    assert "<script>" not in html_text
    assert "<img" not in html_text
    assert "&lt;script&gt;" in html_text
    assert "&lt;img" in html_text


def test_modal_dialogs_omit_delete_on_close_and_have_icon(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    """Synchronous .exec() modal dialogs must not set WA_DeleteOnClose and must carry window icons."""
    info_dlg = InfoDialog("Title", {"Tab": "Content"}, dark_theme)
    qtbot.addWidget(info_dlg)
    assert info_dlg.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
    assert not info_dlg.windowIcon().isNull()

    about_dlg = AboutDialog(dark_theme, loc_manager)
    qtbot.addWidget(about_dlg)
    assert about_dlg.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
    assert not about_dlg.windowIcon().isNull()

    lic_dlg = LicenseViewerDialog("Lic", "Text", None, dark_theme, loc_manager)
    qtbot.addWidget(lic_dlg)
    assert lic_dlg.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) is False
    assert not lic_dlg.windowIcon().isNull()
    assert not hasattr(lic_dlg, "text_edit")


def test_about_dialog_lang_count_floor(qtbot: QtBot) -> None:
    loc = MagicMock()
    loc.get_available_locales.return_value = ["en_US"]
    loc.tr = lambda k, d="", *a, **kw: d
    tm = MagicMock()
    tm.current_theme = "dark"
    tm.is_rtl = False

    about = AboutDialog(loc_manager=loc, theme_manager=tm)
    qtbot.addWidget(about)
    scroll = about.content_stack.widget(0)
    label = scroll.widget().layout().itemAt(0).widget()
    assert "16 localizations" in label.text()


def test_license_viewer_dialog_ltr_and_controls(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    text = "Sample License Text\nLine 2"
    dlg = LicenseViewerDialog(
        title="Sample License",
        text_content=text,
        online_url="https://example.com/license",
        theme_manager=dark_theme,
        loc_manager=loc_manager,
    )
    qtbot.addWidget(dlg)

    assert "Sample License" in dlg.windowTitle()
    assert isinstance(dlg.text_browser, QTextBrowser)
    assert dlg.text_browser.objectName() == "LicenseTextBrowser"
    assert dlg.text_browser.frameShape() == QFrame.Shape.NoFrame
    assert (
        dlg.text_browser.palette().color(QPalette.ColorRole.Base).name().upper()
        == "#2C2C2C"
    )
    assert (
        dlg.text_browser.palette().color(QPalette.ColorRole.Highlight).name().upper()
        == "#28A745"
    )
    assert dlg.text_browser.isReadOnly() is True
    assert dlg.text_browser.toPlainText().strip() == text
    assert dlg.text_browser.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert isinstance(dlg.btn_open_online, StatefulButton)
    assert dlg.btn_open_online.objectName() == "LinkButton"
    assert not hasattr(dlg, "btn_close")

    with patch(
        "PySide6.QtGui.QDesktopServices.openUrl", return_value=True
    ) as mock_open:
        dlg.btn_open_online.click()
        mock_open.assert_called_once_with(QUrl("https://example.com/license"))


def test_license_viewer_dialog_light_palette(
    qtbot: QtBot, light_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    text = "Sample Light License"
    dlg = LicenseViewerDialog(
        title="Light License",
        text_content=text,
        online_url=None,
        theme_manager=light_theme,
        loc_manager=loc_manager,
    )
    qtbot.addWidget(dlg)

    assert (
        dlg.text_browser.palette().color(QPalette.ColorRole.Base).name().upper()
        == "#ECEEF1"
    )
    assert (
        dlg.text_browser.palette().color(QPalette.ColorRole.Highlight).name().upper()
        == "#218838"
    )


def test_license_viewer_dialog_rtl_preserves_editor_ltr(
    qtbot: QtBot, rtl_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    text = "Legal Text Monospace"
    dlg = LicenseViewerDialog(
        title="Sample License RTL",
        text_content=text,
        online_url=None,
        theme_manager=rtl_theme,
        loc_manager=loc_manager,
    )
    qtbot.addWidget(dlg)

    assert dlg.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert dlg.text_browser.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert dlg.btn_open_online is None


def test_license_viewer_dialog_markdown_rendering(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    light_theme: ThemeManager,
    loc_manager: LocalizationManager,
) -> None:
    md_text = (
        "# Header 1\n\n## Subheader\n\n> Quote text\n\n"
        "Paragraph text with [Link](https://polyformproject.org/)."
    )
    dark_theme.apply_theme("dark")
    dlg = LicenseViewerDialog(
        title="Markdown License",
        text_content=md_text,
        online_url=None,
        theme_manager=dark_theme,
        loc_manager=loc_manager,
        is_markdown=True,
    )
    qtbot.addWidget(dlg)

    rendered_text = dlg.text_browser.toPlainText()
    assert "Header 1" in rendered_text
    assert "Quote text" in rendered_text
    assert "Paragraph text" in rendered_text

    html = dlg.text_browser.toHtml()
    assert "#99ebff" not in html.lower()
    assert "#28a745" in html.lower()

    light_theme.apply_theme("light")
    dlg_light = LicenseViewerDialog(
        title="Markdown License Light",
        text_content=md_text,
        online_url=None,
        theme_manager=light_theme,
        loc_manager=loc_manager,
        is_markdown=True,
    )
    qtbot.addWidget(dlg_light)
    html_light = dlg_light.text_browser.toHtml()
    assert "#99ebff" not in html_light.lower()
    assert "#1a7f37" in html_light.lower()


def test_license_viewer_dialog_centered_gnu_titles(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    text = (
        "                    GNU GENERAL PUBLIC LICENSE\n"
        "                       Version 2, June 1991\n\n"
        "Some body text line."
    )
    dlg = LicenseViewerDialog(
        title="GPL Test",
        text_content=text,
        online_url=None,
        theme_manager=dark_theme,
        loc_manager=loc_manager,
        is_markdown=False,
    )
    qtbot.addWidget(dlg)

    doc = dlg.text_browser.document()
    assert (
        doc.findBlockByNumber(0).blockFormat().alignment()
        == Qt.AlignmentFlag.AlignHCenter
    )
    assert (
        doc.findBlockByNumber(1).blockFormat().alignment()
        == Qt.AlignmentFlag.AlignHCenter
    )


def test_about_dialog_license_metadata_and_files() -> None:
    expected_keys = {
        "ymu-shield",
        "pyside-lgpl",
        "rubik-ofl",
        "lucide-isc",
        "requests-apache",
        "yimmenu-gpl",
    }
    assert set(LICENSE_METADATA.keys()) == expected_keys

    for key, meta in LICENSE_METADATA.items():
        assert meta["title"]
        assert meta["url"].startswith("http")
        assert len(meta["files"]) > 0
        for rel_path in meta["files"]:
            abs_path = resource_path(rel_path)
            assert os.path.exists(abs_path), (
                f"License file {rel_path} for {key} does not exist at {abs_path}"
            )
            with open(abs_path, encoding="utf-8") as f:
                content = f.read().strip()
            assert len(content) > 50


def test_about_dialog_handle_license_click(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    dlg = AboutDialog(theme_manager=dark_theme, loc_manager=loc_manager)
    qtbot.addWidget(dlg)

    with patch.object(QDialog, "exec") as mock_exec:
        dlg._handle_license_click(
            "https://polyformproject.org/licenses/shield/1.0.0#ymu-shield"
        )
        mock_exec.assert_called_once()

    with patch(
        "PySide6.QtGui.QDesktopServices.openUrl", return_value=True
    ) as mock_open:
        dlg._handle_license_click("https://unknown.com/page#other-unknown")
        mock_open.assert_called_once_with(QUrl("https://unknown.com/page"))


def test_format_plain_license_centering_apache_and_gnu() -> None:
    apache_raw = "                                 Apache License\n                           Version 2.0, January 2004\n"
    apache_html = format_plain_license(apache_raw, "#E0E0E0", is_dark=True)
    assert (
        "<p align='center' style='font-weight:700; margin:8px 0;'>Apache License</p>"
        in apache_html
    )
    assert (
        "<p align='center' style='font-weight:700; margin:8px 0;'>Version 2.0, January 2004</p>"
        in apache_html
    )

    gnu_raw = "                    GNU GENERAL PUBLIC LICENSE\n                       Version 2, June 1991\n"
    gnu_html = format_plain_license(gnu_raw, "#E0E0E0", is_dark=True)
    assert (
        "<p align='center' style='font-weight:700; margin:8px 0;'>GNU GENERAL PUBLIC LICENSE</p>"
        in gnu_html
    )
    assert (
        "<p align='center' style='font-weight:700; margin:8px 0;'>Version 2, June 1991</p>"
        in gnu_html
    )


def test_license_viewer_anchor_navigation(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    md = (
        "# PolyForm Shield License 1.0.0\n\n[Distribution License](#distribution-license)\n\n"
        + ("Text line\n\n" * 40)
        + "## Distribution License\n\nDetails"
    )
    dlg = LicenseViewerDialog(
        title="PolyForm",
        text_content=md,
        online_url=None,
        theme_manager=dark_theme,
        loc_manager=loc_manager,
        is_markdown=True,
    )
    qtbot.addWidget(dlg)
    dlg.show()

    dlg.text_browser.setSource(QUrl("#distribution-license"))
    assert dlg.text_browser.textCursor().position() > 0
    assert dlg.text_browser.textCursor().block().text() == "Distribution License"
    assert dlg.text_browser.verticalScrollBar().value() > 0

    dlg.text_browser.verticalScrollBar().setValue(0)
    clicked = False
    for y in range(0, 300, 2):
        for x in range(0, 400, 5):
            anc = dlg.text_browser.anchorAt(QPoint(x, y))
            if anc == "#distribution-license":
                QTest.mouseClick(
                    dlg.text_browser.viewport(),
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                    QPoint(x, y),
                )
                clicked = True
                break
        if clicked:
            break
    assert clicked, "Could not find anchor coordinates to click"
    assert dlg.text_browser.verticalScrollBar().value() > 0
    assert dlg.text_browser.textCursor().block().text() == "Distribution License"

    with patch(
        "PySide6.QtGui.QDesktopServices.openUrl", return_value=True
    ) as mock_open:
        dlg.text_browser.setSource(QUrl("https://example.com/external"))
        mock_open.assert_called_once_with(QUrl("https://example.com/external"))


def test_dialog_tab_focus_qss_rules(
    dark_theme: ThemeManager, light_theme: ThemeManager
) -> None:
    """Ensure dark and light stylesheets specify visible focus styles for InfoDialog and AboutDialog tabs."""
    dark_qss = dark_theme.get_stylesheet("dark")
    light_qss = light_theme.get_stylesheet("light")

    assert "QDialog#InfoDialog QTabBar::tab:focus" in dark_qss
    assert "QDialog#AboutDialog QTabBar::tab:focus" in dark_qss
    assert "#28A745" in dark_qss

    assert "QDialog#InfoDialog QTabBar::tab:focus" in light_qss
    assert "QDialog#AboutDialog QTabBar::tab:focus" in light_qss
    assert "#218838" in light_qss


def _get_next_tab_stop(widget: QWidget, root: QWidget) -> QWidget | None:
    curr = widget.nextInFocusChain()
    while curr and curr != widget:
        if (
            curr.focusPolicy() & Qt.FocusPolicy.TabFocus
            and curr.isVisibleTo(root)
            and curr.isEnabled()
        ):
            return curr
        curr = curr.nextInFocusChain()
    return curr


def test_about_dialog_tab_order_and_scroll_areas(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    """AboutDialog should cycle through interactive controls and keep scroll areas out of the tab chain."""
    dlg = AboutDialog(dark_theme, loc_manager)
    qtbot.addWidget(dlg)

    from PySide6.QtWidgets import QScrollArea

    scroll_areas = dlg.findChildren(QScrollArea)
    assert len(scroll_areas) == 3
    for sa in scroll_areas:
        assert sa.focusPolicy() == Qt.FocusPolicy.NoFocus

    # The title-bar X is the only close control; the tab chain loops through
    # the two header links.
    assert not hasattr(dlg, "btn_close")
    assert _get_next_tab_stop(dlg.tab_bar, dlg) == dlg.btn_website
    assert _get_next_tab_stop(dlg.btn_website, dlg) == dlg.btn_github
    assert _get_next_tab_stop(dlg.btn_github, dlg) == dlg.tab_bar


def test_license_viewer_dialog_tab_order(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    """LicenseViewerDialog tab order should cycle between the link and the text viewer."""
    dlg = LicenseViewerDialog(
        title="Test License",
        text_content="Content",
        online_url="https://example.com",
        theme_manager=dark_theme,
        loc_manager=loc_manager,
    )
    qtbot.addWidget(dlg)

    assert dlg.btn_open_online is not None
    assert not hasattr(dlg, "btn_close")
    assert _get_next_tab_stop(dlg.btn_open_online, dlg) == dlg.text_browser
    assert _get_next_tab_stop(dlg.text_browser, dlg) == dlg.btn_open_online


def test_dialog_tab_focus_pixel_rendering(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager, light_theme: ThemeManager
) -> None:
    """Focusing tab_bar in InfoDialog should visibly render the themed accent border/background."""
    from PySide6.QtGui import QPixmap

    # Dark Theme
    dark_theme.apply_theme("dark")
    info_dark = InfoDialog("Info", {"Tab 1": "A", "Tab 2": "B"}, dark_theme)
    qtbot.addWidget(info_dark)
    info_dark.resize(400, 300)
    info_dark.tab_bar.setFocus()
    app.processEvents()

    pix_dark = QPixmap(400, 300)
    info_dark.tab_bar.render(pix_dark)
    img_dark = pix_dark.toImage()

    green_dark = sum(
        1
        for y in range(img_dark.height())
        for x in range(img_dark.width())
        if img_dark.pixelColor(x, y).green() > 140
        and img_dark.pixelColor(x, y).red() < 60
    )
    assert green_dark > 0, "Dark mode tab focus pixels not found"

    # Light Theme
    light_theme.apply_theme("light")
    info_light = InfoDialog("Info", {"Tab 1": "A", "Tab 2": "B"}, light_theme)
    qtbot.addWidget(info_light)
    info_light.resize(400, 300)
    info_light.tab_bar.setFocus()
    app.processEvents()

    pix_light = QPixmap(400, 300)
    info_light.tab_bar.render(pix_light)
    img_light = pix_light.toImage()

    green_light = sum(
        1
        for y in range(img_light.height())
        for x in range(img_light.width())
        if img_light.pixelColor(x, y).green() > 120
        and img_light.pixelColor(x, y).red() < 60
    )
    assert green_light > 0, "Light mode tab focus pixels not found"


def test_dialogs_rtl_visual_alignment_not_double_mirrored(
    qtbot: QtBot, rtl_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    """Under RTL layoutDirection, labels use AlignLeading so Qt visually aligns them right (not double-mirrored left)."""
    info = InfoDialog("RTL", {"Tab": "Line 1"}, rtl_theme)
    qtbot.addWidget(info)
    lbl = info.content_stack.widget(0).findChild(QLabel)
    assert lbl is not None
    visual_info = QStyle.visualAlignment(
        Qt.LayoutDirection.RightToLeft, lbl.alignment()
    )
    assert bool(visual_info & Qt.AlignmentFlag.AlignRight)

    about = AboutDialog(rtl_theme, loc_manager)
    qtbot.addWidget(about)
    for label in about.findChildren(QLabel):
        if label.text() == "YimMenuUpdater" or label.objectName() == "VersionBadge":
            continue
        visual_about = QStyle.visualAlignment(
            Qt.LayoutDirection.RightToLeft, label.alignment()
        )
        assert bool(visual_about & Qt.AlignmentFlag.AlignRight), (
            f"Label {label.text()!r} double-mirrored to left under RTL: {visual_about}"
        )


def test_about_dialog_escapes_html_in_translations_and_env_specs(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """AboutDialog sanitizes remote translation strings (allowing only <b>) and escapes env_specs."""
    loc = MagicMock()
    loc.get_available_locales.return_value = ["en_US"]

    def fake_tr(key: str, default: str = "", *args, **kwargs) -> str:
        if key == "About.FeatureDualEdition":
            return "<b>Safe</b> <script>alert(1)</script>"
        if key == "About.CreditsLeadDesc":
            return "<img src=x onerror=alert(2)>"
        if key == "About.LicensesNotice":
            return "<a href='javascript:evil()'>Click</a>"
        return default

    loc.tr = fake_tr

    with patch("platform.system", return_value="<FakeOS>"):
        about = AboutDialog(dark_theme, loc)
    qtbot.addWidget(about)

    general_lbl = about.content_stack.widget(0).widget().findChild(QLabel)
    assert general_lbl is not None
    g_html = general_lbl.text()
    assert "<b>Safe</b>" in g_html
    assert "<script>" not in g_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in g_html
    assert "&lt;FakeOS&gt;" in g_html

    credits_lbl = about.content_stack.widget(2).widget().findChild(QLabel)
    assert credits_lbl is not None
    assert "<img " not in credits_lbl.text()
    assert "&lt;img src=x onerror=alert(2)&gt;" in credits_lbl.text()

    lic_widget = about.content_stack.widget(1).widget().layout().itemAt(0).widget()
    lic_html = (
        lic_widget.toHtml() if hasattr(lic_widget, "toHtml") else lic_widget.text()
    )
    assert "javascript:evil()" not in lic_html or "&lt;a " in lic_html


def test_hoverable_rich_label_does_not_rebuild_html_on_hover(
    qtbot: QtBot, app: QApplication
) -> None:
    """HoverableRichLabel invokes html_builder once at init and toggles link underline in-place."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    from ui.widgets.dialogs import HoverableRichLabel

    build_calls = 0

    def builder(hovered: str) -> str:
        nonlocal build_calls
        build_calls += 1
        return "<p><a href='https://example.com#k1' style='color:#28A745; text-decoration:none;'>Example Link</a></p>"

    widget = HoverableRichLabel(builder, is_rtl=False, text_color="#E0E0E0")
    qtbot.addWidget(widget)
    widget.resize(400, 100)
    widget.show()
    app.processEvents()
    assert build_calls == 1

    # Find link coordinate inside viewport and move cursor over it
    link_pt = None
    vp = widget.viewport() if hasattr(widget, "viewport") else widget
    for y in range(2, vp.height(), 3):
        for x in range(2, vp.width(), 5):
            if hasattr(widget, "anchorAt") and widget.anchorAt(QPoint(x, y)):
                link_pt = QPointF(x, y)
                break
        if link_pt is not None:
            break
    assert link_pt is not None
    move_ev = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        link_pt,
        link_pt,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    app.sendEvent(vp, move_ev)
    app.processEvents()
    assert build_calls == 1


def test_info_dialog_clamps_to_screen_geometry(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    """InfoDialog clamps its fixed size against screen.availableGeometry()."""
    tiny_screen = MagicMock()
    tiny_screen.availableGeometry.return_value = QRect(0, 0, 420, 320)

    long_content = {
        "Long": "\n".join(
            f"{i}. Very long explanation line that stretches far beyond a tiny screen width."
            for i in range(40)
        )
    }
    with patch.object(InfoDialog, "screen", return_value=tiny_screen):
        dlg = InfoDialog("Clamped", long_content, dark_theme)
    qtbot.addWidget(dlg)

    assert dlg.width() <= 380
    assert dlg.height() <= 280


def test_license_viewer_does_not_mutate_global_app_palette(
    qtbot: QtBot,
    app: QApplication,
    dark_theme: ThemeManager,
    loc_manager: LocalizationManager,
) -> None:
    """LicenseViewerDialog must not overwrite QApplication.instance().palette()."""
    from PySide6.QtGui import QColor

    orig_pal = app.palette()
    test_pal = QPalette(orig_pal)
    test_pal.setColor(QPalette.ColorRole.Link, QColor("#ABCDEF"))
    app.setPalette(test_pal)
    try:
        dlg = LicenseViewerDialog("Test", "Body", None, dark_theme, loc_manager)
        qtbot.addWidget(dlg)
        assert app.palette().color(QPalette.ColorRole.Link).name().upper() == "#ABCDEF"
    finally:
        app.setPalette(orig_pal)


def test_about_and_license_dialogs_preserve_first_tab_stop(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    """Tab order must start at tab_bar in AboutDialog and btn_open_online in LicenseViewerDialog without ring inversion."""
    about = AboutDialog(dark_theme, loc_manager)
    qtbot.addWidget(about)
    assert _get_next_tab_stop(about, about) == about.tab_bar
    assert _get_next_tab_stop(about.tab_bar, about) == about.btn_website
    assert _get_next_tab_stop(about.btn_website, about) == about.btn_github

    lic = LicenseViewerDialog(
        "Lic", "Content", "https://example.com", dark_theme, loc_manager
    )
    qtbot.addWidget(lic)
    assert _get_next_tab_stop(lic, lic) == lic.btn_open_online
    assert _get_next_tab_stop(lic.btn_open_online, lic) == lic.text_browser


@pytest.mark.parametrize("is_rtl", [False, True])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_about_dialog_pages_show_panel_background(
    qtbot: QtBot, loc_manager: LocalizationManager, theme: str, is_rtl: bool
) -> None:
    manager = themed_manager(theme, is_rtl=is_rtl)
    try:
        dlg = AboutDialog(manager, loc_manager)
        qtbot.addWidget(dlg)
        dlg.show()
        for index in range(dlg.content_stack.count()):
            dlg.tab_bar.setCurrentIndex(index)
            qtbot.wait(20)
            stack = dlg.content_stack
            point = stack.mapTo(dlg, QPoint(stack.width() // 2, 6))
            color = dlg.grab().toImage().pixelColor(point)
            assert color.name() == get_theme_palette(theme).bg_panel.lower()
    finally:
        apply_default_theme()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_checked_theme_button_ignores_hover(qtbot: QtBot, theme: str) -> None:
    themed_manager(theme)
    try:
        button = QPushButton()
        qtbot.addWidget(button)
        button.setObjectName("ThemeButton")
        button.setCheckable(True)
        button.resize(200, 60)
        button.show()

        def background(hovered: bool) -> str:
            option = QStyleOptionButton()
            button.initStyleOption(option)
            if hovered:
                option.state |= QStyle.StateFlag.State_MouseOver
            else:
                option.state &= ~QStyle.StateFlag.State_MouseOver
            canvas = QPixmap(button.size())
            painter = QStylePainter(canvas, button)
            painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
            painter.end()
            return canvas.toImage().pixelColor(12, 30).name()

        assert background(True) != background(False)
        button.setChecked(True)
        assert background(True) == background(False)
    finally:
        apply_default_theme()
