"""What the Properties form of one block shows, and how its entries read back as params."""
import dataclasses
import typing
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from signal_processing.workflow import spec_for
from view_models.analysis_kinds import NumberRule, resolve_dsp_choices_of_config
from view_models.number_text import parse_orders_text
from view_models.number_text import parse_number_text

# The widget a field is drawn with. A "text" field's value is the text shown;
# every other field's value is the typed value.
WIDGET_CHOICE = "choice"
WIDGET_CHECK = "check"
WIDGET_INTEGER = "integer"
WIDGET_DECIMAL = "decimal"
WIDGET_TEXT = "text"


@dataclass(frozen=True)
class BlockFormField:
    """One row of a block's Properties form: the params key, its label, the widget
    it is drawn with, its value and, for a choice, the offered `(label, value)` pairs.
    """
    name: str
    label: str
    widget: str
    value: Any
    choices: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True)
class BlockForm:
    """The rows of one block's form, in the order of its config's fields.

    A display-only field (it changes how a result is drawn, not what it holds)
    and a field the Settings window owns get no row: Apply would drop the first
    and a run overwrites the second (`display_only_params`, `settings_params`,
    ADR §1.211), so a row would promise what the block never keeps.
    """
    block_type: str
    fields: tuple[BlockFormField, ...]


def _pretty(name: str) -> str:
    return name.replace("_", " ").title()


def _field_default(f: dataclasses.Field) -> Any:
    if f.default is not dataclasses.MISSING:
        return f.default
    if f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
        return f.default_factory()  # type: ignore[misc]
    return None


def _field_type(f: dataclasses.Field) -> Any:
    """The declared type; guarded in case `core/dsp_configs.py` ever switches to
    string annotations."""
    t = f.type
    if isinstance(t, str):
        return {"int": int, "float": float, "bool": bool, "str": str, "list": list}.get(t, str)
    return t


def _optional_inner(ftype: Any) -> Any:
    """`X` for an `Optional[X]` field, otherwise None."""
    if typing.get_origin(ftype) is typing.Union:
        args = typing.get_args(ftype)
        inner = [arg for arg in args if arg is not type(None)]
        if len(args) == 2 and len(inner) == 1:
            return inner[0]
    return None


def _choices_for(config_cls: Any, name: str) -> tuple:
    """The register's (label, value) list for a field with a closed set of values,
    the same the analysis tab's ribbon offers (#759); empty for a free field."""
    register = resolve_dsp_choices_of_config(config_cls)
    if register is None:
        return ()
    try:
        return tuple(register.parameter(name).choices)
    except ValueError:
        return ()


def _number_rule(config_cls: Any, name: str) -> Optional[NumberRule]:
    """The register's rule for a number shown in other units than the DTO keeps
    (the Exponential parameter in percent, as the ribbon shows it, #1077)."""
    register = resolve_dsp_choices_of_config(config_cls)
    return register.number_rule(name) if register is not None else None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _shown_fields(block_type: str) -> tuple[dataclasses.Field, ...]:
    spec = spec_for(block_type)
    hidden = set(spec.display_only_params) | set(spec.settings_params)
    return tuple(f for f in dataclasses.fields(spec.config_cls) if f.name not in hidden)


def _form_field(config_cls: Any, f: dataclasses.Field, value: Any, entered: bool) -> BlockFormField:
    """`value` is a params value, or a widget entry when `entered`."""
    label = _pretty(f.name)
    choices = _choices_for(config_cls, f.name)
    if choices:
        if value not in [data for _, data in choices]:
            # A value saved outside the list stays visible instead of being replaced.
            choices = choices + ((str(value), value),)
        return BlockFormField(f.name, label, WIDGET_CHOICE, value, choices)
    ftype = _field_type(f)
    rule = _number_rule(config_cls, f.name)
    if rule is not None:
        shown = value if entered or not _is_number(value) else rule.resolve_shown(value)
        return BlockFormField(f.name, f"{label} ({rule.unit})", WIDGET_DECIMAL, shown)
    if ftype is bool:
        return BlockFormField(f.name, label, WIDGET_CHECK, bool(value))
    if ftype is int:
        return BlockFormField(f.name, label, WIDGET_INTEGER, value)
    if ftype is float:
        return BlockFormField(f.name, label, WIDGET_DECIMAL, value)
    if entered:
        text = value
    elif ftype is list:
        text = ", ".join(str(item) for item in (value or []))
    else:
        text = "" if value is None else str(value)
    return BlockFormField(f.name, label, WIDGET_TEXT, text)


