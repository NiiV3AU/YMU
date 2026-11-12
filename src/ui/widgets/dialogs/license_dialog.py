"""Bundled license viewer dialog, rich license formatter, and metadata."""

from __future__ import annotations

import html
import os
import re
import webbrowser
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl, Slot
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QIcon,
    QPalette,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QTextBrowser,
    QVBoxLayout,
)

from core.paths import resource_path
from ui.utils import (
    ICON_DARK_PATH,
    ICON_LIGHT_PATH,
)
from ui.widgets.buttons import StatefulButton

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWidgets import (
        QWidget,
    )

    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager


class HoverableRichLabel(QLabel):
    """Rich text label that dynamically toggles underline styling on hovered links."""

    def __init__(
        self,
        html_builder: Callable[[str], str],
        is_rtl: bool,
        text_color: str,
        on_link_activated: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._html_builder = html_builder
        self._on_link_activated_cb = on_link_activated
        self._hovered_url = ""
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setOpenExternalLinks(False)
        self.setMouseTracking(True)
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if is_rtl else Qt.LayoutDirection.LeftToRight
        )
        self.setAlignment(
            (Qt.AlignmentFlag.AlignRight if is_rtl else Qt.AlignmentFlag.AlignLeft)
            | Qt.AlignmentFlag.AlignTop
        )
        self.setStyleSheet(f"color: {text_color}; background: transparent;")
        self.linkHovered.connect(self._on_link_hovered)
        self.linkActivated.connect(self._on_link_activated)
        self._refresh()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if self._hovered_url:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self._hovered_url:
            self._hovered_url = ""
            self._refresh()
        self.unsetCursor()

    @Slot(str)
    def _on_link_hovered(self, url: str):
        if self._hovered_url != url:
            self._hovered_url = url
            self._refresh()

    @Slot(str)
    def _on_link_activated(self, url: str):
        if self._on_link_activated_cb:
            self._on_link_activated_cb(url)
        else:
            target = url.split("#", maxsplit=1)[0] if "#" in url else url
            if target:
                webbrowser.open(target)

    def _refresh(self):
        self.setText(self._html_builder(self._hovered_url))
        if self._hovered_url:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()


_KNOWN_LICENSE_HEADERS = {
    "apache license",
    "gnu general public license",
    "gnu lesser general public license",
    "terms and conditions for use, reproduction, and distribution",
    "terms and conditions for copying, distribution and modification",
    "end of terms and conditions",
    "no warranty",
    "preamble",
    "definitions",
    "permission & conditions",
    "termination",
    "disclaimer",
}


def format_plain_license(raw_text: str, text_color: str, is_dark: bool) -> str:
    """Format plain-text license into HTML with centered title/section headers."""
    lines = raw_text.splitlines()
    body_parts = []
    for line in lines:
        stripped = line.strip()
        lead = len(line) - len(line.lstrip(" "))
        is_title = bool(
            stripped
            and (
                stripped.lower() in _KNOWN_LICENSE_HEADERS
                or (len(stripped) <= 70 and lead >= 12)
            )
        )

        if stripped.startswith("=") and len(stripped) >= 20:
            hr_color = "#3A3A3A" if is_dark else "#D0D7DE"
            body_parts.append(
                f"<hr style='border:0; border-top:1px solid {hr_color}; margin:16px 0;'>"
            )
        elif is_title:
            body_parts.append(
                f"<p align='center' style='font-weight:700; margin:8px 0;'>{html.escape(stripped)}</p>"
            )
        else:
            if not stripped:
                body_parts.append("<p style='margin:4px 0;'>&nbsp;</p>")
            else:
                body_parts.append(
                    f"<p style='margin:1px 0; white-space:pre-wrap;'>{html.escape(line)}</p>"
                )

    content_html = "".join(body_parts)
    font_family = "Consolas, 'Courier New', monospace"
    bg_color = "#242424" if is_dark else "#F8F9FA"
    return (
        f'<html><body style="background-color:{bg_color}; font-family:{font_family}; font-size:12px; '
        f'line-height:140%; color:{text_color}; margin:0; padding:0;">'
        f"{content_html}</body></html>"
    )


class LicenseTextBrowser(QTextBrowser):
    """QTextBrowser subclass that handles in-document markdown anchor jumps and external links."""

    def doSetSource(
        self,
        name: QUrl | str,
        type: QTextDocument.ResourceType = QTextDocument.ResourceType.UnknownResource,  # noqa: A002
    ) -> None:
        url_obj = name if isinstance(name, QUrl) else QUrl(name)
        url_str = url_obj.toString()
        if url_str.startswith("#") or url_obj.hasFragment():
            slug = url_obj.fragment() if url_obj.hasFragment() else url_str.lstrip("#")
            clean_target = re.sub(r"[^a-z0-9]+", " ", slug.lower()).strip()
            doc = self.document()
            block = doc.begin()
            while block.isValid():
                clean_block = re.sub(r"[^a-z0-9]+", " ", block.text().lower()).strip()
                if clean_block == clean_target:
                    cursor = QTextCursor(block)
                    self.setTextCursor(cursor)
                    r = self.cursorRect(cursor)
                    self.verticalScrollBar().setValue(
                        max(0, self.verticalScrollBar().value() + r.top() - 10)
                    )
                    return
                block = block.next()
        elif url_str.startswith(("http://", "https://")):
            webbrowser.open(url_str)


