"""Public package. Heavy imports stay lazy so metadata scripts can run without OCR."""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["parse_asset", "extract_fields", "find_links"]


def __getattr__(name: str):
    if name in __all__:
        from pathology_relay import interfaces

        return getattr(interfaces, name)
    raise AttributeError(name)
