"""
Source format: what an imported spectrum in an Imported result file holds --
Linear, Power or PSD (CONTEXT.md). An Import template states it, one answer for
the whole template; the reader hands it to the block as the Format the
pre-scaled spectrum is stored in (dsp §1.320). Not the spectrum Format, which
is how a curve is displayed.

The heading's unit may state it ("g²" Power, "g²/Hz" PSD); the wizard proposes
that, and a Power or PSD channel keeps the unit under the decoration ("g"), so
its label is composed like a computed spectrum's.
"""

from core.unit_label import resolve_unit_label

SOURCE_FORMAT_LINEAR = "linear"
SOURCE_FORMAT_POWER = "power"
SOURCE_FORMAT_PSD = "psd"
VALID_SOURCE_FORMATS = (SOURCE_FORMAT_LINEAR, SOURCE_FORMAT_POWER, SOURCE_FORMAT_PSD)


def resolve_stated_source_format(unit: str) -> str:
    """The Source format a unit text states: Power for a squared unit ("g²"), PSD for "g²/Hz", else blank."""
    stated = resolve_unit_label(unit).spectrum_format
    return stated if stated in (SOURCE_FORMAT_POWER, SOURCE_FORMAT_PSD) else ""


def resolve_source_format_unit(unit: str, source_format: str) -> str:
    """
    The unit a channel of this Source format keeps: under a Power or PSD
    decoration the unit says itself ("g²/Hz" -> "g"); a Linear channel, or a
    unit that states no squared format, keeps the text as it came.
    """
    if source_format == SOURCE_FORMAT_LINEAR or not resolve_stated_source_format(unit):
        return unit
    return resolve_unit_label(unit).unit