class LicenseViewerDialog(QDialog):
    """Modal dialog displaying bundled license text in a rich text, markdown, or monospace viewer."""

    def __init__(
        self,
        title: str,
        text_content: str,
        online_url: str | None,
        theme_manager: ThemeManager,
        loc_manager: LocalizationManager,
        is_markdown: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("LicenseViewerDialog")
        dialog_title = f"{title} - {loc_manager.tr('About.TabLicenses', 'Licenses')}"
        self.setWindowTitle(dialog_title)
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        screen = self.screen() or QGuiApplication.primaryScreen()
        avail_geo = screen.availableGeometry() if screen else None
        if avail_geo:
            target_width = min(680, max(420, avail_geo.width() - 40))
            target_height = min(560, max(320, avail_geo.height() - 40))
        else:
            target_width = 680
            target_height = 560

        self.resize(target_width, target_height)
        self.setMinimumSize(420, 320)

        is_dark = theme_manager.current_theme == "dark"
        icon_path = ICON_DARK_PATH if is_dark else ICON_LIGHT_PATH
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        is_rtl = (
            self.isRightToLeft()
            or (parent is not None and parent.isRightToLeft())
            or (theme_manager is not None and getattr(theme_manager, "is_rtl", False))
        )
        if is_rtl:
            self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            font_family = "Rubik, Segoe UI Arabic, Segoe UI, Tahoma, sans-serif"
        else:
            self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            font_family = (
                "Rubik, Segoe UI, Segoe UI Arabic, Yu Gothic UI, Microsoft YaHei UI, "
                "Microsoft JhengHei UI, Malgun Gothic, Nirmala UI, Leelawadee UI, Meiryo UI, Meiryo, sans-serif"
            )

        text_color = "#E0E0E0" if is_dark else "#121212"

        # Header Row: Title on the left/right, and LinkButton next to it
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(10)

        title_label = QLabel(title)
        title_label.setWordWrap(True)
        title_label.setStyleSheet(
            f"font-size: 16px; font-weight: 700; color: {text_color}; font-family: {font_family};"
        )
        header_layout.addWidget(title_label, 1, Qt.AlignmentFlag.AlignVCenter)

        # External Link Button in Header (matching About section LinkButtons)
        link_colors = {
            "color_normal": ("#8B8B8B", "#555555"),
            "color_hover": ("#E0E0E0", "#121212"),
        }
        self.online_url = online_url
        self.btn_open_online = None
        if online_url:
            self.btn_open_online = StatefulButton(
                f"  {loc_manager.tr('About.BtnOpenOnline', 'Open Online')}",
                theme_manager=theme_manager,
                icon_path=resource_path(
                    os.path.join("assets", "icons", "external-link.svg")
                ),
                **link_colors,
            )
            self.btn_open_online.setObjectName("LinkButton")
            self.btn_open_online.clicked.connect(self._on_open_online_clicked)
            header_layout.addWidget(
                self.btn_open_online, 0, Qt.AlignmentFlag.AlignVCenter
            )

        # Text Viewer (LicenseTextBrowser for selectable, rich/markdown or monospace view)
        self.text_browser = LicenseTextBrowser(self)
        self.text_browser.setObjectName("LicenseTextBrowser")
        self.text_browser.setFrameShape(QFrame.Shape.NoFrame)
        self.text_browser.setReadOnly(True)
        self.text_browser.setOpenExternalLinks(False)
        self.text_browser.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.text_edit = self.text_browser  # Compatibility alias

        # Explicit palette prevents native Windows 11 base color from showing through
        bg_qcolor = QColor("#242424" if is_dark else "#F8F9FA")
        text_qcolor = QColor("#E0E0E0" if is_dark else "#1A1D21")
        accent_qcolor = QColor("#28A745" if is_dark else "#218838")
        link_qcolor = QColor("#28A745" if is_dark else "#1A7F37")

        pal = self.text_browser.palette()
        pal.setColor(QPalette.ColorRole.Base, bg_qcolor)
        pal.setColor(QPalette.ColorRole.Text, text_qcolor)
        pal.setColor(QPalette.ColorRole.Highlight, accent_qcolor)
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Link, link_qcolor)
        pal.setColor(QPalette.ColorRole.LinkVisited, link_qcolor)
        self.text_browser.setPalette(pal)
        self.text_browser.viewport().setPalette(pal)

        # Set application palette Link role so Qt markdown converter does not default to Windows 11 accent blue (#99ebff)
        app_inst = QApplication.instance()
        if isinstance(app_inst, (QApplication, QGuiApplication)):
            app_pal = app_inst.palette()
            app_pal.setColor(QPalette.ColorRole.Link, link_qcolor)
            app_pal.setColor(QPalette.ColorRole.LinkVisited, link_qcolor)
            app_inst.setPalette(app_pal)

        # Detect markdown or formatted HTML
        is_md = is_markdown or text_content.lstrip().startswith("#")
        if is_md:
            body_bg = "#242424" if is_dark else "#F8F9FA"
            body_text = "#D0D0D0" if is_dark else "#24292F"
            md_css = (
                f"body {{ background-color: {body_bg}; color: {body_text}; font-family: {font_family}; }} "
                "h1 { font-size: 18px; font-weight: 700; color: #FFFFFF; margin-top: 0; margin-bottom: 12px; } "
                "h2 { font-size: 15px; font-weight: 700; color: #FFFFFF; margin-top: 16px; margin-bottom: 8px; } "
                "h3 { font-size: 13px; font-weight: 600; color: #E0E0E0; margin-top: 12px; margin-bottom: 6px; } "
                "p, li { font-size: 13px; line-height: 150%; color: #D0D0D0; } "
                "a { color: #28A745; text-decoration: none; } "
                "blockquote { border-left: 3px solid #28A745; margin: 8px 0; padding-left: 10px; color: #9E9E9E; } "
                "code { font-family: Consolas, monospace; font-size: 12px; color: #28A745; }"
                if is_dark
                else f"body {{ background-color: {body_bg}; color: {body_text}; font-family: {font_family}; }} "
                "h1 { font-size: 18px; font-weight: 700; color: #121212; margin-top: 0; margin-bottom: 12px; } "
                "h2 { font-size: 15px; font-weight: 700; color: #121212; margin-top: 16px; margin-bottom: 8px; } "
                "h3 { font-size: 13px; font-weight: 600; color: #24292F; margin-top: 12px; margin-bottom: 6px; } "
                "p, li { font-size: 13px; line-height: 150%; color: #24292F; } "
                "a { color: #1A7F37; text-decoration: none; } "
                "blockquote { border-left: 3px solid #1A7F37; margin: 8px 0; padding-left: 10px; color: #57606A; } "
                "code { font-family: Consolas, monospace; font-size: 12px; color: #0969DA; }"
            )
            self.text_browser.document().setDefaultStyleSheet(md_css)
            self.text_browser.setMarkdown(text_content)

            # Ensure all markdown link anchors explicitly carry the brand link color
            doc = self.text_browser.document()
            block = doc.begin()
            while block.isValid():
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    if fragment.isValid():
                        fmt = fragment.charFormat()
                        if fmt.isAnchor():
                            cursor = QTextCursor(doc)
                            cursor.setPosition(fragment.position())
                            cursor.setPosition(
                                fragment.position() + fragment.length(),
                                QTextCursor.MoveMode.KeepAnchor,
                            )
                            fmt.setForeground(link_qcolor)
                            cursor.setCharFormat(fmt)
                    it += 1
                block = block.next()
        else:
            self.text_browser.setHtml(
                format_plain_license(text_content, text_color, is_dark)
            )

        # Main Layout
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 16, 20, 16)
        main_layout.setSpacing(12)
        main_layout.addLayout(header_layout)
        main_layout.addWidget(self.text_browser, stretch=1)

        if self.btn_open_online:
            self.setTabOrder(self.btn_open_online, self.text_browser)
            self.setTabOrder(self.text_browser, self.btn_open_online)
        self.text_browser.setFocus()

    @Slot()
    def _on_open_online_clicked(self) -> None:
        if self.online_url:
            webbrowser.open(self.online_url)


