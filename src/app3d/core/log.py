"""Application log. Every entry is shown in the status bar and the Info editor."""

from dataclasses import dataclass, field
import time

from . import events


@dataclass
class LogEntry:
    level: str  # "INFO" | "WARNING" | "ERROR"
    message: str
    time: float = field(default_factory=time.time)


history: list[LogEntry] = []


def _emit(level: str, message: str) -> None:
    entry = LogEntry(level, message)
    history.append(entry)
    print(f"[{level}] {message}")
    events.emit("log", entry)


def info(message: str) -> None:
    _emit("INFO", message)


def warn(message: str) -> None:
    _emit("WARNING", message)


def error(message: str) -> None:
    _emit("ERROR", message)
