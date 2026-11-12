# settings_page.py - Backward compatibility facade re-exporting modular SettingsPage.
from core import settings as settings_manager
from ui.pages.settings import (
    AppearanceCard,
    InjectionCard,
    LuaManagerCard,
    MaintenanceCard,
    PathsCard,
    SettingsCard,
    SettingsPage,
)
from ui.pages.settings.lua_card import (
    LUA_LIST_FRAME_OVERHEAD,
    LUA_LIST_MAX_ROWS,
    LUA_LIST_MIN_ROWS,
    LUA_ROW_HEIGHT,
)

__all__ = [
    "LUA_LIST_FRAME_OVERHEAD",
    "LUA_LIST_MAX_ROWS",
    "LUA_LIST_MIN_ROWS",
    "LUA_ROW_HEIGHT",
    "AppearanceCard",
    "InjectionCard",
    "LuaManagerCard",
    "MaintenanceCard",
    "PathsCard",
    "SettingsCard",
    "SettingsPage",
    "settings_manager",
]
