"""Bundled license viewer dialog, rich license formatter, and metadata."""

from __future__ import annotations

import html
import os
import re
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
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QTextBrowser,
    QVBoxLayout,
)

from core.paths import icon
from ui.styles.tokens import (
    FONT_FAMILY_LTR,
    FONT_FAMILY_MONO,
    FONT_FAMILY_RTL,
    get_theme_palette,
)
from ui.utils import ICON_DARK_PATH, ICON_LIGHT_PATH, open_external_url
from ui.widgets.buttons import StatefulButton

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWidgets import (
        QWidget,
    )

    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager


class HoverableRichLabel(QTextBrowser):
    """Lightweight rich text viewer that toggles underline styling on hovered links without HTML rebuilds."""

    def __init__(
        self,
        html_builder: Callable[[str], str],
        is_rtl: bool,
        text_color: str,
        on_link_activated: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("RichContentBrowser")
        self._html_builder = html_builder
        self._on_link_activated_cb = on_link_activated
        self._hovered_url = ""
        self._link_ranges: dict[str, list[tuple[int, int]]] = {}

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setReadOnly(True)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if is_rtl else Qt.LayoutDirection.LeftToRight
        )
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet(
            f"color: {text_color}; background: transparent; border: none;"
        )
        self.document().setDocumentMargin(0)

        self.anchorClicked.connect(self._on_anchor_clicked)
        self.document().documentLayout().documentSizeChanged.connect(self._sync_height)

        self.setHtml(self._html_builder(""))
        self._index_link_ranges()
        self._sync_height()

    def text(self) -> str:
        """Returns the rendered HTML for read-only inspection."""
        return self.toHtml()

    def _index_link_ranges(self) -> None:
        ranges: dict[str, list[tuple[int, int]]] = {}
        doc = self.document()
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    href = fmt.anchorHref() if fmt.isAnchor() else ""
                    if href:
                        start = frag.position()
                        end = start + frag.length()
                        ranges.setdefault(href, []).append((start, end))
                it += 1
            block = block.next()
        self._link_ranges = ranges

    def _set_link_underline(self, href: str, underlined: bool) -> None:
        spans = self._link_ranges.get(href)
        if not spans:
            return
        doc = self.document()
        for start, end in spans:
            cursor = QTextCursor(doc)
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            fmt = cursor.charFormat()
            if fmt.fontUnderline() != underlined:
                fmt.setFontUnderline(underlined)
                cursor.setCharFormat(fmt)

    @Slot()
    def _sync_height(self) -> None:
        vp_width = self.viewport().width()
        if vp_width > 0:
            self.document().setTextWidth(float(vp_width))
        doc_h = round(self.document().size().height())
        if doc_h > 0:
            self.setFixedHeight(doc_h + 4)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_height()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_height()

    def mouseMoveEvent(self, event) -> None:
        href = self.anchorAt(event.position().toPoint())
        if href != self._hovered_url:
            if self._hovered_url:
                self._set_link_underline(self._hovered_url, False)
            self._hovered_url = href
            if href:
                self._set_link_underline(href, True)
                self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.viewport().unsetCursor()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_url:
            self._set_link_underline(self._hovered_url, False)
            self._hovered_url = ""
        self.viewport().unsetCursor()
        super().leaveEvent(event)

    @Slot(QUrl)
    def _on_anchor_clicked(self, url: QUrl) -> None:
        url_str = url.toString()
        if self._on_link_activated_cb:
            self._on_link_activated_cb(url_str)
        else:
            target = url_str.split("#", maxsplit=1)[0] if "#" in url_str else url_str
            if target:
                open_external_url(target)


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
    pal = get_theme_palette("dark" if is_dark else "light")
    hr_color = pal.border_about_card if is_dark else "#D0D7DE"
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
    return (
        f'<html><body style="background-color:{pal.bg_viewer}; font-family:{FONT_FAMILY_MONO}; font-size:12px; '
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
            open_external_url(url_str)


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
        pal_tokens = get_theme_palette("dark" if is_dark else "light")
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
            font_family = FONT_FAMILY_RTL
        else:
            self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            font_family = FONT_FAMILY_LTR

        text_color = pal_tokens.text_dialog

        # Header Row: Title on the leading side, and LinkButton next to it
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(10)

        title_label = QLabel(title)
        title_label.setObjectName("LicenseDialogTitle")
        title_label.setWordWrap(True)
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
                icon_path=icon("external-link.svg"),
                **link_colors,
            )
            self.btn_open_online.setObjectName("LinkButton")
            self.btn_open_online.clicked.connect(self._on_open_online_clicked)
            header_layout.addWidget(
                self.btn_open_online, 0, Qt.AlignmentFlag.AlignVCenter
            )

        # Text Viewer (LicenseTextBrowser for selectable, rich/markdown or monospace view)
        # Defer parenting until layout insertion so header btn_open_online stays first in tab order.
        self.text_browser = LicenseTextBrowser()
        self.text_browser.setObjectName("LicenseTextBrowser")
        self.text_browser.setFrameShape(QFrame.Shape.NoFrame)
        self.text_browser.setReadOnly(True)
        self.text_browser.setOpenExternalLinks(False)
        self.text_browser.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

        # Explicit palette prevents native Windows 11 base color from showing through
        bg_qcolor = QColor(pal_tokens.bg_viewer)
        text_qcolor = QColor(pal_tokens.text_primary)
        accent_qcolor = QColor(pal_tokens.accent_focus)
        link_qcolor = QColor(pal_tokens.accent_link)

        pal = self.text_browser.palette()
        pal.setColor(QPalette.ColorRole.Base, bg_qcolor)
        pal.setColor(QPalette.ColorRole.Text, text_qcolor)
        pal.setColor(QPalette.ColorRole.Highlight, accent_qcolor)
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Link, link_qcolor)
        pal.setColor(QPalette.ColorRole.LinkVisited, link_qcolor)
        self.text_browser.setPalette(pal)
        self.text_browser.viewport().setPalette(pal)

        # Detect markdown or formatted HTML
        is_md = is_markdown or text_content.lstrip().startswith("#")
        if is_md:
            h3_color = pal_tokens.text_primary if is_dark else pal_tokens.text_md_body
            md_css = (
                f"body {{ background-color: {pal_tokens.bg_viewer}; color: {pal_tokens.text_md_body}; font-family: {font_family}; }} "
                f"h1 {{ font-size: 18px; font-weight: 700; color: {pal_tokens.text_md_heading}; margin-top: 0; margin-bottom: 12px; }} "
                f"h2 {{ font-size: 15px; font-weight: 700; color: {pal_tokens.text_md_heading}; margin-top: 16px; margin-bottom: 8px; }} "
                f"h3 {{ font-size: 13px; font-weight: 600; color: {h3_color}; margin-top: 12px; margin-bottom: 6px; }} "
                f"p, li {{ font-size: 13px; line-height: 150%; color: {pal_tokens.text_md_body}; }} "
                f"a {{ color: {pal_tokens.accent_link}; text-decoration: none; }} "
                f"blockquote {{ border-left: 3px solid {pal_tokens.accent_link}; margin: 8px 0; padding-left: 10px; color: {pal_tokens.text_md_quote}; }} "
                f"code {{ font-family: {FONT_FAMILY_MONO}; font-size: 12px; color: {pal_tokens.text_md_code}; }}"
            )
            self.text_browser.document().setDefaultStyleSheet(md_css)
            self.text_browser.setMarkdown(text_content)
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
        self.text_browser.setFocus()

    @Slot()
    def _on_open_online_clicked(self) -> None:
        if self.online_url:
            open_external_url(self.online_url)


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
        "files": ["assets/fonts/OFL.txt"],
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
