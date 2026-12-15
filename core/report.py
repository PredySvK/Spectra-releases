"""
The shape of a Report's slides (spec #1206): what `view_models.report`
builds from a Report template and `io_modules.report` writes into the Slide
master. Data only.
"""

from dataclasses import dataclass
from typing import Tuple, Union


@dataclass(frozen=True)
class TitleSlide:
    """The first slide: the Report's title and the lines under it."""

    title: str
    lines: Tuple[str, ...] = ()


@dataclass(frozen=True)
class SlideTable:
    """A native table: its header row and its rows, every cell as text; `note`
    a line of text under it, "" for none."""

    header: Tuple[str, ...]
    rows: Tuple[Tuple[str, ...], ...]
    note: str = ""


@dataclass(frozen=True)
class TableSlide:
    """A titled slide: lines of text, then its tables one under another."""

    title: str
    lines: Tuple[str, ...]
    tables: Tuple[SlideTable, ...]


@dataclass(frozen=True)
class PicturesSlide:
    """A titled slide: its pictures (PNG bytes) side by side, its tables under the last one."""

    title: str
    pictures: Tuple[bytes, ...]
    tables: Tuple[SlideTable, ...]


Slide = Union[TitleSlide, TableSlide, PicturesSlide]


@dataclass(frozen=True)
class Report:
    """A Report's slides, in the order they are shown."""

    slides: Tuple[Slide, ...]
