"""
What describe(what=measurement) and find_measurements tell the Agent about
measurements (mcp-tools §1.352, §1.353): channels, sampling, length, speed range
and metadata of one, and a page of Source IDs for many.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ._page import PageWindow, build_next_page_step, build_page_fields, build_page_warnings
from ._project_summary import build_listed
from ._describe_tool import DESCRIBE, DESCRIBE_FIELD, DESCRIBE_MEASUREMENT
from ._find_measurements_tool import FIND_MEASUREMENTS
from ._tool_result import build_tool_result

# A measurement names at most this many channels and metadata fields; the rest
# is only counted. A run with hundreds of channels must not flood the context.
MAX_DESCRIBED_ITEMS = 64


@dataclass(frozen=True)
class ChannelFacts:
    """One channel as the project stored it when the file was read."""

    name: str
    type: str
    unit: str
    sampling_rate: float          # Hz, 0 when the channel has none (an Imported result)
    duration: float               # s, 0 when unknown
    reading: str = ""             # "" for a waveform, else why not (core.models READING_*)


@dataclass(frozen=True)
class SpeedRange:
    """The lowest and highest value of the measurement's tacho, as recorded."""

    channel: str
    low: float
    high: float
    unit: str


@dataclass(frozen=True)
class MetadataValue:
    """One metadata field of one measurement; `value` is None when it has none."""

    key: str
    label: str
    value: Any


@dataclass(frozen=True)
class MeasurementFacts:
    """One measurement as plain values, gathered by orchestration; this module only words them."""

    source_id: str
    file: str
    test_setup: str
    loaded: bool                                   # its file was read in this session
    channels: Sequence[ChannelFacts] = ()
    metadata: Sequence[MetadataValue] = ()
    speed: Optional[SpeedRange] = None
    speed_problem: str = ""                        # why the speed range could not be read
    lost_parts: Sequence[str] = ()                 # what a Partially read file lost


def build_measurement_description(project: str, facts: MeasurementFacts) -> Dict[str, Any]:
    """The describe(what=measurement) result; `project` is the path as the Agent wrote it."""
    waveforms = [channel for channel in facts.channels if not channel.reading]
    rates = sorted({channel.sampling_rate for channel in waveforms if channel.sampling_rate > 0})
    duration = max((channel.duration for channel in waveforms), default=0.0)
    warnings = []
    if not facts.loaded:
        warnings.append("Its file is not in the Data Pool right now (a Missing measurement); "
                        "these are the facts the project stored when it was last read.")
    if facts.speed_problem:
        warnings.append(f"The speed range could not be read: {facts.speed_problem}")
    if facts.lost_parts:
        warnings.append("It is Partially read: " + "; ".join(facts.lost_parts))
    speed = None if facts.speed is None else {
        "channel": facts.speed.channel, "min": round(facts.speed.low, 1),
        "max": round(facts.speed.high, 1), "unit": facts.speed.unit}
    return build_tool_result(
        _measurement_sentence(facts, rates, duration),
        project=project,
        source_id=facts.source_id,
        file=facts.file,
        test_setup=facts.test_setup,
        sampling_rate_hz=rates[0] if len(rates) == 1 else rates,
        duration_s=round(duration, 6),
        speed=speed,
        channels=build_listed([_channel(channel) for channel in facts.channels], MAX_DESCRIBED_ITEMS),
        metadata=build_listed([{"key": item.key, "label": item.label, "value": item.value}
                               for item in facts.metadata], MAX_DESCRIBED_ITEMS),
        warnings=warnings,
        next_step=(f"Use the channel names and metadata keys here with {FIND_MEASUREMENTS} "
                   f"to find measurements like this one."),
    )


def _measurement_sentence(facts: MeasurementFacts, rates: List[float], duration: float) -> str:
    parts = [f"{len(facts.channels)} channel(s)"]
    if rates:
        parts.append(" / ".join(f"{rate:g} Hz" for rate in rates))
    if duration:
        parts.append(f"{duration:g} s")
    if facts.speed is not None:
        parts.append(f"{facts.speed.low:.0f}-{facts.speed.high:.0f} {facts.speed.unit}")
    return f"Measurement {facts.source_id} ({facts.file}): {', '.join(parts)}."


def _channel(channel: ChannelFacts) -> Dict[str, Any]:
    described: Dict[str, Any] = {"name": channel.name, "type": channel.type, "unit": channel.unit}
    if channel.sampling_rate:
        described["sampling_rate_hz"] = channel.sampling_rate
    if channel.reading:
        described["reading"] = channel.reading
    return described


@dataclass(frozen=True)
class MeasurementRow:
    """One measurement find_measurements found; `values` are the columns the Agent asked about."""

    source_id: str
    file: str
    test_setup: str
    values: Mapping[str, Any]


def build_measurement_list(project: str, rows: Sequence[MeasurementRow], window: PageWindow,
                           searched: bool) -> Dict[str, Any]:
    """
    One page of find_measurements: `rows` are every match, in the core's
    order, and `window` picks the page. `searched` says whether the Agent
    named columns at all.
    """
    found = "match" if searched else "are in the Data Pool"
    if window.total:
        message = (f"{window.total} measurement(s) {found}; this page shows "
                   f"{window.start + 1}-{window.stop}.")
        otherwise = (f"Name these measurements by their Source ID; {DESCRIBE}"
                     f'(what="{DESCRIBE_MEASUREMENT}", name=<Source ID>) tells one in full.')
    else:
        message = "No measurement matches." if searched else "The Data Pool has no measurement."
        otherwise = (f'Call {DESCRIBE}(what="{DESCRIBE_FIELD}", name=<column key>) to see which '
                     f"values a column really has.")
    return build_tool_result(
        message,
        project=project,
        **build_page_fields(window),
        measurements=[{"source_id": row.source_id, "file": row.file,
                       "test_setup": row.test_setup,
                       **({"values": dict(row.values)} if row.values else {})}
                      for row in window.resolve_rows(rows)],
        warnings=build_page_warnings(window),
        next_step=build_next_page_step(window, f"{FIND_MEASUREMENTS} with the same `where`", otherwise),
    )
