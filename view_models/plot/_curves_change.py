"""
The change reports a ``GraphContent`` sends its ``on_change`` listener, one
per operation (or per ``coalesce_changes`` block): what a dock must redraw.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from ._plot_model import Trace
from ._visible_traces import AcceptOutcome


@dataclass(frozen=True)
class CurvesReplaced:
    """The curve list or its visibility changed as a whole -- redraw everything.

    ``first_curve`` is True when the graph went from holding no model at all to
    holding one, the moment a Local Filter card's Channel facet first has
    something to default onto. ``curves_added`` is True when the change ends
    holding more curves than it started with -- the first curve onto an empty
    graph is an added curve like any other."""

    first_curve: bool = False
    curves_added: bool = False


@dataclass(frozen=True)
class CurveAppended:
    """One curve was added without resolving the rest again.

    ``outcome`` says what the incremental path decided: draw just this curve,
    skip it (the mask hid it while others still show), or -- when a full pass
    is needed to explain why something is hidden -- the visibility was already
    re-resolved and everything must be redrawn."""

    trace: Trace
    outcome: AcceptOutcome


@dataclass(frozen=True)
class CurvesCleared:
    """The graph holds no curves any more."""


@dataclass(frozen=True)
class BandRmsBandMoved:
    """The user dragged the Band RMS band. The curves are untouched: a full redraw
    would take the band's lines away from under the mouse."""


@dataclass(frozen=True)
class SpectrogramsChanged:
    """The spectrograms held, or which one is shown, changed and no curve did:
    the background is drawn again, the curves stay. A change to both is a
    ``CurvesReplaced``, which redraws everything."""


CurvesChange = Union[CurvesReplaced, CurveAppended, CurvesCleared, BandRmsBandMoved, SpectrogramsChanged]
