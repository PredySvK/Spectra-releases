"""
Core pure-function implementation of workspace tab label resolution.

Builds short Tab labels and tooltips for graph tabs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Mapping, Optional, Sequence, Union

from core.units import strip_channel_name_prefix
from view_models.analysis_kinds import resolve_analysis_kind

MAX_TAB_LABEL_LENGTH: int = 25


@dataclass(frozen=True)
class TabSource:
    """A data source displayed on a graph dock: measurement file/channel or result set."""
    file_name: str
    channel_name: str
    result_set_id: str = ""


@dataclass(frozen=True)
class TabLabel:
    """Short display label and full tooltip."""
    label: str
    tooltip: str


def build_tab_source(
    file_name: str = "",
    channel_name: str = "",
    result_set_id: str = "",
) -> TabSource:
    """Builds a TabSource from explicit parameters."""
    return TabSource(
        file_name=str(file_name or ""),
        channel_name=str(channel_name or ""),
        result_set_id=str(result_set_id or ""),
    )


def _elide(text: str, max_length: int = MAX_TAB_LABEL_LENGTH) -> str:
    """Truncates text exceeding max_length with an ellipsis character (…)."""
    if len(text) <= max_length:
        return text
    return text[: max_length - 1] + "…"


def _as_tab_source(item: Union[TabSource, Mapping[str, Any]]) -> TabSource:
    """Converts a TabSource or descriptor mapping to a TabSource."""
    if isinstance(item, TabSource):
        return item
    if isinstance(item, Mapping):
        file_name = str(item.get("file_name", "") or (item.get("meta_ref") or {}).get("file_name", ""))
        channel_name = str(item.get("channel_name", "") or (item.get("meta_ref") or {}).get("channel_name", ""))
        result_set_id = str(item.get("result_set_id", ""))
        return TabSource(file_name=file_name, channel_name=channel_name, result_set_id=result_set_id)
    return TabSource(file_name="", channel_name=str(item))


def _deduplicate_sources(sources: Sequence[Union[TabSource, Mapping[str, Any]]]) -> List[TabSource]:
    """
    Counts each measurement file + channel pair once, and each result-set curve once.
    """
    seen_measurement_keys = set()
    deduped: List[TabSource] = []
    for item in sources:
        source = _as_tab_source(item)
        if source.result_set_id:
            deduped.append(source)
        else:
            clean_chan = strip_channel_name_prefix(source.channel_name)
            key = (source.file_name, clean_chan)
            if key not in seen_measurement_keys:
                seen_measurement_keys.add(key)
                deduped.append(source)
    return deduped


def _subject_of(deduped: Sequence[TabSource]) -> str:
    """What ``deduped`` sources are, in a few words: "" for none, the channel
    of one, else the common channel or the common file "×N", or "Compare ×N"."""
    n = len(deduped)
    if n == 0:
        return ""
    cleaned_channels = [strip_channel_name_prefix(s.channel_name) for s in deduped]
    if n == 1:
        return cleaned_channels[0]
    files = [s.file_name for s in deduped if s.file_name]
    if len(set(cleaned_channels)) == 1 and cleaned_channels[0]:
        return f"{cleaned_channels[0]} ×{n}"
    if len(files) == n and len(set(files)) == 1 and files[0]:
        return f"{files[0]} ×{n}"
    return f"Compare ×{n}"


def resolve_tab_subject(sources: Sequence[Union[TabSource, Mapping[str, Any]]]) -> str:
    """What a graph's ``sources`` are, unshortened -- the one rule both the Tab
    label and the graph's title name their curves by (#1072): "" for none, the
    channel of a single source, else the common channel or the common file with
    "×N", or "Compare ×N"."""
    return _subject_of(_deduplicate_sources(sources))


def build_tab_label(
    analysis_kind: str,
    sources: Sequence[Union[TabSource, Mapping[str, Any]]] = (),
    *,
    custom_label: Optional[str] = None,
    max_label_length: int = MAX_TAB_LABEL_LENGTH,
) -> TabLabel:
    """
    Builds the display label and tooltip for a workspace graph tab.

    - Custom label: overrides the automatic label; tooltip retains source details.
    - Single source: <icon> <channel> (no ×N).
    - Comparison (N > 1):
        - common channel -> <icon> <channel> ×N
        - common file -> <icon> <file> ×N
        - otherwise -> <icon> Compare ×N
    - Label width is capped at max_label_length (~25 chars) with an ellipsis.
    """
    trimmed_custom = custom_label.strip() if custom_label else ""

    # Resolve analysis kind icon
    try:
        kind_entry = resolve_analysis_kind(analysis_kind)
        icon = kind_entry.icon
        display_name = kind_entry.display_name
    except (ValueError, KeyError):
        icon = ""
        display_name = analysis_kind

    prefix = f"{icon} " if icon else ""

    # 1. Deduplicated sources
    deduped = _deduplicate_sources(sources)
    n = len(deduped)

    # Build sources tooltip lines
    cleaned_channels = [strip_channel_name_prefix(s.channel_name) for s in deduped]
    source_lines: List[str] = []
    for s, ch in zip(deduped, cleaned_channels, strict=True):
        if s.file_name and ch:
            source_lines.append(f"{s.file_name} [{ch}]")
        elif s.file_name:
            source_lines.append(s.file_name)
        elif ch:
            source_lines.append(ch)

    sources_summary = "\n".join(source_lines)

    # 2. Custom label
    if trimmed_custom:
        tooltip = f"{trimmed_custom}\n{sources_summary}" if sources_summary else trimmed_custom
        return TabLabel(
            label=_elide(trimmed_custom, max_label_length),
            tooltip=tooltip,
        )

    # 3. Automatic label
    if n == 0:
        raw_label = f"{prefix}{display_name}".strip()
        tooltip = display_name
    else:
        raw_label = f"{prefix}{_subject_of(deduped)}".strip()
        if n == 1:
            tooltip = source_lines[0] if source_lines else cleaned_channels[0]
        else:
            tooltip = sources_summary

    return TabLabel(
        label=_elide(raw_label, max_label_length),
        tooltip=tooltip,
    )
