# change_log.py - Keeps periodic checks from filling the log with the same line.
import logging
from collections.abc import Hashable


class ChangeLog:
    """Logs a message only if it differs from the last one on the same topic."""

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self._last: dict[Hashable, str] = {}

    def log(self, level: int, topic: Hashable, message: str) -> None:
        if self._last.get(topic) == message:
            return
        self._last[topic] = message
        self._logger.log(level, message)
