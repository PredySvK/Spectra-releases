# core/metadata_value.py
"""
One raw metadata value -> its typed form for a schema field's `kind`.

The single rule for what "3000", "1 234,5" or "31.12.2025" mean as an int,
float or date. It sits in `core` so that both the ingest (`io_modules`,
which types Excel- and file-layer fields into `parsed_metadata`) and the
filter (`selection`, which reads channel-layer fields straight off each
channel) parse a value the same way.
"""

import datetime as _dt
from typing import Any, Optional

# Accepted on input; a date value is *stored* normalised to ISO "YYYY-MM-DD"
# (a string), which is both JSON-native for the project file and chronologically
# sortable as-is. The facet layer parses it back to a date for range compares.
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y")


def is_blank(value: Any) -> bool:
    """Whether `value` is no value at all: missing, or a whitespace-only text."""
    return value is None or (isinstance(value, str) and not value.strip())


def _parse_int(raw: Any) -> Optional[int]:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    text = str(raw).strip().replace(" ", "")
    if text.endswith(".0"):
        text = text[:-2]
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _parse_float(raw: Any) -> Optional[float]:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip().replace(" ", "")
    # A lone comma is a decimal separator here (European sheets); a string with
    # both is left alone rather than guessed at.
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _parse_date(raw: Any, date_format: Optional[str] = None) -> Optional[str]:
    """A raw cell -> ISO 'YYYY-MM-DD', or None. Any time component is dropped."""
    if isinstance(raw, _dt.datetime):
        return raw.date().isoformat()
    if isinstance(raw, _dt.date):
        return raw.isoformat()
    text = str(raw).strip()
    if not text:
        return None
    head = text.split()[0]
    formats = (date_format,) if date_format else DATE_FORMATS
    for fmt in formats:
        try:
            return _dt.datetime.strptime(head, fmt).date().isoformat()
        except (ValueError, TypeError):
            continue
    return None


def parse_value(raw: Any, kind: str, date_format: Optional[str] = None) -> Any:
    """One raw metadata cell -> its typed form, or None when blank/unparseable."""
    if is_blank(raw):
        return None
    if kind == "int":
        return _parse_int(raw)
    if kind == "float":
        return _parse_float(raw)
    if kind == "date":
        return _parse_date(raw, date_format=date_format)
    return raw.strip() if isinstance(raw, str) else str(raw)
