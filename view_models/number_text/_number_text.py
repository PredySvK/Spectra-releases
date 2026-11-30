"""The one reading of a typed number -- see the component facade."""
import math
from typing import Optional


def parse_number_text(text: str) -> Optional[float]:
    """The number `text` stands for; None for an empty text or one that is not
    a finite number. A decimal comma is taken as a point ("1500,5" is 1500.5)."""
    text = text.strip().replace(",", ".")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None
