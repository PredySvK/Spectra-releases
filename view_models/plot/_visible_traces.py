"""
Which traces of a ``PlotModel`` are visible -- the mask, X-domain, Format and
third-secondary-axis decision a graph draws through (issue #70, ADR §1.50,
§1.283).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from core.axis_projections import can_project
from core.units import check_units_compatibility

from ._plot_model import PlotModel, Trace


# =====================================================================
# Which traces are visible -- the one decision _draw_all() and the
# incremental added-curve path (graph_dock.add_curve) share,
# so the same graph can't read two ways ("drawn now, gone after the next
# render"). Pure: a PlotModel + a mask predicate + the dock's X domain in,
# a draw list plus the reason anything is missing out. See issue #70.
# =====================================================================

# The mask _draw_all() draws through: None means "no filter, draw everything"
# (GraphCurves.trace_filter). A hidden trace stays in the model's recipe --
# masking is a view state, not a data edit.
Mask = Optional[Callable[[Trace], bool]]


class HiddenReason(enum.Enum):
    """Why ``resolve_visible_traces`` returned fewer curves than the model
    holds. ``_draw_all()`` maps this onto the title wording -- the *decision*
    lives here, the phrasing stays with the renderer because it needs
    ``view.title`` and the domain name."""

    NONE = "none"
    MASK = "mask"          # the user's filter hid them
    X_DOMAIN = "x_domain"  # nothing survives the X projection
    FORMAT = "format"      # a block has no view in the Format shown (§1.283, §1.320)
    THIRD_AXIS = "third_axis"  # a third incompatible secondary unit, no ViewBox for it


class AcceptOutcome(enum.Enum):
    """What the incremental added-curve path should do with one newly appended
    trace, per ``VisibleTraces.accepts``."""

    DRAWN = "drawn"              # draw it
    HIDDEN_MASK = "hidden_mask"  # mask hid it but others still show -- silently skip
    NEEDS_RENDER = "needs_render"  # fall back to a full _draw_all() so it writes the title


def trace_fits_x_domain(trace: Trace, domain: str) -> bool:
    """Whether ``trace`` can be drawn against a dock whose X domain is
    ``domain``. Undeclared (``""``) on either side draws unconditionally
    (plot_model.Trace docstring); otherwise a matching quantity is free and
    anything else needs a registered, exact projection."""
    if not domain or not trace.x_quantity:
        return True
    return can_project(trace.x_quantity, domain, trace.compute_spec or {})


def trace_has_format_view(trace: Trace) -> bool:
    """Whether the block of ``trace`` has a view in the Format the trace is
    shown in (``NVHDataBlock.can_show``); a trace without a block, or not
    shown in a Format, always has."""
    can_show = getattr(trace.block, "can_show", None)
    return can_show is None or not trace.spectrum_format or can_show(trace.spectrum_format)


def drop_third_axis_unit(traces: List[Trace]) -> Tuple[List[Trace], int, Optional[str]]:
    """Only one secondary Y axis exists (``SecondaryAxis.ensure`` replaces
    rather than stacks). The first secondary unit encountered wins the axis;
    a later secondary trace whose unit doesn't fit it is excluded here
    instead of drawn-then-erased, so it can be reported.
    Returns the kept traces, how many were dropped, and the unit that won."""
    kept: List[Trace] = []
    established_unit: Optional[str] = None
    dropped = 0
    for trace in traces:
        if trace.axis == "secondary":
            if established_unit is None:
                established_unit = trace.unit
            elif not check_units_compatibility(trace.unit, established_unit):
                dropped += 1
                continue
        kept.append(trace)
    return kept, dropped, established_unit


@dataclass
class VisibleTraces:
    """The outcome of the visibility decision for one full render pass, and
    -- via ``accepts`` -- the running state the incremental added-curve path
    checks each new curve against without an O(N^2) full re-resolve."""

    draw: List[Trace] = field(default_factory=list)
    hidden_reason: HiddenReason = HiddenReason.NONE
    total: int = 0
    mask_passed: int = 0
    format_dropped: int = 0
    format_reasons: Tuple[str, ...] = ()
    third_axis_dropped: int = 0
    established_secondary_unit: Optional[str] = None

    def accepts(self, trace: Trace, mask: Mask, x_domain: str) -> AcceptOutcome:
        """Would this one newly appended ``trace`` survive, given what is
        already drawn? Same checks as ``resolve_visible_traces``, in the same
        order (mask -> X domain -> Format -> third secondary unit). On ``DRAWN`` the
        trace is appended to ``draw`` and may claim the secondary axis, so a
        curve added after it sees it."""
        if mask is not None and not mask(trace):
            return AcceptOutcome.HIDDEN_MASK if self.draw else AcceptOutcome.NEEDS_RENDER
        if not trace_fits_x_domain(trace, x_domain) or not trace_has_format_view(trace):
            return AcceptOutcome.NEEDS_RENDER
        if trace.axis == "secondary" and self.established_secondary_unit is not None:
            if not check_units_compatibility(trace.unit, self.established_secondary_unit):
                return AcceptOutcome.NEEDS_RENDER

        self.draw.append(trace)
        if trace.axis == "secondary" and self.established_secondary_unit is None:
            self.established_secondary_unit = trace.unit
        return AcceptOutcome.DRAWN


def resolve_visible_traces(model: PlotModel, mask: Mask, x_domain: str) -> VisibleTraces:
    """The full-pass visibility decision: mask -> X-domain fit -> a view in
    the Format shown -> drop a third secondary unit, then classify why
    anything is missing.

    ``mask`` hiding *some but not all* traces is not a hidden reason -- the
    curves that remain are shown and that is the normal filtered state. Only
    an empty draw list, a curve without a view in the Format, or a dropped
    third axis gets reported. When the draw list is empty and the mask hid
    *any* trace at all, that reads as MASK (matching the pre-existing "Filter
    hid N of N" wording); then the X domain, then the Format is the cause."""
    total = len(model.traces)
    passed = list(model.traces) if mask is None else [t for t in model.traces if mask(t)]
    mask_passed = len(passed)

    fitting = [t for t in passed if trace_fits_x_domain(t, x_domain)]
    shown = [t for t in fitting if trace_has_format_view(t)]
    format_dropped = len(fitting) - len(shown)
    format_reasons = tuple(dict.fromkeys(
        trace.block.find_missing_view_reason(trace.spectrum_format)
        for trace in fitting if not trace_has_format_view(trace)))
    kept, dropped, established = drop_third_axis_unit(shown)

    if total and not kept:
        if mask_passed < total:
            reason = HiddenReason.MASK
        elif not fitting:
            reason = HiddenReason.X_DOMAIN
        else:
            reason = HiddenReason.FORMAT
    elif format_dropped:
        reason = HiddenReason.FORMAT
    elif dropped:
        reason = HiddenReason.THIRD_AXIS
    else:
        reason = HiddenReason.NONE

    return VisibleTraces(
        draw=kept,
        hidden_reason=reason,
        total=total,
        mask_passed=mask_passed,
        format_dropped=format_dropped,
        format_reasons=format_reasons,
        third_axis_dropped=dropped,
        established_secondary_unit=established,
    )