LICENSE_METADATA = {
    "ymu-shield": {
        "title": "PolyForm Shield License 1.0.0",
        "files": ["assets/licenses/LICENSE-POLYFORM-SHIELD.md"],
        "url": "https://polyformproject.org/licenses/shield/1.0.0",
        "is_markdown": True,
    },
    "pyside-lgpl": {
        "title": "GNU LGPL v3.0 (PySide6 / Qt6)",
        "files": [
            "assets/licenses/LICENSE-LGPL-3.0.txt",
            "assets/licenses/LGPL-INSTALL.txt",
        ],
        "url": "https://www.qt.io/licensing/",
        "is_markdown": False,
    },
    "rubik-ofl": {
        "title": "SIL Open Font License 1.1 (Rubik)",
        "files": ["assets/licenses/OFL.txt"],
        "url": "https://openfontlicense.org/open-font-license-official-text/",
        "is_markdown": False,
    },
    "lucide-isc": {
        "title": "ISC License (Lucide Icons)",
        "files": ["assets/licenses/LICENSE-ISC.txt"],
        "url": "https://opensource.org/license/isc-license-txt",
        "is_markdown": False,
    },
    "requests-apache": {
        "title": "Apache License 2.0 (requests)",
        "files": ["assets/licenses/LICENSE-APACHE-2.0.txt"],
        "url": "https://www.apache.org/licenses/LICENSE-2.0",
        "is_markdown": False,
    },
    "yimmenu-gpl": {
        "title": "GNU General Public License v2.0 (YimMenu)",
        "files": ["assets/licenses/LICENSE-GPL-2.0.txt"],
        "url": "https://www.gnu.org/licenses/old-licenses/gpl-2.0.html",
        "is_markdown": False,
    },
}
