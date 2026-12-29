"""Modal info dialog showing tabbed text content in a screen-bounded fixed-size container."""

from __future__ import annotations

import html
import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.styles.tokens import FONT_FAMILY_LTR, FONT_FAMILY_RTL, get_theme_palette
from ui.utils import ICON_DARK_PATH, ICON_LIGHT_PATH
from ui.widgets.animated_tab_bar import AnimatedTabBar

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

        self.tab_bar = AnimatedTabBar(theme_manager)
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
        pal = get_theme_palette("dark" if is_dark else "light")
        text_color = pal.text_dialog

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
                Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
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

        # Clamp content-derived fixed size against screen available geometry
        hint = self.sizeHint()
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail_geo = screen.availableGeometry() if screen else None
        if avail_geo is not None:
            max_width = max(320, avail_geo.width() - 40)
            max_height = max(240, avail_geo.height() - 40)
            if hint.width() > max_width or hint.height() > max_height:
                main_layout.removeWidget(self.content_stack)
                scroll_area = QScrollArea(self)
                scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                scroll_area.setWidgetResizable(True)
                scroll_area.setFrameShape(QFrame.Shape.NoFrame)
                scroll_area.setWidget(self.content_stack)
                main_layout.addWidget(scroll_area, stretch=1)
                target_size = QSize(
                    min(hint.width(), max_width), min(hint.height(), max_height)
                )
            else:
                target_size = hint
        else:
            target_size = hint

        self.setFixedSize(target_size)
