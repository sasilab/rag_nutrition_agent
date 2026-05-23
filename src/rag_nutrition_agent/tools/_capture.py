"""Per-request tool-output side-channel.

Lives in its own module (not in `tools/__init__.py`) so the individual tool
files can import the capture API without creating a circular import. Same
leaf-module pattern as EP02's `tools/_capture.py` — preserved here because
EP03 has two tool files (`custom_tool.py` + future tools) and the circular
import would re-emerge if we put this back into __init__.
"""

from contextvars import ContextVar
from typing import Optional

_capture_buffer: ContextVar[Optional[dict]] = ContextVar("capture_buffer", default=None)


def start_capture() -> None:
    _capture_buffer.set({})


def take_capture() -> dict:
    data = _capture_buffer.get() or {}
    _capture_buffer.set(None)
    return data


def capture(key: str, payload: dict) -> None:
    buf = _capture_buffer.get()
    if buf is not None:
        buf[key] = payload