def build_block_form(block_type: str, params: Mapping[str, Any],
                     entries: Optional[Mapping[str, Any]] = None) -> BlockForm:
    """
    The form of a `block_type` block holding `params`. A key missing from
    `params` shows the config's default -- the value the ribbon would show.
    `entries` (as `resolve_block_form_params` takes them) win over `params`:
    they are what the user typed and has not applied yet.

    Raises ValueError for a block type outside `BLOCKS`.
    """
    config_cls = spec_for(block_type).config_cls
    entries = entries or {}
    rows = []
    for f in _shown_fields(block_type):
        if f.name in entries:
            rows.append(_form_field(config_cls, f, entries[f.name], entered=True))
        else:
            rows.append(_form_field(config_cls, f, params.get(f.name, _field_default(f)), entered=False))
    return BlockForm(block_type, tuple(rows))


def _read_text(f: dataclasses.Field, text: str) -> Any:
    """The params value of a "text" field; a text that does not read is
    passed on as typed, for Apply to refuse (`resolve_block_params_refusal`)."""
    ftype = _field_type(f)
    text = text.strip()
    if ftype is list:
        # The one list field is `orders_to_extract`: read as the ribbon reads it
        # (`,` or `;`, positive finite numbers, nothing missing), D012.
        orders = parse_orders_text(text)
        return text if orders is None else orders
    inner = _optional_inner(ftype)
    if inner is not None:
        # Empty means None, not "": Overall Level's f_stop=None is Full
        # Bandwidth, and "" would reach the DSP as a band edge.
        if not text:
            return None
        if inner is float:
            # Read as NumberEdit reads Step in the same form: "1500,5" is 1500.5.
            number = parse_number_text(text)
            return text if number is None else number
        try:
            return inner(text)
        except (TypeError, ValueError):
            return text
    return text


def resolve_block_form_params(block_type: str, entries: Mapping[str, Any]) -> dict[str, Any]:
    """
    The params a form's `entries` stand for -- one entry per `BlockForm` field:
    the text of a "text" field, the typed value of any other. A text that does
    not convert is passed on as typed, for Apply to refuse.
    """
    config_cls = spec_for(block_type).config_cls
    out: dict[str, Any] = {}
    for f in _shown_fields(block_type):
        if f.name not in entries:
            continue
        value = entries[f.name]
        is_text = (not _choices_for(config_cls, f.name)
                   and _field_type(f) not in (bool, int, float))
        rule = _number_rule(config_cls, f.name)
        if rule is not None and _is_number(value):
            value = rule.resolve_value(value)
        out[f.name] = _read_text(f, str(value)) if is_text else value
    return out


def _tracking_mode(config_cls: Any, values: Mapping[str, Any]) -> str:
    """The tracking mode `values` are in; Order Tracking has no field for it, it always tracks rpm."""
    for f in dataclasses.fields(config_cls):
        if f.name == "tracking_mode":
            return values.get("tracking_mode", _field_default(f))
    return "rpm"


def resolve_block_form_entries(block_type: str, entries: Mapping[str, Any],
                               changed: str) -> dict[str, Any]:
    """
    The entries a form shows after the user changed the `changed` field to the
    value in `entries` -- before Apply, so the user sees what Apply would keep.

    A new Tracking Mode starts at its own step default (`step_rule`, as the
    ribbon does): 50 means rpm in one mode and seconds in the other, so the old
    step means nothing in the new mode (S52-2). Any other change leaves the
    entries as they are.
    """
    out = dict(entries)
    if changed != "tracking_mode" or "step" not in out:
        return out
    register = resolve_dsp_choices_of_config(spec_for(block_type).config_cls)
    if register is None:
        return out
    try:
        out["step"] = register.step_rule(out["tracking_mode"]).default
    except ValueError:
        pass  # A mode the kind does not track by: Apply refuses it.
    return out


def resolve_block_form_refusal(block_type: str, params: Mapping[str, Any]) -> str:
    """
    Why Apply refuses `params` that pass the params rule
    (`resolve_block_params_refusal`) but that the ribbon would never hand the
    DSP, or "" when it accepts them -- the same limits in both editors (#1077):
    a number shown in other units outside its range, a step outside its
    tracking mode's limits, and no orders to extract.
    """
    config_cls = spec_for(block_type).config_cls
    register = resolve_dsp_choices_of_config(config_cls)
    if register is None:
        return ""
    for name, rule in register.number_rules:
        value = params.get(name)
        if _is_number(value) and not rule.allows(value):
            return (f"{_pretty(name)} must be {rule.minimum:g}-{rule.maximum:g} {rule.unit}, "
                    f"not {rule.resolve_shown(value):g} {rule.unit}.")
    step = params.get("step")
    if _is_number(step) and register.step_rules:
        mode = _tracking_mode(config_cls, params)
        try:
            rule = register.step_rule(mode)
        except ValueError:
            rule = None  # A mode the kind does not track by: the params rule names it.
        if rule is not None and not rule.minimum <= step <= rule.maximum:
            return (f"Step must be {rule.minimum:g}-{rule.maximum:g} when tracking by "
                    f"{mode}, not {step:g}.")
    if params.get("orders_to_extract") == []:
        return "No Target Orders specified."
    return ""
