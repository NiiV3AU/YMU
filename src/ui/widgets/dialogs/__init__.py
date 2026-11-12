"""Modal dialogs package."""

from ui.widgets.dialogs.about_dialog import AboutDialog
from ui.widgets.dialogs.info_dialog import InfoDialog
from ui.widgets.dialogs.license_dialog import (
    LICENSE_METADATA,
    HoverableRichLabel,
    LicenseTextBrowser,
    LicenseViewerDialog,
    format_plain_license,
)

__all__ = [
    "LICENSE_METADATA",
    "AboutDialog",
    "HoverableRichLabel",
    "InfoDialog",
    "LicenseTextBrowser",
    "LicenseViewerDialog",
    "format_plain_license",
]
