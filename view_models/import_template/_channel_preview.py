"""
The Channel preview of the import wizard (#1041): one row per channel of the
samples with what the template makes of it -- File, Sheet, Channel, Order (an
order cut only), the step's own columns, Problem. Steps 3 and 4 share the
columns and the rule for Order and differ only in where a row comes from:
step 3 (RoleSlots) makes its rows from the chips as the roles name them, live
on every click; step 4 (`build_read_channel_preview`) from what the reader read
in the preview, with the skipped sheets and the files that do not fit among
them.

Pure: plain values in, plain values out.
"""

import os
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

from core.import_template import DATA_KIND_ORDER_CUT, ImportTemplate
from view_models.import_template._sample_preview import SamplePreview

# Which channel a row is: path, sheet, X column, amplitude column (-1: a skipped sheet or a file that does not fit).
RowKey = Tuple[str, str, int, int]

SKIPPED_SHEET_ROW = "— skipped sheet —"
MISFIT_FILE_ROW = "— the file does not fit —"


@dataclass(frozen=True)
class ChannelLine:
    """One row before it is laid out: the channel, its order, the step's own cells and its problem ("" when it fits)."""

    path: str
    sheet: str
    name: str
    order: Optional[float] = None
    own: Tuple[str, ...] = ()
    problem: str = ""
    x_column: int = -1
    y_column: int = -1


@dataclass(frozen=True)
class ChannelPreview:
    """
    The column labels and, per row, its cells and whether it has a problem;
    `keys` says which channel each row is, in the same order.
    """

    labels: Tuple[str, ...]
    rows: Tuple[Tuple[Tuple[str, ...], bool], ...]
    keys: Tuple[RowKey, ...] = ()


def build_channel_preview(template: ImportTemplate, own_labels: Sequence[str],
                          lines: Sequence[ChannelLine]) -> ChannelPreview:
    """The Channel preview of these rows; a line with fewer own cells than `own_labels` is blank in the rest."""
    ordered = template.data_kind == DATA_KIND_ORDER_CUT
    labels = ("File", "Sheet", "Channel") + (("Order",) if ordered else ()) + tuple(own_labels) + ("Problem",)
    rows = []
    for line in lines:
        order = (f"{line.order:g}" if line.order is not None else "",) if ordered else ()
        own = tuple(line.own) + ("",) * (len(own_labels) - len(line.own))
        rows.append(((os.path.basename(line.path), line.sheet, line.name) + order + own + (line.problem,),
                     bool(line.problem)))
    keys = tuple((line.path, line.sheet, line.x_column, line.y_column) for line in lines)
    return ChannelPreview(labels, tuple(rows), keys)


def build_read_channel_preview(template: ImportTemplate, preview: SamplePreview) -> ChannelPreview:
    """Step 4: every channel the reader read (X unit, Unit, Points), then the skipped sheets and the misfit files."""
    lines = [ChannelLine(channel.path, channel.sheet, channel.name, channel.order,
                         (channel.x_unit, channel.unit, str(channel.points)), channel.problem,
                         channel.x_column, channel.y_column)
             for channel in preview.channels]
    lines += [ChannelLine(skipped.path, skipped.sheet, SKIPPED_SHEET_ROW, problem=skipped.reason)
              for skipped in preview.skipped_sheets]
    lines += [ChannelLine(path, "", MISFIT_FILE_ROW, problem=reason) for path, reason in preview.misfits]
    return build_channel_preview(template, ("X unit", "Unit", "Points"), lines)
