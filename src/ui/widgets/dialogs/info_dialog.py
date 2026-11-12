"""Modal info dialog showing tabbed text content in a fixed-size container."""

from __future__ import annotations

import html
import os
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from ui.utils import ICON_DARK_PATH, ICON_LIGHT_PATH

if TYPE_CHECKING:
    from ui.styles.theme_manager import ThemeManager


class InfoDialog(QDialog):
    """A reusable, modal dialog for showing information in fixed-size tabs."""

    def __init__(
        self,
        title: str,
        content: dict[str, str],
        theme_manager: ThemeManager,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("InfoDialog")
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        self.tab_bar = QTabBar()
        self.tab_bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.content_stack = QStackedWidget()

        self.tab_bar.setExpanding(False)
        self.tab_bar.setUsesScrollButtons(False)

        centering_layout = QHBoxLayout()
        centering_layout.addStretch()
        centering_layout.addWidget(self.tab_bar)
        centering_layout.addStretch()
        is_dark = theme_manager.current_theme == "dark"
        icon_path = ICON_DARK_PATH if is_dark else ICON_LIGHT_PATH
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        text_color = "#E0E0E0" if is_dark else "#121212"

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

        dir_attr = "rtl" if is_rtl else "ltr"
        text_align = "right" if is_rtl else "left"

        for tab_title, tab_content in content.items():
            self.tab_bar.addTab(tab_title)
            lines = tab_content.replace("\r\n", "\n").split("\n")
            paragraphs = "".join(
                f"<p dir='{dir_attr}' align='{text_align}' style='margin:0; padding:0; font-family:{font_family}; "
                f"font-size:16px; color:{text_color}; line-height:{'100%' if idx == len(lines) - 1 else '140%'};'>"
                f"{html.escape(line) if line.strip() else '&nbsp;'}</p>"
                for idx, line in enumerate(lines)
            )
            html_text = f"<html dir='{dir_attr}'><body dir='{dir_attr}'>{paragraphs}</body></html>"

            content_label = QLabel(html_text)
            content_label.setTextFormat(Qt.TextFormat.RichText)
            content_label.setLayoutDirection(
                Qt.LayoutDirection.RightToLeft
                if is_rtl
                else Qt.LayoutDirection.LeftToRight
            )
            content_label.setAlignment(
                (Qt.AlignmentFlag.AlignRight if is_rtl else Qt.AlignmentFlag.AlignLeft)
                | Qt.AlignmentFlag.AlignVCenter
            )
            content_label.setWordWrap(True)
            content_label.setOpenExternalLinks(True)

            page_widget = QWidget()
            page_layout = QHBoxLayout(page_widget)
            page_layout.setContentsMargins(30, 20, 30, 20)
            page_layout.addStretch()
            page_layout.addWidget(content_label)
            page_layout.addStretch()

            self.content_stack.addWidget(page_widget)

        self.tab_bar.currentChanged.connect(self.content_stack.setCurrentIndex)

        main_layout = QVBoxLayout(self)
        main_layout.addLayout(centering_layout)
        main_layout.addWidget(self.content_stack)

        if self.tab_bar.count() > 0:
            self.content_stack.setCurrentIndex(0)

        # All tab pages share one fixed size derived from the largest page, so
        # switching tabs can never resize or reposition the dialog.
        self.setFixedSize(self.sizeHint())
