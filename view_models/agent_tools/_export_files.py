"""
export's answer and the CSV it writes (mcp-tools §1.353 b.1, b.6): the
answer carries only the paths of the files written, never their content;
`build_values_csv` lays out curve values as one long table;
`build_channel_file_stem` and `build_unique_file_name` name a file of one
channel.
"""

import csv
import io
import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence, Set

from ._evaluate_tool import EVALUATE
from ._tool_result import FAILED, build_tool_error, build_tool_result

# The CSV's columns before the values: which curve a row is a point of.
VALUES_COLUMNS = ("source_id", "channel", "curve")

# Every run of characters an export's file name should not hold on some file
# system; unlike the cache's own sanitizer the direction's sign (+, -) stays, so
# B1:+Z and B1:-Z keep apart.
_EXPORT_NAME_UNSAFE_RUN_RE = re.compile(r"[^A-Za-z0-9+_-]+")


@dataclass(frozen=True)
class ExportedFile:
    """
    One file export wrote: where, what kind, how big, how many rows or curves
    it holds, and for a file of one measurement's channel (a spectrogram PNG)
    its channel and, when the project knows it, its Source ID -- None for a
    file of several.
    """

    path: str
    kind: str
    size: int
    rows: Optional[int] = None
    curves: Optional[int] = None
    source_id: Optional[str] = None
    channel: Optional[str] = None


@dataclass(frozen=True)
class ValuesCurve:
    """
    One curve of the values CSV, as the graph shows it: `x` in the graph's
    X axis unit, `y` in `y_unit`. `source_id` is "" for a curve whose
    measurement the project does not know.
    """

    source_id: str
    channel: str
    curve: str
    x: Sequence[float]
    y: Sequence[float]
    y_unit: str


def build_values_csv(curves: Sequence[ValuesCurve], x_unit: str) -> str:
    """
    One row per curve point: VALUES_COLUMNS, x and y, the units in the
    column headers -- `x (Hz)`, `y (g RMS)`. Curves in more than one Y unit
    (a second Y axis) name theirs in a last `y_unit` column instead. A point
    the graph draws no line through (NaN) has an empty y.
    """
    units = {curve.y_unit for curve in curves}
    one_unit = len(units) <= 1
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    y_header = _with_unit("y", next(iter(units), "")) if one_unit else "y"
    writer.writerow([*VALUES_COLUMNS, _with_unit("x", x_unit), y_header, *([] if one_unit else ["y_unit"])])
    for curve in curves:
        head = [curve.source_id, curve.channel, curve.curve]
        tail = [] if one_unit else [curve.y_unit]
        for x, y in zip(curve.x, curve.y, strict=True):
            writer.writerow([*head, _number(x), _number(y), *tail])
    return buffer.getvalue()


def build_exported_files(project: str, export_format: str, folder: str,
                         files: Sequence[ExportedFile], warnings: Sequence[str] = ()) -> Dict[str, Any]:
    """The answer of an export that wrote `files` into the new `folder`."""
    return build_tool_result(
        f"Exported {len(files)} {export_format} file(s) into {folder}.",
        project=project,
        format=export_format,
        folder=folder,
        files=[_file_entry(file) for file in files],
        warnings=warnings,
        next_step=("Tell the user where the files are. Do not read them back: "
                   f"for numbers call {EVALUATE}."),
    )


def build_files_not_written(project: str, what: str, parent: str, error: BaseException) -> Dict[str, Any]:
    """
    Files a tool's new folder could not take (`what`: "The export", "The
    Report"): `failed`, nothing of them kept.
    """
    return build_tool_error(
        FAILED, f"{what} could not be written to {parent} ({type(error).__name__}: {error}); "
                f"nothing of it was kept.",
        project=project,
        next_step="Tell the user; call again with another `folder` they can write to.")


def build_export_entry(export_format: str, count: int, folder: str) -> str:
    """One export as one line of the server log: the format, how many files and where; never data."""
    return f"export {export_format}: {count} file(s) written into {folder}"


def _file_entry(file: ExportedFile) -> Dict[str, Any]:
    entry: Dict[str, Any] = {"path": file.path, "kind": file.kind, "size": file.size}
    if file.rows is not None:
        entry["rows"] = file.rows
    if file.curves is not None:
        entry["curves"] = file.curves
    if file.source_id is not None:
        entry["source_id"] = file.source_id
    if file.channel is not None:
        entry["channel"] = file.channel
    return entry


def build_channel_file_stem(kind: str, source_id: str, channel: str) -> str:
    """
    The file name stem of `kind` ("spectrogram") of one measurement's channel:
    `<kind>_<source_id>_<channel>`, the Source ID left out when "", the
    channel as a Curve name names it. Readable and safe on every file system:
    accents folded to ASCII, every other character a file name should not
    hold an `_`, the direction's sign kept ("B1:+Z" -> "B1_+Z"); a channel
    with nothing left is "Channel".
    """
    parts = [kind, *([_file_name_part(source_id)] if source_id else []), _file_name_part(channel) or "Channel"]
    return "_".join(parts)


def build_unique_file_name(stem: str, suffix: str, taken: Set[str]) -> str:
    """
    `stem` + `suffix`, or `<stem>_2<suffix>` and on when a name in `taken`
    already holds it as Windows and macOS compare names (case ignored); the
    name chosen joins `taken`, folded.
    """
    name, number = f"{stem}{suffix}", 2
    while name.casefold() in taken:
        name, number = f"{stem}_{number}{suffix}", number + 1
    taken.add(name.casefold())
    return name


def _file_name_part(text: str) -> str:
    ascii_only = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return _EXPORT_NAME_UNSAFE_RUN_RE.sub("_", ascii_only).strip("_")


def _with_unit(name: str, unit: str) -> str:
    return f"{name} ({unit})" if unit else name


def _number(value: float) -> str:
    value = float(value)
    return "" if math.isnan(value) else repr(value)
