"""Streamlit wrapper for the multi-photo capture component."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import streamlit.components.v1 as components

_COMPONENT_DIR = Path(__file__).resolve().parent.parent / "components" / "photo_capture"

_photo_capture = components.declare_component("photo_capture", path=str(_COMPONENT_DIR))


def photo_capture_widget(*, key: str, clear: bool = False) -> Optional[dict[str, Any]]:
    """
    Native camera + library picker. Compresses in the browser and only
    returns photos when the user taps Done.
    """
    return _photo_capture(clear=clear, key=key, default=None)
