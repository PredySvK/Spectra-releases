# =====================================================================
# FILE: session/metadata_schema.py
# =====================================================================
"""
The Data Pool's merged metadata schema: how the per-folder baselines and the
schema saved in the project combine into one, and which fields two folders
genuinely disagree about.

Pure functions over baselines, stored schemas and runs -- nothing here reads
the pool's state; DataPool (session/data_pool.py) calls them and caches the
result. Reading and inferring a single folder's schema is
io_modules/metadata_schema.

What is here:

- `MergedSchema` -- master, conflicts and baseline of the whole pool.
- `merge_schema_master`, `merge_schema_baselines`, `resolve_relevant_schema`.
- `collect_metadata_value_types`, `detect_schema_conflicts`, `unacknowledged`.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

from core.models import MeasurementRunIndex
from core.project_model import is_channel_layer
from core.schema_conflict import LAYER_CONFLICT, TYPE_CONFLICT, SchemaConflict
from core.metadata_value import parse_value
from io_modules.metadata_schema import NUMERIC_KINDS, infer_field_kind, resolve_schema_field


@dataclass(frozen=True)
class MergedSchema:
    """The pool's metadata schema: `master` merged over every folder, the `conflicts`
    between folders, and `baseline`, the union of the folders' baselines (fields no run carries left out)."""
    master: dict
    conflicts: list
    baseline: dict = field(default_factory=dict)


def unacknowledged(acknowledged: Iterable[str],
                   conflicts: List[SchemaConflict]) -> List[SchemaConflict]:
    """
    The conflicts the user has not already been shown for these fields.

    `acknowledged` is ProjectSession.acknowledged_schema_conflicts.
    """
    seen = set(acknowledged)
    return [conflict for conflict in conflicts if conflict.key not in seen]


def merge_schema_master(baseline: Dict[str, Any], stored: Dict[str, Any]) -> Dict[str, Any]:
    """
    Combines a freshly discovered schema with the one saved in the project.

    Both halves matter and neither may win outright. The baseline is the only
    thing that knows about fields that exist now -- a column added to the Excel
    sheet since the project was saved appears only here, and dropping it would
    hide data the user just added. The stored half is the only record of what
    the user decided about a field, so a rediscovered field must not have its
    label and visibility reset to the defaults every time a folder is scanned.

    So: the baseline decides which fields exist, the project decides how the
    ones it knows about are presented. Fields the project remembers that are no
    longer discovered are dropped, because they describe nothing.
    """
    return {
        key: resolve_schema_field({"custom_label": key, **defaults}, stored.get(key))
        if isinstance(stored.get(key), dict)
        else resolve_schema_field(defaults)
        for key, defaults in baseline.items()
    }


def merge_schema_baselines(baselines_by_root: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    Unions the per-folder baseline schemas of every data root in the pool.

    A project draws from several folders now, each with its own Metadata.xlsx
    and therefore its own set of columns. The union is what lets a file be
    filtered on a field its own folder never heard of -- it simply has no value
    for it, which the filter panel already handles by not offering that value.

    The first folder to define a field owns its definition. Dictionaries keep
    insertion order, so this is the folder the user added first, which makes
    the result stable across restarts rather than dependent on scan timing.
    Genuine disagreements are not resolved here; see detect_schema_conflicts.
    """
    merged: Dict[str, Any] = {}
    for baseline in baselines_by_root.values():
        for key, definition in baseline.items():
            merged.setdefault(key, dict(definition))
    return merged


def resolve_relevant_schema(baseline: Dict[str, Any],
                            runs: Sequence[MeasurementRunIndex]) -> Dict[str, Any]:
    """
    The baseline without the Raw metadata fields no channel in `runs` carries.

    A folder baseline lists every Raw metadata field some reader knows of, so a
    pool of `.unv` files would offer MASTA's Design and ANSYS's Design point --
    facets that can never match anything. A channel-layer field stays only if
    at least one channel has a non-blank value for it, blank meaning what it
    means when the value is parsed. Which reader the field "belongs" to plays
    no part. Excel metadata fields pass untouched: they are built from the
    columns the sheet actually has.
    """
    carried = set()
    for run in runs:
        for meta in (getattr(run, "available_channels", None) or {}).values():
            carried.update(key for key, value in vars(meta).items()
                           if parse_value(value, "str") is not None)
    return {key: definition for key, definition in baseline.items()
            if not is_channel_layer(definition) or key in carried}


def collect_metadata_value_types(indexed_runs: List[MeasurementRunIndex]) -> Dict[str, str]:
    """
    What kind of value each Level 2 field actually carries in these runs.

    Reports "number", "text" or "mixed" per field. Blank values are ignored
    rather than counted as text: a column that is simply not filled in for some
    runs is the normal case, not a disagreement about what the column is.
    """
    seen: Dict[str, set] = {}
    for run in indexed_runs:
        metadata = getattr(run, "metadata", None)
        if not isinstance(metadata, dict):
            continue
        for key, value in metadata.items():
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            kind = "number" if infer_field_kind([value]) in NUMERIC_KINDS else "text"
            seen.setdefault(key, set()).add(kind)

    return {
        key: (next(iter(kinds)) if len(kinds) == 1 else "mixed")
        for key, kinds in seen.items()
    }


def detect_schema_conflicts(baselines_by_root: Dict[str, Dict[str, Any]],
                            value_types_by_root: Optional[Dict[str, Dict[str, str]]] = None
                            ) -> List[SchemaConflict]:
    """
    Finds the field names two data folders genuinely disagree about.

    Two folders both having a "Speed" column is not a conflict -- that is the
    whole point of the union and the reason cross-folder comparison works at
    all. What is reported is a field whose meaning changes between folders:
    one where the name is a spreadsheet column here and a measurement-file
    header field there, and one where the values are numbers here and text
    there. Both survive the merge; the caller decides what to tell the user.

    `value_types_by_root` is optional because the layer check needs only the
    schemas, which the folder scan already returns, while the type check needs
    the runs themselves.
    """
    conflicts: List[SchemaConflict] = []

    layers_by_key: Dict[str, Dict[str, str]] = {}
    for root, baseline in baselines_by_root.items():
        for key, definition in baseline.items():
            layer = str(definition.get("layer", "excel"))
            layers_by_key.setdefault(key, {})[root] = layer

    for key, per_root in layers_by_key.items():
        if len(set(per_root.values())) > 1:
            conflicts.append(SchemaConflict(key=key, kind=LAYER_CONFLICT, detail=dict(per_root)))

    if not value_types_by_root:
        return conflicts

    already_reported = {conflict.key for conflict in conflicts}
    types_by_key: Dict[str, Dict[str, str]] = {}
    for root, value_types in value_types_by_root.items():
        for key, kind in value_types.items():
            types_by_key.setdefault(key, {})[root] = kind

    for key, per_root in types_by_key.items():
        if key in already_reported:
            continue
        if len(set(per_root.values())) > 1 or set(per_root.values()) == {"mixed"}:
            conflicts.append(SchemaConflict(key=key, kind=TYPE_CONFLICT, detail=dict(per_root)))

    return conflicts
