"""Modal dialog displaying comprehensive project metadata, environment, credits, and open-source licenses."""

from __future__ import annotations

import html
import os
import platform
from typing import TYPE_CHECKING

import PySide6
from PySide6.QtCore import QSize, Qt, Slot, qVersion
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QPixmap,
)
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

from core import update_checker
from core.paths import icon, resource_path
from ui.styles.tokens import (
    FONT_FAMILY_LTR,
    FONT_FAMILY_MONO,
    FONT_FAMILY_RTL,
    get_theme_palette,
)
from ui.utils import (
    ICON_DARK_PATH,
    ICON_LIGHT_PATH,
    ICON_SVG_PATH,
    create_colored_pixmap,
    open_external_url,
)
from ui.widgets.animated_tab_bar import AnimatedTabBar
from ui.widgets.buttons import StatefulButton
from ui.widgets.dialogs.license_dialog import (
    LICENSE_METADATA,
    HoverableRichLabel,
    LicenseViewerDialog,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager


def _sanitize_about_rich_text(text: str) -> str:
    """Escapes untrusted HTML while preserving simple <b>...</b> bold emphasis tags."""
    escaped = html.escape(text, quote=True)
    return escaped.replace("&lt;b&gt;", "<b>").replace("&lt;/b&gt;", "</b>")


class AboutDialog(QDialog):
    """Modal dialog displaying comprehensive project metadata, runtime environment, credits, and open-source licenses."""

    def __init__(
        self,
        theme_manager: ThemeManager,
        loc_manager: LocalizationManager,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.theme_manager = theme_manager
        self.loc_manager = loc_manager

        # Determine clean version strings
        raw_version = update_checker.LOCAL_VERSION
        clean_version_number = raw_version.removeprefix("v")
        badge_version_text = f"v{clean_version_number}"

        # Dynamic dialog width based on the copyright and license string (measured with 12px label font)
        copyright_text = f"© 2024-2026 NiiV3AU • {loc_manager.tr('About.ShieldNotice', 'Free for non-commercial and permitted use under PolyForm Shield License 1.0.0.')}"
        label_font = QFont(self.font())
        label_font.setPixelSize(12)
        font_metrics = QFontMetrics(label_font)
        copyright_advance = font_metrics.horizontalAdvance(copyright_text)
        # 40px outer margins + 12px header margins + 48px logo + 14px spacing + 40px buffer
        computed_width = copyright_advance + 40 + 12 + 48 + 14 + 40
        initial_width = max(660, min(computed_width, 900))

        # Clamp against screen available geometry to prevent offscreen overflow on high DPI scaling
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail_geo = screen.availableGeometry() if screen else None
        if avail_geo:
            max_width = max(400, avail_geo.width() - 40)
            max_height = max(300, avail_geo.height() - 40)
            target_width = min(initial_width, max_width)
            target_height = min(600, max_height)
            min_width = min(540, target_width)
            min_height = min(360, target_height)
        else:
            target_width = initial_width
            target_height = 600
            min_width = 540
            min_height = 360

        self.setObjectName("AboutDialog")
        self.setWindowTitle(loc_manager.tr("About.Title", "About YMU"))
        self.setModal(True)
        self.resize(target_width, target_height)
        self.setMinimumSize(min_width, min_height)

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

        dir_attr = "rtl" if is_rtl else "ltr"
        text_align = "right" if is_rtl else "left"
        text_color = pal_tokens.text_dialog
        muted_color = pal_tokens.text_muted
        border_color = pal_tokens.border_about_card

        # --- Header Section ---
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(6, 4, 6, 4)
        header_layout.setSpacing(14)

        dpr = self.devicePixelRatio()
        logo_label = QLabel()
        if os.path.exists(ICON_SVG_PATH):
            icon_color = QColor("#FFFFFF") if is_dark else QColor("#121212")
            pixmap = create_colored_pixmap(
                ICON_SVG_PATH, icon_color, QSize(48, 48), dpr=dpr
            )
            logo_label.setPixmap(pixmap)
        else:
            fallback_icon_path = ICON_DARK_PATH if is_dark else ICON_LIGHT_PATH
            if not os.path.exists(fallback_icon_path):
                fallback_icon_path = icon("ymu.ico")
            if os.path.exists(fallback_icon_path):
                raw_px = QPixmap(fallback_icon_path)
                scaled_px = raw_px.scaled(
                    round(48 * dpr),
                    round(48 * dpr),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                if dpr != 1.0:
                    scaled_px.setDevicePixelRatio(dpr)
                logo_label.setPixmap(scaled_px)
        logo_label.setFixedSize(48, 48)
        header_layout.addWidget(logo_label)

        meta_layout = QVBoxLayout()
        meta_layout.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)

        title_label = QLabel("YimMenuUpdater")
        title_label.setObjectName("AboutTitle")
        title_row.addWidget(title_label, 0, Qt.AlignmentFlag.AlignVCenter)

        # Monochromatic subdued version badge (compact)
        version_badge = QLabel(badge_version_text)
        version_badge.setObjectName("VersionBadge")
        version_badge.setFixedHeight(20)
        version_badge.setContentsMargins(0, 0, 0, 0)
        version_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_row.addWidget(version_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch()

        link_colors = {
            "color_normal": ("#8B8B8B", "#555555"),
            "color_hover": ("#E0E0E0", "#121212"),
        }
        ext_icon_path = icon("external-link.svg")
        self.btn_website = StatefulButton(
            f"  {loc_manager.tr('About.BtnWebsite', 'Website')}",
            theme_manager=theme_manager,
            icon_path=ext_icon_path,
            **link_colors,
        )
        self.btn_website.setObjectName("LinkButton")
        self.btn_website.clicked.connect(self._on_website_clicked)

        self.btn_github = StatefulButton(
            f"  {loc_manager.tr('About.BtnGitHub', 'GitHub')}",
            theme_manager=theme_manager,
            icon_path=ext_icon_path,
            **link_colors,
        )
        self.btn_github.setObjectName("LinkButton")
        self.btn_github.clicked.connect(self._on_github_clicked)

        title_row.addWidget(self.btn_website)
        title_row.addWidget(self.btn_github)

        subtitle_label = QLabel(
            loc_manager.tr(
                "About.Subtitle",
                "The smart launcher for YimMenu: Always updated, always ready.",
            )
        )
        subtitle_label.setObjectName("DialogSubtitle")
        subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        subtitle_label.setWordWrap(True)
        subtitle_label.setAlignment(
            Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        )

        copyright_label = QLabel(copyright_text)
        copyright_label.setObjectName("DialogSubtitle")
        copyright_label.setTextFormat(Qt.TextFormat.PlainText)
        copyright_label.setWordWrap(True)
        copyright_label.setAlignment(
            Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        )

        meta_layout.addLayout(title_row)
        meta_layout.addWidget(subtitle_label)
        meta_layout.addWidget(copyright_label)
        header_layout.addLayout(meta_layout)

        # --- Tabs Section ---
        self.tab_bar = AnimatedTabBar(theme_manager)
        self.tab_bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setUsesScrollButtons(False)
        self.tab_bar.addTab(loc_manager.tr("About.TabGeneral", "General"))
        self.tab_bar.addTab(loc_manager.tr("About.TabLicenses", "Licenses"))
        self.tab_bar.addTab(loc_manager.tr("About.TabCredits", "Credits"))

        centering_layout = QHBoxLayout()
        centering_layout.addStretch()
        centering_layout.addWidget(self.tab_bar)
        centering_layout.addStretch()

        self.content_stack = QStackedWidget()
        self._is_rtl = is_rtl
        self._dir_attr = dir_attr
        self._text_align = text_align
        self._font_family = font_family
        self._text_color = text_color
        self._link_color = pal_tokens.accent_link
        self._lrm = "&lrm;" if is_rtl else ""
        self._card_style = f"margin-bottom:10px; padding:12px; border:1px solid {border_color}; border-radius:8px;"

        available_locales = (
            loc_manager.get_available_locales()
            if hasattr(loc_manager, "get_available_locales")
            else []
        )
        lang_count = max(len(available_locales), 16)
        lbl_padding = (
            "padding: 4px 0 4px 20px;" if is_rtl else "padding: 4px 20px 4px 0;"
        )
        val_padding = "padding: 4px 0;"

        lrm = self._lrm

        # General Tab HTML
        desc_text = html.escape(
            loc_manager.tr(
                "About.Description",
                "The smart launcher, updater, and injector for YimMenu and YimMenuV2.",
            )
        )
        features_title = html.escape(loc_manager.tr("About.Features", "Key Features"))
        env_title = html.escape(loc_manager.tr("About.Environment", "Environment"))

        raw_env_specs = [
            ("YMU Version", clean_version_number, True),
            (
                "Python Runtime",
                f"{platform.python_version()} ({platform.architecture()[0]})",
                False,
            ),
            ("PySide6 / Qt", f"{PySide6.__version__} (Qt {qVersion()})", False),
            (
                "Operating System",
                f"{platform.system()} {platform.release()} ({platform.version()})",
                False,
            ),
        ]
        env_specs = [
            (html.escape(lbl, quote=True), html.escape(val, quote=True), bold)
            for lbl, val, bold in raw_env_specs
        ]

        if is_rtl:
            table_rows = "".join(
                f"<tr><td dir='rtl' align='right' style='{val_padding} font-family:{FONT_FAMILY_MONO}; font-size:12px; {'font-weight:600; ' if bold else ''}vertical-align:middle;'>{val}&lrm;</td>"
                f"<td dir='rtl' align='right' style='{lbl_padding} color:{muted_color}; width:164px; white-space:nowrap; vertical-align:middle;'>{lbl}:&lrm;</td></tr>"
                for lbl, val, bold in env_specs
            )
        else:
            table_rows = "".join(
                f"<tr><td dir='ltr' align='left' style='{lbl_padding} color:{muted_color}; width:164px; white-space:nowrap; vertical-align:middle;'>{lbl}:</td>"
                f"<td dir='ltr' align='left' style='{val_padding} font-family:{FONT_FAMILY_MONO}; font-size:12px; {'font-weight:600; ' if bold else ''}vertical-align:middle;'>{val}</td></tr>"
                for lbl, val, bold in env_specs
            )

        feat_dual = _sanitize_about_rich_text(
            loc_manager.tr(
                "About.FeatureDualEdition",
                "<b>Dual-Edition Support:</b> Seamless switching between GTA V Legacy (YimMenu) and Enhanced (YimMenuV2) with independent settings.",
            )
        )
        feat_auto = _sanitize_about_rich_text(
            loc_manager.tr(
                "About.FeatureAutoUpdates",
                "<b>Automated DLL Management:</b> Automatic update checks on startup, one-click downloads, and SHA-256 integrity verification.",
            )
        )
        feat_safe = _sanitize_about_rich_text(
            loc_manager.tr(
                "About.FeatureSafeInjection",
                "<b>Native Injection Engine:</b> Safe Win32 DLL injection with BattlEye detection and in-memory verification.",
            )
        )
        feat_lua = _sanitize_about_rich_text(
            loc_manager.tr(
                "About.FeatureLuaManagement",
                "<b>Lua Script Manager:</b> Direct script discovery, safe-mode bulk actions, and instant folder access.",
            )
        )
        feat_a11y = _sanitize_about_rich_text(
            loc_manager.tr(
                "About.FeatureAccessibility",
                "<b>Modern UI/UX:</b> Adaptive Dark/Light themes, full RTL layout support, and {0} localizations.",
            )
        ).format(lang_count)

        general_html = f"""
        <html dir='{dir_attr}'>
        <body dir='{dir_attr}' align='{text_align}' style='font-family:{font_family}; color:{text_color}; font-size:14px; line-height:140%;'>
          <p dir='{dir_attr}' align='{text_align}' style='margin:0 0 10px 0;'>
            {desc_text}
          </p>
          <p dir='{dir_attr}' align='{text_align}' style='margin:0 0 6px 0; font-weight:700; color:{text_color}; font-size:14px;'>
            {features_title}
          </p>
          <ul dir='{dir_attr}' align='{text_align}' style='margin:0 0 12px 0; padding-{("right" if is_rtl else "left")}:20px;'>
            <li dir='{dir_attr}' align='{text_align}'>{lrm}{feat_dual}{lrm}</li>
            <li dir='{dir_attr}' align='{text_align}'>{lrm}{feat_auto}{lrm}</li>
            <li dir='{dir_attr}' align='{text_align}'>{lrm}{feat_safe}{lrm}</li>
            <li dir='{dir_attr}' align='{text_align}'>{lrm}{feat_lua}{lrm}</li>
            <li dir='{dir_attr}' align='{text_align}'>{lrm}{feat_a11y}{lrm}</li>
          </ul>
          <p dir='{dir_attr}' align='{text_align}' style='margin:0 0 6px 0; font-weight:700; color:{text_color}; font-size:14px;'>
            {env_title}
          </p>
          <table dir='{dir_attr}' align='{text_align}' style='width:100%; border-collapse:collapse; font-size:12px; color:{text_color};'>
            {table_rows}
          </table>
        </body>
        </html>
        """

        card_style = self._card_style
        credits_lead_title = html.escape(
            loc_manager.tr("About.CreditsLeadTitle", "Lead Developer & Architecture"),
            quote=True,
        )
        credits_lead_desc = html.escape(
            loc_manager.tr(
                "About.CreditsLeadDesc",
                "Creator and maintainer of YimMenuUpdater (YMU).",
            ),
            quote=True,
        )
        credits_mod_title = html.escape(
            loc_manager.tr("About.CreditsModTitle", "Mod Menu Development"),
            quote=True,
        )
        credits_mod_desc = html.escape(
            loc_manager.tr(
                "About.CreditsModDesc",
                "Development and maintenance of the open-source YimMenu (Legacy) and YimMenuV2 (Enhanced Edition) mod menus.",
            ),
            quote=True,
        )
        credits_save_title = html.escape(
            loc_manager.tr("About.CreditsSaveTitle", "Local Saves"),
            quote=True,
        )
        credits_save_desc = html.escape(
            loc_manager.tr(
                "About.CreditsSaveDesc",
                "UnknownCheats community contributors for the local GTA Online save redirection tool.",
            ),
            quote=True,
        )
        credits_test_title = html.escape(
            loc_manager.tr("About.CreditsTestTitle", "Community & Beta Testers"),
            quote=True,
        )
        credits_test_desc = html.escape(
            loc_manager.tr(
                "About.CreditsTestDesc",
                "Special thanks to all community members and beta testers who tested pre-release builds, verified bug fixes, and suggested improvements across game updates.",
            ),
            quote=True,
        )

        # Credits Tab HTML
        credits_html = f"""
        <html dir='{dir_attr}'>
        <body dir='{dir_attr}' align='{text_align}' style='font-family:{font_family}; color:{text_color}; font-size:14px; line-height:150%;'>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>{credits_lead_title}</b><br>
            <b>NiiV3AU</b>: {credits_lead_desc}{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>{credits_mod_title}</b><br>
            <b>YimMenu Team & Contributors</b>: {credits_mod_desc}{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>{credits_save_title}</b><br>
            <b>FSL</b>: {credits_save_desc}{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>{credits_test_title}</b><br>
            {credits_test_desc}{lrm}
          </div>
        </body>
        </html>
        """

        self.content_stack.addWidget(self._build_scrollable_page(general_html))
        self.content_stack.addWidget(
            self._build_scrollable_page(
                self._build_licenses_html, on_link_activated=self._handle_license_click
            )
        )
        self.content_stack.addWidget(self._build_scrollable_page(credits_html))

        self.tab_bar.currentChanged.connect(self.content_stack.setCurrentIndex)
        if self.tab_bar.count() > 0:
            self.content_stack.setCurrentIndex(0)

        # Main Layout
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 16, 20, 16)
        main_layout.setSpacing(12)
        main_layout.addLayout(header_layout)
        main_layout.addLayout(centering_layout)
        main_layout.addWidget(self.content_stack, stretch=1)

        # Focus & Tab Chain (linear order; Qt wraps around automatically)
        self.setTabOrder(self.tab_bar, self.btn_website)
        self.setTabOrder(self.btn_website, self.btn_github)

    @Slot(str)
    def _handle_license_click(self, url: str) -> None:
        online_url, _, key = url.partition("#")
        meta = LICENSE_METADATA.get(key)
        if meta:
            parts: list[str] = []
            files = meta.get("files")
            if isinstance(files, list):
                for rel_path in files:
                    abs_path = resource_path(rel_path)
                    if (
                        not os.path.exists(abs_path)
                        and rel_path == "assets/licenses/LICENSE-POLYFORM-SHIELD.md"
                    ):
                        abs_path = resource_path("LICENSE.md")
                    if (
                        not os.path.exists(abs_path)
                        and rel_path == "assets/licenses/OFL.txt"
                    ):
                        abs_path = resource_path("assets/fonts/OFL.txt")
                    if os.path.exists(abs_path):
                        try:
                            with open(abs_path, encoding="utf-8") as f:
                                text = f.read().strip("\r\n")
                                if text:
                                    parts.append(text)
                        except OSError:
                            pass
            if parts:
                divider = "\n\n" + ("=" * 60) + "\n\n"
                content = divider.join(parts)
                is_md = bool(meta.get("is_markdown", False))
                dlg = LicenseViewerDialog(
                    title=str(meta.get("title", "License")),
                    text_content=content,
                    online_url=str(meta.get("url", "")) if meta.get("url") else None,
                    theme_manager=self.theme_manager,
                    loc_manager=self.loc_manager,
                    is_markdown=is_md,
                    parent=self,
                )
                dlg.exec()
                dlg.deleteLater()
                return

        target = online_url or url
        if target:
            open_external_url(target)

    def _build_scrollable_page(
        self,
        html_or_builder: str | Callable[[str], str],
        on_link_activated: Callable[[str], None] | None = None,
    ) -> QScrollArea:
        is_rtl = self._is_rtl
        text_color = self._text_color
        direction = (
            Qt.LayoutDirection.RightToLeft if is_rtl else Qt.LayoutDirection.LeftToRight
        )
        content_widget: QWidget
        if isinstance(html_or_builder, str):
            label = QLabel(html_or_builder)
            label.setObjectName("RichContentLabel")
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(True)
            if on_link_activated:
                label.setOpenExternalLinks(False)
                label.linkActivated.connect(on_link_activated)
            else:
                label.setOpenExternalLinks(True)
            label.setLayoutDirection(direction)
            label.setAlignment(
                Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignTop
            )
            content_widget = label
        else:
            content_widget = HoverableRichLabel(
                html_or_builder,
                is_rtl=is_rtl,
                text_color=text_color,
                on_link_activated=on_link_activated,
            )

        container = QWidget()
        container.setLayoutDirection(direction)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.addWidget(content_widget)
        layout.addStretch()

        scroll_area = QScrollArea()
        scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll_area.setLayoutDirection(direction)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setWidget(container)
        # setWidget() enables auto-fill, which would paint over the themed stack panel.
        container.setAutoFillBackground(False)
        return scroll_area

    def _license_link(
        self, url: str, key: str, hovered_link: str = "", text: str | None = None
    ) -> str:
        label = html.escape(text or url, quote=True)
        href = f"{url}#{key}"
        dec = "underline" if hovered_link in (href, key) else "none"
        return f"<a href='{href}' style='color:{self._link_color}; text-decoration:{dec};'>{label}</a>"

    def _build_licenses_html(self, hovered_link: str = "") -> str:
        dir_attr = self._dir_attr
        text_align = self._text_align
        font_family = self._font_family
        text_color = self._text_color
        lrm = self._lrm
        card_style = self._card_style
        link = self._license_link
        notice = html.escape(
            self.loc_manager.tr(
                "About.LicensesNotice",
                "YimMenuUpdater is source-available software built upon free and open-source libraries. We gratefully acknowledge the following projects:",
            ),
            quote=True,
        )
        return f"""
        <html dir='{dir_attr}'>
        <body dir='{dir_attr}' align='{text_align}' style='font-family:{font_family}; color:{text_color}; font-size:14px; line-height:150%;'>
          <p dir='{dir_attr}' align='{text_align}' style='margin:0 0 12px 0;'>
            {notice}{lrm}
          </p>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>YimMenuUpdater (YMU)</b><br>
            License: {link("https://polyformproject.org/licenses/shield/1.0.0", "ymu-shield", hovered_link, "PolyForm Shield License 1.0.0")}{lrm}<br>
            Copyright: © 2024-2026 NiiV3AU. Free for non-commercial and permitted use.{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>PySide6 / Qt6</b> (Official Python GUI Framework, incl. shiboken6)<br>
            License: {link("https://www.qt.io/licensing/", "pyside-lgpl", hovered_link, "GNU LGPL v3.0")}{lrm}<br>
            Copyright: © The Qt Company Ltd. and other contributors.{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>Rubik Typeface</b> (UI Typography)<br>
            License: {link("https://openfontlicense.org/open-font-license-official-text/", "rubik-ofl", hovered_link, "SIL Open Font License 1.1 (OFL)")}{lrm}<br>
            Copyright: © 2015 The Rubik Project Authors (Hubert & Fischer, Meir Sadan).{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>Lucide Icons</b> (Application Icons)<br>
            License: {link("https://opensource.org/license/isc-license-txt", "lucide-isc", hovered_link, "ISC License")}{lrm}<br>
            Copyright: © Cole Bemis, Lucide Contributors.{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>requests</b> (HTTP Networking Client; bundles urllib3, charset-normalizer, idna, certifi)<br>
            License: {link("https://www.apache.org/licenses/LICENSE-2.0", "requests-apache", hovered_link, "Apache License 2.0")}{lrm} (bundled deps: MIT / BSD-3-Clause / MPL-2.0){lrm}<br>
            Copyright: © Kenneth Reitz and contributors (see THIRD-PARTY-NOTICES.md).{lrm}
          </div>
          <div dir='{dir_attr}' align='{text_align}' style='{card_style}'>
            <b>YimMenu & YimMenuV2</b> (Grand Theft Auto V Mod Menus)<br>
            License: {link("https://www.gnu.org/licenses/old-licenses/gpl-2.0.html", "yimmenu-gpl", hovered_link, "GNU General Public License v2.0 (GPLv2)")}{lrm}<br>
            Copyright: © YimMenu Development Team.{lrm}
          </div>
        </body>
        </html>
        """

    @Slot()
    def _on_website_clicked(self) -> None:
        open_external_url("https://ymu.pages.dev/")

    @Slot()
    def _on_github_clicked(self) -> None:
        open_external_url("https://github.com/NiiV3AU/YMU")
