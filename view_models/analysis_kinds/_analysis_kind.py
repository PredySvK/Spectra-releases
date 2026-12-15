"""The Analysis kind register -- see the component facade."""

import dataclasses
from typing import Dict, FrozenSet, Optional, Tuple

from core.block_kinds import (
    KIND_ORDER_CUT,
    KIND_ORDER_RESIDUAL,
    KIND_OVERALL_LEVEL,
    KIND_SPECTROGRAM,
    KIND_SPECTRUM,
    KIND_TIME_RESPONSE,
    KINDS,
    is_map_kind,
    spec_for,
)

ANALYSIS_TIME = "time"
ANALYSIS_SPECTRUM = "spectrum"
ANALYSIS_SPECTROGRAM = "spectrogram"
ANALYSIS_ORDERS = "orders"
ANALYSIS_OVERALL_LEVEL = "overall_level"


@dataclasses.dataclass(frozen=True)
class AnalysisKind:
    """
    What one Analysis kind means everywhere outside its compute dispatch.

    `name` is the one value on `dock.analysis_kind` and `TabSpec.analysis_kind`.

    `refresh_action` names the ribbon action that recomputes a tab of the kind
    in a refusal, `refresh_title` is what the graph says meanwhile; a kind
    that is only read (time) has neither. `cache_hit_settings` is what a
    cache hit's log line says matched. `tacho_missing_message` is the refusal,
    with a `{file_name}` slot, of a kind that cannot go without a tacho (empty:
    it can); a lane tracked against time needs none. `follows_first_curve`
    says a new channel dropped on a tab of the kind takes the settings of the
    graph's first curve while "new curve takes the trace's settings" is on.
    """
    name: str
    display_name: str
    block_kind: str
    icon: str = ""
    refresh_action: str = ""
    refresh_title: str = ""
    cache_hit_settings: str = "FFT settings"
    tacho_missing_message: str = ""
    follows_first_curve: bool = False

    @property
    def display_only_params(self) -> Tuple[str, ...]:
        """The Block kind's display-only parameters, never a copy."""
        return spec_for(self.block_kind).display_only_params


ANALYSIS_KINDS: Tuple[AnalysisKind, ...] = (
    AnalysisKind(
        name=ANALYSIS_TIME, display_name="Time",
        block_kind=KIND_TIME_RESPONSE, icon="⏱",
    ),
    AnalysisKind(
        name=ANALYSIS_SPECTRUM, display_name="Spectrum",
        block_kind=KIND_SPECTRUM, icon="📈",
        refresh_action="Refresh Spectrum", refresh_title="⏳ Recalculating 1D Spectrum...",
        follows_first_curve=True,
    ),
    AnalysisKind(
        name=ANALYSIS_SPECTROGRAM, display_name="Spectrogram",
        block_kind=KIND_SPECTROGRAM, icon="📦",
        refresh_action="Refresh Spectrogram", refresh_title="⏳ Recalculating...",
        tacho_missing_message=(
            "ERROR: Spectrogram tracked against RPM needs a Tacho channel in '{file_name}'. "
            "Set the ribbon to Time mode to view this channel."),
    ),
    AnalysisKind(
        name=ANALYSIS_ORDERS, display_name="Order tracking",
        block_kind=KIND_ORDER_CUT, icon="⚡",
        refresh_action="Extract Order Cuts", refresh_title="⏳ Reading channel...",
        tacho_missing_message="ERROR: Order Tracking strictly requires a Tacho channel in '{file_name}'.",
    ),
    AnalysisKind(
        name=ANALYSIS_OVERALL_LEVEL, display_name="Overall Level",
        block_kind=KIND_OVERALL_LEVEL, icon="📶",
        refresh_action="Refresh Overall Level", refresh_title="⏳ Reading channel...",
        cache_hit_settings="settings",
        tacho_missing_message=(
            "ERROR: Overall Level tracked against RPM needs a Tacho channel in '{file_name}'. "
            "Switch Tracking Mode to 'Free Run (Time)' to view this channel."),
    ),
)

_BY_NAME: Dict[str, AnalysisKind] = {kind.name: kind for kind in ANALYSIS_KINDS}


def resolve_analysis_kind(name: str) -> AnalysisKind:
    """The register entry for `name`, or ValueError naming what is registered."""
    try:
        return _BY_NAME[name]
    except KeyError:
        raise ValueError(
            f"unknown analysis kind {name!r}; registered: {', '.join(_BY_NAME)}"
        ) from None


# The Analysis kind whose graph shows an Imported result of a Block kind: the
# graph that shows the computed kind (§1.134). A Residual lives in an Order
# tracking graph, where a computed one is drawn beside the order cuts.
_SHOWN_BY: Dict[str, str] = {
    KIND_ORDER_CUT: ANALYSIS_ORDERS,
    KIND_ORDER_RESIDUAL: ANALYSIS_ORDERS,
    KIND_OVERALL_LEVEL: ANALYSIS_OVERALL_LEVEL,
    KIND_SPECTRUM: ANALYSIS_SPECTRUM,
}


def resolve_imported_analysis_kind(block_kind: Optional[str]) -> Optional[str]:
    """The Analysis kind that shows an Imported result of this Block kind, None for a kind no graph shows it in."""
    return _SHOWN_BY.get(block_kind or "")


def resolve_curve_analysis_kind(block_kind: Optional[str]) -> str:
    """The kind of a graph whose first curve is of this Block kind (dock §1.331): the
    Analysis kind that shows it, a time record's for a curve no graph kind shows (no
    block, a time record). Names the graph; the tab's own Analysis kind is the tab's."""
    return resolve_imported_analysis_kind(block_kind) or ANALYSIS_TIME


def resolve_result_set_kinds(analysis_kind: str) -> FrozenSet[str]:
    """
    The Block kinds of the Result sets a graph of `analysis_kind` takes
    (dock §1.378, results §1.379 b.4): a spectrogram graph its spectrograms,
    every other graph the curve kinds -- any of them, side by side (§1.30).
    """
    if analysis_kind == ANALYSIS_SPECTROGRAM:
        return frozenset({KIND_SPECTROGRAM})
    return frozenset(kind for kind in KINDS if not is_map_kind(kind))
